"""One explicit, previewed OpenAI Responses request. Python 3.9+, macOS/Linux."""
import argparse
import contextlib
import fcntl
import getpass
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import signal
import ssl
import stat
import sys
import unicodedata
import uuid
import warnings

HOST = "api.openai.com"
ROUTE = "/v1/responses"
URL = "https://" + HOST + ROUTE
MAX_INPUT = 32 * 1024
MAX_RESPONSE = 2 * 1024 * 1024
TIMEOUT = 60
KEYNAME = "project-key"
SECRET = re.compile(r"(?i)(?:sk-proj-[a-z0-9_-]+|(?<![a-z0-9_])sk[-_][a-z0-9_-]{6,}|"
                    r"(?<![a-z0-9_])(?:bearer|basic)\s+\S+|"
                    r"(?:api[_-]?key|secret|password|access[_-]?token)[\"']?\s*[:=]\s*\S+|"
                    r"-----BEGIN [^\n]*PRIVATE KEY-----|gh[pousr]_[a-z0-9_]{10,}|"
                    r"github_pat_|AKIA[A-Z0-9]{16}|xox[baprs]-)")
CASES = ("success", "missing-key", "400", "401", "rate-limit", "quota",
         "spend-limit", "unknown-429", "timeout", "cancel", "incomplete")
UNKNOWN = "结果不明，可能已计费。先查项目用量，不自动重试。"


class Problem(Exception):
    """Only static messages and bounded numeric status codes belong here."""
    def __init__(self, message, code=2):
        super().__init__(message)
        self.code = code


class StopAuthorization(Problem):
    """A definite billing or authentication error blocks later paid attempts."""


class Rejected(Problem):
    """A server rejection that may be explicitly submitted again."""


class Parser(argparse.ArgumentParser):
    def format_help(self):
        return (super().format_help().replace("usage:", "用法").replace("positional arguments:", "命令")
                .replace("optional arguments:", "选项").replace("options:", "选项")
                .replace("show this help message and exit", "显示帮助并退出"))

    def error(self, message):
        raise Problem("参数不正确。请查看 --help。不要在命令行提供密钥或任务正文。")


# Offline list for the Responses endpoint. "default" omits the field entirely.
FIXED = ("low", "medium", "high", "xhigh", "max")
EFFORTS = {"gpt-6.3-astra": FIXED, "gpt-6.2-sol": FIXED, "gpt-6.2-astra": FIXED,
           "gpt-6-luna": ("none", *FIXED)}
LABELS = {"default": "接口默认（不指定）", "none": "关闭推理 · none", "low": "低 · low",
          "medium": "中 · medium", "high": "高 · high", "xhigh": "很高 · xhigh", "max": "最高 · max"}


def levels(model):
    return ("default", *EFFORTS.get(model, ()))


def checked_effort(model, effort):
    if effort not in levels(model):
        raise Problem("此模型未核实该推理强度。请用接口默认或选择已列出的档位。")
    return effort


def arguments(argv):
    p = Parser(prog="handoff", allow_abbrev=False, description="个人 API 编程接续。支持持续授权和逐次确认。",
               epilog="离线示例  python3 -I -B scripts/handoff.py demo --model gpt-6.3-astra --task examples/task.txt")
    sub = p.add_subparsers(dest="action", title="操作")
    sub.add_parser("connect", help="打开本机连接窗口，选择模型、隐藏输入密钥并授权")
    sub.add_parser("setup", help="在本机私有终端保存个人项目密钥，不联网")
    grant = sub.add_parser("grant", allow_abbrev=False, help="本人为一个模型开启持续授权，可能持续计费")
    grant.add_argument("--model", required=True, help="本次授权的固定模型")
    grant.add_argument("--effort", help="推理强度，省略时沿用此模型上次保存的设置")
    grant.add_argument("--auto", action="store_true", help="同意自动分担独立编程和长输出任务，可能计费")
    sub.add_parser("mode", help="离线核对自动分担是否可用，不显示个人路径")
    sub.add_parser("manual", help="停止自动分担，保留手动授权")
    assist = sub.add_parser("assist", allow_abbrev=False, help="自动分担一项脱敏的独立任务，可能计费")
    assist.add_argument("--kind", required=True, choices=("code", "tests", "long"), help="独立编程、测试或其他长输出")
    grant.add_argument("--files-only", action="store_true", help="仅接受投递文件，不接受直接正文")
    for action, meaning in (("run", "在授权内处理一个任务，只返回回执"),
                            ("retry", "仅对确定被拒的同一任务明确重试一次"),
                            ("inspect", "离线核对投递箱中的完整请求"),
                            ("read", "只读已保存的完整结果")):
        cmd = sub.add_parser(action, help=meaning, allow_abbrev=False)
        cmd.add_argument("--task", required=True, help="投递箱中的任务文件名")
        if action != "read":
            cmd.add_argument("--stdin", action="store_true", help="以本次标准输入代替文件，须预先允许")
    sub.add_parser("status", help="离线查看授权状态和选定模型")
    sub.add_parser("revoke", help="关闭免重复确认，保留本地结果")
    for action, meaning in (("preview", "只展示请求"), ("demo", "用固定样例模拟"),
                            ("send", "核对并授权一次真实请求，可能收费")):
        cmd = sub.add_parser(action, help=meaning, allow_abbrev=False)
        cmd.add_argument("--model", required=True, help="项目支持的模型名")
        cmd.add_argument("--effort", help="本次推理强度，默认不指定")
        cmd.add_argument("--task", required=action != "demo",
                         help="本人准备的文本路径，离线时可用 -，演练省略时用随包示例")
        if action == "demo":
            cmd.add_argument("--case", choices=CASES, default="success", help="模拟场景")
    args = p.parse_args(argv)
    if not args.action:
        p.print_help()
    return args


