"""Exercise the packaged commands with a real local pseudo-terminal, offline."""
import errno
import os
from pathlib import Path
import pty
import select
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLI = [sys.executable, "-I", "-B", str(ROOT / "scripts/handoff.py")]
ARGS = ["--model", "gpt-6.3-astra", "--task", str(ROOT / "examples/task.txt")]


class EntryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.env = {"HOME": str(self.home), "LC_ALL": "en_US.UTF-8"}
        self.path = self.home / ".openai-handoff" / "project-key"

    def interactive(self, argv, prompt, reply):
        # Child runs in a new session. getpass can only use this synthetic tty.
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        try:
            child = subprocess.Popen(CLI + argv, cwd=self.home, env=self.env,
                                     stdin=slave, stdout=slave, stderr=slave,
                                     start_new_session=True)
        finally:
            os.close(slave)
        output = bytearray()
        answered = False
        stop = time.monotonic() + 8
        try:
            while time.monotonic() < stop:
                if not select.select([master], [], [], 0.15)[0]:
                    if child.poll() is not None:
                        break
                    continue
                try:
                    chunk = os.read(master, 4096)
                except OSError as exc:
                    if exc.errno == errno.EIO:
                        break
                    raise
                if not chunk:
                    break
                output.extend(chunk)
                if not answered and prompt.encode() in output:
                    os.write(master, reply.encode() + b"\n")
                    answered = True
            code = child.wait(timeout=2)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
        self.assertTrue(answered, "没有出现预期的交互提示")
        return code, output.decode()

    def test_hidden_setup(self):
        fake = "sk-" + "proj-" + "synthetic_only_" * 3
        code, display = self.interactive(["setup"], "（隐藏输入）", fake)
        self.assertNotIn(fake, display)
        self.assertEqual(code, 0)
        self.assertTrue(self.path.read_text() == fake)

    def test_terminal_cancellation_without_key(self):
        code, display = self.interactive(["send", *ARGS], "其他输入取消 >", "")
        self.assertEqual(code, 6)
        self.assertIn("未发送", display)
        self.assertIn("unique(items)", display)
        self.assertFalse(self.path.exists())

    def test_terminal_authorized_but_no_key(self):
        code, display = self.interactive(["send", *ARGS], "其他输入取消 >", "确认发送")
        self.assertEqual(code, 3)
        self.assertIn("缺少本机专用密钥", display)
        self.assertFalse(self.path.exists())

    def test_piped_confirmation_rejected(self):
        run = subprocess.run(CLI + ["send", *ARGS], cwd=self.home, env=self.env,
                             input="确认发送\n".encode(), capture_output=True, timeout=5)
        self.assertEqual(run.returncode, 2)
        self.assertIn("交互终端", run.stderr.decode())

    def test_cross_process_skill_grant_and_receipt(self):
        self.interactive(["setup"], "（隐藏输入）", "sk-" + "proj-" + "synthetic_only_" * 3)
        code, display = self.interactive(["grant", "--model", ARGS[1]],
                                         "开启授权」 >", "开启授权")
        self.assertEqual(code, 0, display)
        # Only replace the HTTP transport. Block sockets even if the adapter regresses.
        runner = """
import importlib.util, pathlib, sys
def offline(event, args):
    if event.startswith("socket."):
        raise RuntimeError("offline")
sys.addaudithook(offline)
spec = importlib.util.spec_from_file_location('local', sys.argv[1])
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)
def fake_post(payload, key):
    pathlib.Path('one-request').touch(exist_ok=False)
    return app.simulate("success")
app.post = fake_post
raise SystemExit(app.main(sys.argv[2:]))
"""
        commands = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        line = next(x for x in commands.splitlines() if x.startswith("python3 ") and " run " in x)
        self.assertEqual(line.split(), ["python3", "-I", "-B", "scripts/handoff.py",
                                        "run", "--task", "保序去重.txt"])
        task = self.home / ".openai-handoff" / "tasks" / "保序去重.txt"
        task.write_bytes((ROOT / "examples/task.txt").read_bytes())
        def command(*args, stdin=b""):
            return subprocess.run([sys.executable, "-I", "-B", "-c", runner, CLI[-1], *args],
                                  cwd=self.home, env=self.env, input=stdin, capture_output=True,
                                  check=True, timeout=5).stdout
        first = command(*line.split()[4:])
        self.assertIn("已完成一次请求", first.decode())
        self.assertNotIn("def unique", first.decode())
        self.assertIn("已复用", command("run", "--task", "正文.md", "--stdin",
                                       stdin=task.read_bytes()).decode())
        self.assertIn("持续授权已开启", command("status").decode())
        command("revoke")
        task.unlink()
        self.path.unlink()
        answer = command("read", "--task", "正文.md")
        self.assertEqual(answer, Path(first.decode().splitlines()[-1]).read_bytes())
        self.assertIn("def unique", answer.decode())

    def test_moved_folder_and_symlink_ignore_cwd_decoy(self):
        folder = self.home / "移动后的 技能"
        for filename in ("__main__.py", "scripts/handoff.py", "scripts/moonlight.swift", "examples/task.txt"):
            dest = folder / filename
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / filename, dest)
        alias = self.home / "别名"
        alias.symlink_to(folder, target_is_directory=True)
        (self.home / "examples").mkdir()
        (self.home / "examples/task.txt").write_text("unrelated decoy")
        for target, more in ((folder, []), (alias / "scripts/handoff.py", ["--task", "examples/task.txt"])):
            proc = subprocess.run([sys.executable, "-I", "-B", target.name if target == folder else str(target),
                                   "demo", *ARGS[:2], *more], env=self.env, cwd=self.home,
                                  capture_output=True, check=True, timeout=10)
            self.assertIn("保留每个整数", proc.stdout.decode())
            self.assertNotIn("unrelated decoy", proc.stdout.decode())
        self.assertFalse(self.path.parent.exists())

    def test_local_document_references_stay_in_bundle(self):
        for doc in [*ROOT.glob("*.md"), ROOT / "agents/openai.yaml"]:
            source = doc.read_text(encoding="utf-8")
            self.assertNotRegex(source, r"(?:~/|/(?:Users|home|private|tmp|opt|var)/|file://|[A-Za-z]:\\\\)")
            for link in re.findall(r"\]\(([^)]+)\)", source):
                name = link.split("#")[0]
                if not name or name.startswith("https://"):
                    continue
                self.assertFalse(Path(name).is_absolute())
                target = (doc.parent / name).resolve()
                self.assertIn(ROOT, target.parents)
                self.assertTrue(target.is_file(), name)

    def test_skill_examples_match_standalone(self):
        text = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        policy = (ROOT / "agents" / "openai.yaml").read_text(encoding="utf-8")
        self.assertIn("allow_implicit_invocation: true", policy)
        self.assertIn("name: use-api", text)
        self.assertIn("$use-api", policy)
        for phrase in ("use API", "use token", "独立编程", "长输出"):
            self.assertIn(phrase, text.split("---")[1])
        lines = [line.split() for line in text.splitlines() if line.startswith("python3 ")]
        self.assertEqual([line[4] for line in lines], ["run", "demo"])
        lines = lines[1:]
        for line in lines:
            self.assertEqual(line, ["python3", "-I", "-B", "scripts/handoff.py",
                                    line[4], "--model", ARGS[1], "--task", "examples/task.txt"])
            skill = subprocess.run([sys.executable] + line[1:], env=self.env, cwd=ROOT,
                                   capture_output=True, check=True, timeout=5)
            terminal = subprocess.run(CLI + [line[4], *ARGS], env=self.env, cwd=self.home,
                                      capture_output=True, check=True, timeout=5)
            self.assertEqual(skill.stdout, terminal.stdout)
            self.assertIn("unique(items)", terminal.stdout.decode())
        self.assertFalse(self.path.parent.exists())


if __name__ == "__main__":
    unittest.main()