def unsafe(text):
    return any(c not in "\n\t" and unicodedata.category(c) in
               ("Cc", "Cf", "Cs", "Zl", "Zp") for c in text)


def task_text(path, folder=None):
    if path == "-":
        data = sys.stdin.buffer.read(MAX_INPUT + 1)
    else:
        if Path(path).suffix.lower() not in (".txt", ".md"):
            raise Problem("请只指定为本次准备的 .txt 或 .md 纯文本。")
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
            with os.fdopen(fd, "rb") as file:
                info = os.fstat(file.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise Problem("任务必须是独立的普通文件，不能用链接。")
                if folder is not None and (info.st_uid != os.getuid() or info.st_mode & 0o022):
                    raise Problem("投递任务须归本人所有且其他用户不可写。")
                data = file.read(MAX_INPUT + 1)
        except OSError:
            raise Problem("无法读取任务。检查文件权限和路径，不接受软链接。") from None
    if len(data) > MAX_INPUT:
        raise Problem("任务超过 32 KiB，请删减为必要摘要。")
    try:
        text = data.decode("utf-8")
    except UnicodeError:
        raise Problem("请使用 UTF-8 文本。") from None
    if not text.strip() or unsafe(text.replace("\r\n", "\n")) or SECRET.search(text):
        raise Problem("任务为空或包含疑似凭据、隐藏控制字符。请在本机检查脱敏。")
    return text


def validate_model(model):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}", model) or SECRET.search(model):
        raise Problem("模型名无效或包含疑似密钥。")
    return model


def request_bytes(model, path, folder=None, effort="default"):
    checked_effort(model, effort)
    body = dict(model=validate_model(model), input=task_text(path, folder), store=False, max_output_tokens=4096)
    if effort != "default":
        body["reasoning"] = {"effort": effort}
    return json.dumps(body, ensure_ascii=False, indent=2).encode("utf-8")


def preview(payload):
    print("目标  POST " + URL + "\n请求正文（UTF-8）")
    print(payload.decode("utf-8"))
    print("真实发送会使用本机专用密钥，费用归密钥所属 API 项目。"
          "赠额不保证适用，用尽后可能动用付费余额。请先检查正文、模型和项目。", flush=True)


def terminal():
    if not (sys.stdin.isatty() and sys.stdout.isatty() and sys.stderr.isatty()):
        raise Problem("需要交互终端，已停止。未读取密钥或发出请求。请从私有终端启动。")


@contextlib.contextmanager
def key_dir(create=False):
    folder = Path.home() / ".openai-handoff"
    if create:
        folder.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(folder, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
    try:
        check_private(os.fstat(fd), directory=True)
        yield fd
    finally:
        os.close(fd)


def check_private(info, directory=False):
    mode = info.st_mode
    kind = stat.S_ISDIR(mode) if directory else stat.S_ISREG(mode) and info.st_nlink == 1
    if not kind or info.st_uid != os.getuid() or stat.S_IMODE(mode) != (0o700 if directory else 0o600):
        raise Problem("专用目录应归本人所有且权限为 700，密钥应为本人的独立普通文件且权限为 600。", 3)


def validate_key(key):
    if not re.fullmatch(r"sk-proj-[a-zA-Z0-9_-]{16,504}", key):
        raise Problem("仅支持常见 sk-proj- 格式的个人项目密钥。请核对，未验证远端权限。", 3)
    return key


def setup():
    terminal()
    with key_dir(create=True) as folder:
        try:
            os.stat(KEYNAME, dir_fd=folder, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise Problem("本机已有专用配置，不会覆盖。更换方法见使用说明。", 3)
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            key = validate_key(getpass.getpass("仅在本人私有终端输入项目密钥（隐藏输入） "))
        store_key(folder, key)
    print("专用配置已在本机保存。未联网核验，未改变其他登录。")


def store_key(folder, key):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    fd = os.open(KEYNAME, flags, 0o600, dir_fd=folder)
    try:
        with os.fdopen(fd, "wb") as out:
            check_private(os.fstat(out.fileno()))
            out.write(key.encode("ascii"))
    except BaseException:
        os.unlink(KEYNAME, dir_fd=folder)
        raise


def missing_key():
    return Problem("缺少本机专用密钥。请本人在私有终端运行 setup。未发送。", 3)


def read_key(with_identity=False):
    try:
        with key_dir() as folder:
            fd = os.open(KEYNAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
            with os.fdopen(fd, "rb") as file:
                info = os.fstat(file.fileno())
                check_private(info)
                key = validate_key(file.read(513).decode("ascii"))
                identity = [info.st_dev, info.st_ino, info.st_ctime_ns, info.st_mtime_ns]
                return (key, identity) if with_identity else key
    except FileNotFoundError:
        raise missing_key() from None
    except (OSError, UnicodeError):
        raise Problem("专用密钥不可用。检查属主、权限、格式和文件链接。未发送。", 3) from None


def timeout_handler(*_):
    raise TimeoutError()


def post(payload, key):
    # No redirects, proxy discovery, SDK retries, body dumps or TLS key logging.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_default_certs()
    conn = http.client.HTTPSConnection(HOST, timeout=TIMEOUT, context=context)
    headers = {"Content-Type": "application/json", "Authorization": "Bearer " + key,
               "User-Agent": "openai-handoff/1.0"}
    previous = signal.signal(signal.SIGALRM, timeout_handler)
    try:
        signal.alarm(TIMEOUT)
        conn.request("POST", ROUTE, body=payload, headers=headers)
        response = conn.getresponse()
        return response.status, response.read(MAX_RESPONSE + 1)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
        conn.close()


LIMITS = {"organization_spend_limit_exceeded": "组织支出",
          "project_spend_limit_exceeded": "项目支出",
          "api_key_spend_limit_exceeded": "密钥支出",
          "organization_usage_limit_exceeded": "组织用量"}


def api_error(status, data):
    error = data.get("error")
    error = error if isinstance(error, dict) else {}
    code = error.get("code")
    category = error.get("type")
    if status == 400:
        return "请求被拒。核对模型、请求格式和参数。仅凭 400 不能判断限额、余额或操作人。"
    if status == 401:
        return "认证失败。请本人核对密钥是否有效及所属项目，勿分享密钥。"
    if status == 403:
        return "权限不足。核对项目及模型访问权限。"
    if status == 404:
        return "资源不可用。核对模型名称及可用性。"
    if status == 429:
        if category in ("credit_balance_exhausted", *LIMITS):
            code = category
        if code == "credit_balance_exhausted":
            return "API 组织预付余额耗尽。先查组织账单和可用赠额。"
        if code == "insufficient_quota" or category == "insufficient_quota":
            return "API 可用额度不足。核对组织余额和支出上限。"
        for kind, label in LIMITS.items():
            if code == kind:
                return label + "达到上限。请核对对应限制或等待重置。"
        if code in ("rate_limit_exceeded", "slow_down") or category == "rate_limit_error":
            return "请求限速。降低频率，稍后再决定是否重试。"
        return "原因未明。请分别检查请求速率、组织余额、项目和密钥上限。"
    if 300 <= status < 400:
        return "拒绝重定向。请核对网络环境。"
    return "服务异常。" + UNKNOWN


def result(status, raw, key):
    try:
        data = json.loads(raw.decode("utf-8")) if len(raw) <= MAX_RESPONSE else {}
    except (ValueError, RecursionError):
        data = {}
    data = data if isinstance(data, dict) else {}
    if status != 200:
        error = data.get("error")
        error = error if isinstance(error, dict) else {}
        blocked = ("credit_balance_exhausted", "insufficient_quota", *LIMITS)
        stop = status == 401 or (status == 429 and any(
            error.get(k) in blocked for k in ("code", "type")))
        failure = StopAuthorization if stop else (Rejected if status in (400, 403, 404, 429) else Problem)
        raise failure("HTTP %d · " % status + api_error(status, data), 4)
    if data.get("status") != "completed" or data.get("error") or not isinstance(data.get("output"), list):
        raise Problem("响应未完成、过大或格式异常。" + UNKNOWN, 5)
    texts = []
    for item in data["output"]:
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        parts = item.get("content")
        if (item.get("role") != "assistant" or item.get("status") != "completed"
                or not isinstance(parts, list)):
            raise Problem("返回消息不完整。" + UNKNOWN, 5)
        for part in parts:
            if (not isinstance(part, dict) or part.get("type") != "output_text"
                    or not isinstance(part.get("text"), str)):
                raise Problem("模型拒答或返回非文本。请调整任务并检查用量。", 5)
            texts.append(part["text"])
    value = "\n".join(texts)
    if not value.strip() or unsafe(value.replace("\r\n", "\n")) or (key and key in value) or SECRET.search(value):
        raise Problem("没有安全可显示的文本。请检查任务、敏感内容和用量。", 5)
    return value


def simulate(case):
    if case == "cancel":
        raise KeyboardInterrupt()
    if case == "missing-key":
        raise missing_key()
    if case == "timeout":
        raise TimeoutError()
    errors = {"400": (400, "invalid_request_error"), "401": (401, "invalid_api_key"),
              "rate-limit": (429, "rate_limit_exceeded"), "quota": (429, "credit_balance_exhausted"),
              "spend-limit": (429, "project_spend_limit_exceeded"), "unknown-429": (429, None)}
    if case in errors:
        status, code = errors[case]
        return status, json.dumps({"error": {"code": code}}).encode()
    answer = "def unique(items):\n    return list(dict.fromkeys(items))\n\nassert unique([3, 1, 3, 2]) == [3, 1, 2]\nassert unique([]) == []"
    return 200, json.dumps({
        "status": "incomplete" if case == "incomplete" else "completed",
        "output": [{"type": "message", "role": "assistant", "status": "completed",
                    "content": [{"type": "output_text", "text": answer}]}]}).encode()


def run(args):
    if not args.action:
        return
    if args.action == "connect":
        return connect()
    if args.action == "setup":
        return setup()
    if args.action == "mode":
        grant, _ = preferences()
        print("自动分担可用" if auto_ready(grant) else "自动分担关闭或不可用")
        return
    if args.action in ("grant", "inspect", "run", "retry", "read", "status", "revoke", "assist", "manual"):
        return scoped(args)
    live = args.action == "send"
    if live:
        terminal()
        if args.task == "-":
            raise Problem("真实发送须指定任务文件，终端输入保留给授权。")
    # One-off commands remain independent of the private, persistent skill settings.
    if args.action == "demo" and args.task in (None, "examples/task.txt"):
        args.task = str(Path(__file__).resolve().parents[1] / "examples" / "task.txt")
    payload = request_bytes(args.model, args.task, effort=args.effort if args.effort is not None else "default")
    if not live:
        print("【本地预览】未联网。" if args.action == "preview" else
              "【离线模拟】固定的保序去重样例，无论输入什么都不会请求模型。")
    preview(payload)
    if args.action == "preview":
        return
    key = None
    if live:
        if input("仅本次可能收费。输入「确认发送」授权，其他输入取消 > ") != "确认发送":
            raise Problem("已取消，未发送。", 6)
        key = read_key()
        print("正在发送一次请求，此后中断可能仍会计费。", flush=True)
    answer = exchange(payload, key, None if live else args.case)
    print("【模型建议，未执行】" if live else "【模拟建议，未执行】")
    print(answer)


def exchange(payload, key, case=None):
    try:
        status, raw = post(payload, key) if case is None else simulate(case)
    except TimeoutError:
        raise Problem("请求超时。" + UNKNOWN, 5) from None
    except KeyboardInterrupt:
        raise Problem("已取消等待。" + UNKNOWN, 6) from None
    except (OSError, http.client.HTTPException):
        raise Problem("网络或安全连接失败。" + UNKNOWN, 5) from None
    return result(status, raw, key)


STATE = "handoffs.json"
SCOPE = [URL, 32768, 4096, False]
HOME = ".openai-handoff"


@contextlib.contextmanager
def private_directory(root, name, create=False):
    if create:
        try:
            os.mkdir(name, 0o700, dir_fd=root)
        except FileExistsError:
            pass
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY, dir_fd=root)
    try:
        check_private(os.fstat(fd), directory=True)
        yield fd
    finally:
        os.close(fd)


def local_text(root, name):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root)
    with os.fdopen(fd, "rb") as stream:
        check_private(os.fstat(stream.fileno()))
        return stream.read().decode("utf-8")


def persist(root, name, data):
    temporary = "." + uuid.uuid4().hex
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    fd = os.open(temporary, flags, 0o600, dir_fd=root)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data.encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, name, src_dir_fd=root, dst_dir_fd=root)
        os.fsync(root)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary, dir_fd=root)
        raise


def save_state(root, state):
    persist(root, STATE, json.dumps(state, ensure_ascii=False))


def auto_ready(grant):
    # Existing grants are manual, even when they permit stdin.
    return bool(grant and grant.get("auto") is True and grant.get("stdin") is True
                and same_grant(grant, grant["model"], key_stamp(), False))


def show_status(grant):
    if not grant:
        print("免重复确认已关闭。原来的一次性入口仍可用。")
        return
    print("持续授权已暂停" if grant.get("stopped") else "持续授权已开启",
          grant["model"], "· 无本地次数或期限限制，未查询余额。")
    print("推理强度", LABELS[checked_effort(grant["model"], grant.get("effort", "default"))])
    if grant.get("stopped"):
        print(grant["stopped"])
    print("自动分担可用" if auto_ready(grant) else "自动分担未启用或不可用")
    print("投递目录", Path.home() / HOME / "tasks")
    print("允许直接传入任务正文" if grant.get("stdin") else "只允许投递目录内的指定文件")


def authorize(root, state, args):
    terminal()
    if args.auto and args.files_only:
        raise Problem("仅指定文件时不能开启自动分担。")
    if args.auto:
        print("本机同一用户的 Codex 可跨项目自动发送脱敏需求摘要，分担独立编程和长输出任务。"
              "每次调用可能单独收费，Plus 不含订阅赠额。")
    model = validate_model(args.model)
    effort = checked_effort(model, args.effort if args.effort is not None
                            else state.get("efforts", {}).get(model, "default"))
    print("推理强度", LABELS[effort])
    print("启用后将替换原授权。仅允许当前个人项目密钥和", model, URL)
    print("投递目录", Path.home() / HOME / "tasks")
    print("仅允许指定文件。" if args.files_only else "同时授权标准输入中的任务全文，由调用方选择内容。")
    print("无次数、期限或金额上限。每次最多发送 32 KiB，最多输出 4096 个标记。"
          "可能持续扣付费余额，含自动充值。明确收到余额耗尽、用量上限或认证失败后暂停。")
    print("包括授权后新增的文件。有此系统用户权限的程序能调用 run。"
          "不会自动监视目录。可用 inspect 预览，revoke 关闭。")
    if input("同意上述范围内不再逐次确认，请输入「开启授权」 > ") != "开启授权":
        raise Problem("已取消，未改变授权。", 6)
    try:
        os.stat(KEYNAME, dir_fd=root, follow_symlinks=False)
    except FileNotFoundError:
        setup()
    apply_grant(root, state, model, args.files_only, effort, args.auto)
    show_status(state["grant"])


def apply_grant(root, state, model, files_only, effort, auto=False):
    _, identity = read_key(with_identity=True)
    with private_directory(root, "tasks", True) as folder, private_directory(root, "results", True):
        info = os.fstat(folder)
    state["grant"] = {"model": model, "key": identity, "scope": SCOPE, "stdin": not files_only,
                      "folder": [info.st_dev, info.st_ino], "auto": auto}
    remember_effort(root, state, effort)


def remember_effort(root, state, effort):
    model = state["grant"]["model"]
    state["grant"]["effort"] = checked_effort(model, effort)
    state.setdefault("efforts", {})[model] = effort
    save_state(root, state)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def receipt(root, record, full=False, cached=True):
    if "error" in record:
        raise Problem("上次未成功，本次未重发。" + record["error"], 5)
    try:
        with private_directory(root, "results") as dest:
            text = local_text(dest, record["file"])
    except FileNotFoundError:
        raise Problem("上次可能已发送，完整结果不可用。不会重发，请先核对用量。", 5) from None
    if record.get("output") != digest(text.encode()):
        raise Problem("本地结果缺少校验或已改变。未重发，请检查专用结果目录。", 5)
    if full:
        sys.stdout.buffer.write(text.encode())
    else:
        print("已复用，未发请求。" if cached else "已完成一次请求。", len(text), "字。完整建议未执行，保存在")
        print(Path.home() / HOME / "results" / record["file"])


def assist_payload(grant, kind):
    if not auto_ready(grant):
        raise Problem("自动分担未开启或授权已失效。交给 Codex 继续，未发送。", 3)
    summary = task_text("-").strip()
    if (len(summary.encode()) > 3072 or
            re.search(r"(?i)(?:\S+@\S+|https?://|(?:^|\s)(?:/|~/|[a-z]:\\)|\x60\x60\x60|BEGIN .*KEY)", summary)):
        raise Problem("自动分担只接收简短脱敏摘要。请由 Codex 本地处理。")
    job = {"code": "按给定接口和约束写出完整可独立验证的实现，注明必要假设。",
           "tests": "编写可独立核验的测试用例，包含边界条件。",
           "long": "根据给定要求完成独立交付物，遵循约定格式和验收条件。"}[kind]
    data = {"model": validate_model(grant["model"]), "store": False, "max_output_tokens": 4096,
            "input": job + "仅输出建议，不执行操作，不索取其他数据。\n" + summary}
    effort = checked_effort(grant["model"], grant.get("effort", "default"))
    if effort != "default":
        data["reasoning"] = {"effort": effort}
    return json.dumps(data, ensure_ascii=False, indent=2).encode()


def dispatch(root, state, args):
    grant = state["grant"]
    if args.action == "assist":
        payload = assist_payload(grant, args.kind)
        label = {"code": "独立编程", "tests": "批量测试", "long": "独立长任务"}[args.kind]
        name = label + "-" + digest(payload)[:24] + ".txt"
    else:
        name = args.task
    if not re.fullmatch(r"[\w一-鿿][\w一-鿿 .-]{0,57}\.(txt|md)", name) or SECRET.search(name):
        raise Problem("请给出投递目录中的普通 .txt 或 .md 文件名，不含路径或凭据。")
    jobs = state["jobs"]
    if args.action == "read":
        if name not in jobs:
            raise Problem("没有该任务的本地回执。")
        return receipt(root, jobs[name], full=True)
    if not grant or grant["scope"] != SCOPE:
        raise Problem("未开启对应授权。请本人在私有终端使用 grant，已有结果可用 read。", 3)
    effort = grant.get("effort", "default")
    if args.action != "assist":
        if args.stdin:
            if not grant.get("stdin"):
                raise Problem("本次只授权了投递文件，不接受直接正文。", 3)
            payload = request_bytes(grant["model"], "-", effort=effort)
        else:
            with private_directory(root, "tasks") as folder:
                info = os.fstat(folder)
                if grant["folder"] != [info.st_dev, info.st_ino]:
                    raise Problem("投递目录已更换，原授权不适用。", 3)
                payload = request_bytes(grant["model"], name, folder, effort)
        if args.action == "inspect":
            return preview(payload)
    stamp = digest(payload)
    if name in jobs and jobs[name]["request"] != stamp:
        raise Problem("同名任务的内容、模型或推理强度有变。原结果保留，新任务请另取名。")
    previous = next((job for job in jobs.values() if job["request"] == stamp), None)
    if args.action == "retry":
        if not previous or not previous.get("rejected") or name not in jobs:
            raise Problem("只允许明确重试同名、同内容、确定被拒的任务。未发送。")
    elif previous:
        if name not in jobs:
            jobs[name] = previous
            save_state(root, state)
        return receipt(root, previous)
    if grant.get("stopped"):
        raise Problem("持续授权已暂停，本次未发送。" + grant["stopped"], 3)
    key, identity = read_key(with_identity=True)
    if identity != grant["key"]:
        raise Problem("专用密钥文件已更换，原授权不适用。", 3)
    with private_directory(root, "results") as dest:
        output = name + ".result.txt"
        try:
            os.stat(output, dir_fd=dest, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise Problem("同名结果已存在，不覆盖、不重发。")
        # Commit the reservation before touching the network. Crash recovery fails closed.
        record = jobs[name] = {"request": stamp, "file": output}
        for alias, job in jobs.items():
            if job["request"] == stamp:
                jobs[alias] = record
        save_state(root, state)
        try:
            answer = exchange(payload, key)
        except Problem as exc:
            record["rejected"] = isinstance(exc, (StopAuthorization, Rejected))
            if isinstance(exc, StopAuthorization):
                grant["stopped"] = str(exc)
                exc = Problem(str(exc) + " 持续授权已暂停，核实后可用 grant 恢复。", exc.code)
            record["error"] = str(exc)
            save_state(root, state)
            raise exc from None
        record["output"] = digest(answer.encode())
        save_state(root, state)
        persist(dest, output, answer)
    receipt(root, record, cached=False)


def load_state(root):
    try:
        return json.loads(local_text(root, STATE))
    except FileNotFoundError:
        return {"grant": None, "jobs": {}}


def scoped(args):
    try:
        with key_dir(create=args.action == "grant") as root:
            # One local writer through dispatch and completion. OS releases the lock on exit.
            fcntl.flock(root, fcntl.LOCK_EX | fcntl.LOCK_NB)
            state = load_state(root)
            if args.action == "grant":
                return authorize(root, state, args)
            if args.action == "status":
                return show_status(state["grant"])
            if args.action == "manual":
                if state["grant"]:
                    state["grant"]["auto"] = False
                    save_state(root, state)
                print("已关闭自动分担，手动授权不变。")
                return
            if args.action == "revoke":
                state["grant"] = None
                save_state(root, state)
                return show_status(None)
            return dispatch(root, state, args)
    except BlockingIOError:
        raise Problem("另一任务正在处理，本次操作未执行。结束后可直接查看本地结果。", 5) from None
    except FileNotFoundError:
        raise Problem("未找到专用目录或回执。首次使用请本人在私有终端开启授权。", 3) from None


def key_stamp():
    """Check metadata only. Never populate a password widget from disk."""
    try:
        with key_dir() as root:
            info = os.stat(KEYNAME, dir_fd=root, follow_symlinks=False)
            check_private(info)
            return [info.st_dev, info.st_ino, info.st_ctime_ns, info.st_mtime_ns]
    except FileNotFoundError:
        return None


def preferences():
    try:
        with key_dir() as root:
            state = load_state(root)
            return state["grant"] or {}, state.get("efforts", {})
    except FileNotFoundError:
        return {}, {}


def same_grant(grant, model, seen, files_only):
    return bool(seen and grant and not grant.get("stopped") and grant["model"] == model
                and grant["key"] == seen and grant["scope"] == SCOPE
                and grant["stdin"] == (not files_only))


def save_connection(model, secret, seen, files_only, consent, effort=None, auto=None, expected_auto=None):
    if auto is True and files_only:
        raise Problem("仅指定文件时不能开启自动分担。")
    if not consent and seen is None:
        raise Problem("请先阅读和选择授权范围。")
    model = validate_model(model)
    if seen is None:
        validate_key(secret)
    elif secret:
        raise Problem("已有密钥，不能覆盖。")
    with key_dir(create=True) as root:
        fcntl.flock(root, fcntl.LOCK_EX | fcntl.LOCK_NB)
        state = load_state(root)
        if key_stamp() != seen or (expected_auto is not None and auto_ready(state["grant"]) != expected_auto):
            raise Problem("专用配置已变化。请关闭窗口再重新连接。")
        if effort is None:
            effort = state.get("efforts", {}).get(model, "default")
        checked_effort(model, effort)
        if same_grant(state["grant"], model, seen, files_only):
            if auto is not None:
                state["grant"]["auto"] = auto
            remember_effort(root, state, effort)
            return
        if not consent:
            raise Problem("模型或授权范围有变化，请先核对并同意授权。")
        if seen is None:
            store_key(root, secret)
        apply_grant(root, state, model, files_only, effort, auto is True)


def window_settings(seen):
    active, saved = preferences()
    model = active.get("model", "")
    files = bool(active) and not active.get("stdin")
    return dict(model=model, saved=saved, known=EFFORTS, hasKey=seen is not None,
                auto=auto_ready(active), filesOnly=files, active=same_grant(active, model, seen, files))


def serve_window(channel, seen):
    """One private local channel. The UI gets no existing key, task, or receipt."""
    channel.settimeout(20)
    initial = window_settings(seen)
    channel.sendall(json.dumps(initial).encode() + b"\n")
    with channel.makefile("rb") as stream:
        if stream.readline(32) != b"ready\n":
            raise Problem("本机界面启动失败，请检查图形环境。")
        channel.settimeout(None)
        print("本机连接窗口已启动。请在窗口里操作。", flush=True)
        while True:
            line = stream.readline(16384)
            if not line:
                raise Problem("已取消连接。", 6)
            if not line.endswith(b"\n"):
                raise Problem("输入过长，请重新打开设置。")
            choice = json.loads(line)
            if (not isinstance(choice, dict) or
                    any(type(choice.get(k)) is not str for k in ("model", "effort", "secret")) or
                    ("auto" in choice and type(choice["auto"]) is not bool) or
                    any(type(choice.get(k)) is not bool for k in ("filesOnly", "consent"))):
                raise Problem("未识别本机窗口的设置。")
            try:
                save_connection(choice["model"], choice["secret"], seen, choice["filesOnly"],
                                choice["consent"], choice["effort"], choice.get("auto"), initial["auto"])
            except Problem as exc:
                channel.sendall((str(exc) + "\n").encode())
            except OSError:
                channel.sendall("保存未完成。请检查文件权限或其他在途任务。\n".encode())
            else:
                channel.sendall(b"\n")
                print("本机设置已保存，本次未调用 API。", flush=True)
                return
            finally:
                del line, choice


def connect():
    if sys.platform == "darwin":
        import platform
        import socket
        import subprocess
        import tempfile
        source = Path(__file__).resolve().with_name("moonlight.swift")
        if int(platform.mac_ver()[0].split(".")[0] or "0") >= 13 and source.is_file():
            env = {k: os.environ[k] for k in ("HOME", "TMPDIR", "USER", "LOGNAME", "LANG") if k in os.environ}
            env["PATH"] = os.defpath
            with tempfile.TemporaryDirectory(prefix="handoff-") as tmp:
                window = str(Path(tmp) / "moonlight")
                silent = dict(cwd=tmp, env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                try:
                    subprocess.run(["/usr/bin/xcode-select", "-p"], **silent, timeout=5, check=True)
                    print("正在准备本机连接窗口…", flush=True)
                    subprocess.run(["/usr/bin/xcrun", "swiftc", str(source),
                                    "-module-cache-path", str(Path(tmp) / "modules"),
                                    "-o", window], **silent, timeout=100, check=True)
                except (OSError, subprocess.SubprocessError):
                    print("未能准备月光窗口，改用中文简洁窗口。", flush=True)
                else:
                    seen = key_stamp()
                    channel, child = socket.socketpair()
                    with channel, child:
                        with subprocess.Popen([window, str(child.fileno())],
                                              pass_fds=(child.fileno(),), **silent) as proc:
                            child.close()
                            try:
                                serve_window(channel, seen)
                                proc.wait()
                            finally:
                                if proc.poll() is None:
                                    proc.terminate()
                    return
    return tk_connect()


def tk_connect():
    try:
        import tkinter as tk
        from tkinter import ttk
        from tkinter import messagebox

        class Window(tk.Tk):
            def readprofile(self, *_):
                pass

            def report_callback_exception(self, *_):
                messagebox.showerror("连接未完成", "请检查本机配置，未发起网络请求。", parent=self)

        window = Window(className="Handoff")
    except Exception:
        raise Problem("无法打开本机窗口。请按使用说明在本人私有终端运行 grant --model 模型名。") from None

    window.withdraw()
    window.title("codexAPIConn · 连接设置")
    window.resizable(False, False)
    seen = key_stamp()
    active, saved = preferences()
    current = active.get("model", "")
    form = ttk.Frame(window, padding=(24, 20))
    form.grid()
    selected = tk.StringVar(window, "")
    files = tk.BooleanVar(window, bool(active) and not active.get("stdin"))
    consent = tk.BooleanVar(window, False)
    completed = False

    def line(row, text, heading=False):
        style = {"font": ("Helvetica", 15, "bold")} if heading else {}
        ttk.Label(form, text=text, wraplength=520, justify="left", **style).grid(
            column=0, row=row, columnspan=2, sticky="w", pady=(9 if heading else 3, 3))

    line(0, "连接自己的 OpenAI 项目", True)
    line(1, "推理强度按模型记忆。强度越高可能越慢、花费越多。保存时不联网。")
    choices = [("gpt-6.2-sol", "GPT-6.2 Sol    日常编程"),
               ("gpt-6.3-astra", "GPT-6.3 Astra    复杂任务"),
               ("gpt-6.2-astra", "GPT-6.2 Astra    代码与推理"),
               ("custom", "自填模型名")]
    for row, (value, label) in enumerate(choices, 2):
        ttk.Radiobutton(form, text=label, value=value, variable=selected).grid(
            row=row, column=0, sticky="w", pady=3)
    listed = {value for value, _ in choices[:-1]}
    custom_name = tk.StringVar(window, current if current not in listed else "")
    custom = ttk.Entry(form, width=22, textvariable=custom_name)
    custom.grid(row=5, column=1, sticky="ew")
    custom.bind("<FocusIn>", lambda _: selected.set("custom"))
    effort_box = ttk.Frame(form)
    effort_box.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(10, 6))
    ttk.Label(effort_box, text="推理强度", font=("Helvetica", 15, "bold")).pack(side="left")
    effort_picker = ttk.Combobox(effort_box, state="readonly", width=24)
    effort_picker.pack(side="right")
    effort_info = ttk.Label(form, text="", wraplength=520)
    effort_info.grid(row=7, column=0, columnspan=2, sticky="w")
    line(8, "个人项目密钥", True)
    secret = ttk.Entry(form, show="•", exportselection=False, width=48)
    if seen is None:
        secret.grid(row=9, column=0, columnspan=2, sticky="ew", pady=4)
        line(10, "仅保存在本机本人可读的专用明文文件中。不要发到聊天里。")
    else:
        line(9, "沿用本机专用密钥。只改推理强度时，无需重新授权。")
    line(11, "持续授权 · 可能产生费用", True)
    line(12, URL + "\n手动提交或按下方授权分担任务。每次最多 32 KiB 输入，4096 个输出标记。"
         "不设次数、日期或总金额上限，可能使用付费余额和自动充值。"
         "同一系统用户下的程序也能调用。收到额度耗尽或认证失败后暂停。")
    for column, title in enumerate(("指定聊天正文或文件", "仅指定文件")):
        ttk.Radiobutton(form, variable=files, value=bool(column), text=title).grid(
            row=13, column=column, pady=(6, 2), sticky="w")
    original_auto = auto_ready(active)
    auto = tk.BooleanVar(window, False)
    automatic = ttk.Checkbutton(form, variable=auto, text="用 API 自动分担独立编程和长输出任务，可能另计费")
    automatic.grid(row=15, column=0, columnspan=2, sticky="w")
    line(16, "同一用户跨项目自动发送脱敏需求摘要。Plus 不含赠额。仅指定文件时不可用。")
    enabled = ttk.Label(form, text="已开启持续授权。调整推理强度无需重新授权。")
    consent_box = ttk.Checkbutton(form, variable=consent, text="我同意持续调用此模型，替换原授权，后续任务无需逐次确认")
    consent_box.grid(row=14, column=0, columnspan=2, pady=4, sticky="w")

    def model_name():
        return custom_name.get().strip() if selected.get() == "custom" else selected.get()

    def refresh_consent(*_):
        consent.set(False)
        unchanged = same_grant(active, model_name(), seen, files.get())
        consent_box.grid_remove()
        enabled.grid_remove()
        (enabled if unchanged else consent_box).grid(row=14, column=0, columnspan=2, pady=4, sticky="w")
        auto.set(unchanged and active.get("auto") is True and not files.get())
        automatic.configure(state="disabled" if files.get() else "normal")
        submit.configure(text="保存设置" if unchanged else "保存并授权")

    def refresh_effort(*_):
        model = model_name()
        options = levels(model)
        effort_picker.configure(values=[LABELS[x].split(" · ")[0] for x in options],
                                state="readonly" if len(options) > 1 else "disabled")
        previous = saved.get(model, "default")
        effort_picker.current(options.index(previous) if previous in options else 0)
        if model in EFFORTS:
            hint = "本机会分别记住每个模型的推理强度。"
        else:
            hint = "尚未核实此型号的档位，使用接口默认。" if model else "选择模型后显示可用档位。"
        effort_info.configure(text=hint)
        refresh_consent()

    def close(*_):
        secret.delete(0, "end")
        window.destroy()

    def save():
        nonlocal completed
        model = model_name()
        if not model:
            messagebox.showwarning("请选择模型", "选择一个模型或填写项目支持的模型名。", parent=window)
            return
        try:
            effort = levels(model)[effort_picker.current()]
            save_connection(model, secret.get(), seen, files.get(), consent.get(), effort, auto.get(), original_auto)
        except Problem as exc:
            messagebox.showwarning("尚未连接", str(exc), parent=window)
            return
        except Exception:
            messagebox.showerror("尚未连接", "请检查专用目录权限或稍后再试。未发起网络请求。", parent=window)
            return
        completed = True
        secret.delete(0, "end")
        messagebox.showinfo("本机设置已保存", model + " · " + LABELS[effort] +
                            "\n后续调用会沿用这项设置。本次保存没有发起请求。", parent=window)
        close()

    footer = ttk.Frame(form)
    footer.grid(row=17, column=0, columnspan=2, sticky="e", pady=(14, 0))
    ttk.Button(footer, text="取消", command=close).pack(side="left", padx=6)
    submit = ttk.Button(footer, text="保存并授权", command=save)
    submit.pack(side="left")
    selected.trace_add("write", refresh_effort)
    custom_name.trace_add("write", refresh_effort)
    files.trace_add("write", refresh_consent)
    selected.set(current if current in listed or not current else "custom")
    window.protocol("WM_DELETE_WINDOW", close)
    window.bind("<Escape>", close)
    window.update_idletasks()
    window.geometry("+%d+%d" % (max(0, (window.winfo_screenwidth()-window.winfo_reqwidth())//2),
                                 max(0, (window.winfo_screenheight()-window.winfo_reqheight())//2)))
    window.deiconify()
    window.lift()
    window.attributes("-topmost", True)
    window.after(800, lambda: window.attributes("-topmost", False))
    window.update_idletasks()
    print("本机连接窗口已启动。密钥只在窗口中输入。", flush=True)
    window.mainloop()
    if not completed:
        raise Problem("已取消连接。", 6)
    print("本机设置已保存，本次未调用 API。")


def main(argv=None):
    try:
        run(arguments(argv))
        return 0
    except Problem as exc:
        print(str(exc), file=sys.stderr)
        return exc.code
    except (KeyboardInterrupt, EOFError):
        print("已取消。若已开始发送，请核对项目用量。", file=sys.stderr)
        return 6
    except getpass.GetPassWarning:
        print("无法隐藏输入，未保存密钥。请使用私有终端。", file=sys.stderr)
        return 3
    except Exception:
        print("本地操作或响应处理异常。检查文件权限、编码与终端。若已发送，请核对用量。", file=sys.stderr)
        return 5


if __name__ == "__main__":
    sys.exit(main())
