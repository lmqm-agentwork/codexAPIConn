import SwiftUI
import AppKit

struct Setup: Codable {
    let model: String, known: [String:[String]], saved: [String:String]
    let hasKey: Bool, active: Bool, filesOnly: Bool, auto: Bool
}
struct Choice: Encodable {
    let model: String, effort: String, secret: String
    let filesOnly: Bool, consent: Bool, auto: Bool
}

extension Color {
    init(hex n: Int) {
        self.init(.sRGB, red: Double(n >> 16) / 255, green: Double((n >> 8) & 255) / 255,
                  blue: Double(n & 255) / 255, opacity: 1)
    }
}
let ice = Color(hex:0xBDE6FF), muted = Color(hex:0xC0CEE6)
let line = Color.white.opacity(0.16)
let models = [("gpt-6.2-sol","GPT-6.2 Sol"), ("gpt-6.3-astra","GPT-6.3 Astra"),
              ("gpt-6.2-astra","GPT-6.2 Astra"), ("gpt-6-luna","GPT-6 Luna"), ("custom","自填模型")]
let names = ["default":"模型默认", "none":"关闭", "low":"低", "medium":"中",
             "high":"高", "xhigh":"很高", "max":"最高"]

// Original vector landscape rendered locally at the screen's pixel density.
struct MoonLake: View {
    var body: some View {
        Canvas { g, size in
            let w = size.width, h = size.height, x = 151.0, y = h * 0.285, shore = h * 0.532
            var seed: UInt64 = 345
            func rand() -> Double {
                seed = seed &* 6364136223846793005 &+ 1442695040888963407
                return Double(seed >> 32) / 4294967296.0
            }
            func disc(_ cx: Double, _ cy: Double, _ r: Double) -> Path {
                Path(ellipseIn: CGRect(x:cx-r,y:cy-r,width:2*r,height:2*r))
            }
            func haze(_ cx: Double, _ cy: Double, _ r: Double, _ color: Color) {
                g.fill(disc(cx,cy,r),with:.radialGradient(Gradient(colors:[color,color.opacity(0)]),
                       center:CGPoint(x:cx,y:cy),startRadius:0,endRadius:r))
            }
            let sky = Gradient(stops:[.init(color:Color(hex:0x080F27),location:0),
                  .init(color:Color(hex:0x223567),location:0.27),
                  .init(color:Color(hex:0x687BB0),location:0.455),
                  .init(color:Color(hex:0xD3BBDD),location:0.54),
                  .init(color:Color(hex:0x334B79),location:0.55),
                  .init(color:Color(hex:0x0A142B),location:1)])
            g.fill(Path(CGRect(origin:.zero,size:size)),with:.linearGradient(sky,startPoint:.zero,endPoint:CGPoint(x:0,y:h)))
            haze(x,y+70,243,Color(hex:0x90C9FF).opacity(0.75))
            haze(w-65,60,370,Color(hex:0x7277EF).opacity(0.42))
            for i in 0..<560 {
                let px = rand()*w, py = rand()*shore, r = 0.22 + rand()*0.72
                g.fill(disc(px,py,r),with:.color(.white.opacity(rand()*0.68 + 0.15)))
                if i % 34 == 0 {
                    haze(px,py,7,ice.opacity(0.65))
                    g.fill(Path(CGRect(x:px-2.5,y:py-0.4,width:5,height:0.8)),with:.color(.white.opacity(0.72)))
                    g.fill(Path(CGRect(x:px-0.35,y:py-3,width:0.7,height:6)),with:.color(.white.opacity(0.85)))
                }
            }
            haze(x,y,136,ice.opacity(0.65))
            haze(x,y,77,.white.opacity(0.76))
            let radius = 47.0
            g.fill(disc(x,y,radius),with:.linearGradient(Gradient(colors:[.white,Color(hex:0xE1F2FF),Color(hex:0xACCAEE)]),
                   startPoint:CGPoint(x:x-23,y:y-33),endPoint:CGPoint(x:x+28,y:y+43)))
            g.drawLayer { layer in
                layer.clip(to:disc(x,y,radius))
                for _ in 0..<360 {
                    let px = x+rand()*92-46, py = y+rand()*92-46
                    let tone = rand() > 0.45 ? Color(hex:0x5986BF) : .white
                    layer.fill(disc(px,py,rand()*rand()*12+0.4),with:.color(tone.opacity(rand()*0.105)))
                }
            }
            for _ in 0..<45 {
                let px = rand()*w, py = shore-82+rand()*70
                g.fill(Path(ellipseIn:CGRect(x:px-84,y:py,width:rand()*158,height:rand()*4)),with:.color(.white.opacity(0.06)))
            }
            for j in 0..<4 {
                let colors = [0x7E89BA,0x516797,0x2D4677,0x142951]
                var ridge = Path()
                ridge.move(to:CGPoint(x:0,y:shore))
                var noise = 0.0
                for i in 0...Int(w) {
                    let px = Double(i)
                    noise = noise*0.91 + rand()*2-1
                    let d = min(1.0,abs(px-x)/165)
                    let wave = sin(px*0.045+Double(j)*2.2)*11 + sin(px*0.093+Double(j))*5
                    let height = (4-Double(j))*12 + d*(40+wave+noise*1.5) + wave*0.4 + noise
                    ridge.addLine(to:CGPoint(x:px,y:shore-max(0,height)))
                }
                ridge.addLine(to:CGPoint(x:w,y:shore))
                ridge.closeSubpath()
                g.fill(ridge,with:.color(Color(hex:colors[j])))
            }
            let water = Path(CGRect(x:0,y:shore,width:w,height:h-shore))
            g.fill(water,with:.linearGradient(Gradient(colors:[Color(hex:0x768FCC),Color(hex:0x20385F),Color(hex:0x080F24),Color(hex:0x080F24)]),
                   startPoint:CGPoint(x:0,y:shore),endPoint:CGPoint(x:0,y:h)))
            g.drawLayer { lake in
                lake.clip(to:water)
                for _ in 0..<1250 {
                    let px = rand()*w, py = shore+rand()*135
                    lake.fill(Path(CGRect(x:px,y:py,width:rand()*24,height:0.6)),with:.color(.white.opacity(rand()*0.1)))
                }
                for _ in 0..<430 {
                    let t = rand(), px = x+(rand()+rand()-1)*(12+t*73)
                    let py = shore+t*124
                    let l = 2+rand()*18
                    lake.fill(Path(ellipseIn:CGRect(x:px-l/2,y:py,width:l,height:0.5+rand()*1.2)),
                              with:.color(ice.opacity((1-t)*rand()*0.92)))
                }
            }
            for (base, dir) in [(0.0,1.0),(341.0,-1.0)] {
                for _ in 0..<120 {
                    let d = rand(), bx = base+dir*d*118, by = shore+54-d*43
                    let high = (1-d)*rand()*79+6
                    var pine = Path()
                    for i in 0..<11 {
                        let yy = by-high+high*Double(i)/12, b = high*(Double(i)+1)/66
                        pine.move(to:CGPoint(x:bx,y:yy))
                        pine.addLine(to:CGPoint(x:bx-b,y:yy+high/4))
                        pine.addLine(to:CGPoint(x:bx+b,y:yy+high/4))
                        pine.closeSubpath()
                    }
                    g.fill(pine,with:.color(Color(hex:0x0C1B36)))
                }
            }
            haze(w-95,h-36,280,Color(hex:0x385F9D).opacity(0.5))
        }.ignoresSafeArea()
    }
}

struct GlassField: ViewModifier {
    func body(content: Content) -> some View {
        content.padding(.horizontal,12).frame(height:40)
            .background(RoundedRectangle(cornerRadius:10).fill(.black.opacity(0.19)))
            .overlay(RoundedRectangle(cornerRadius:10).stroke(line))
    }
}

struct SetupView: View {
    let setup: Setup
    let commit: (Choice) -> String
    @State private var selected: String
    @State private var custom: String
    @State private var filesOnly: Bool
    @State private var draft: [String:String]
    @State private var auto: Bool
    @State private var consent = false
    @State private var secret = ""
    @State private var error = ""
    @State private var done = false
    @Environment(\.accessibilityReduceTransparency) private var solid
    init(_ setup: Setup, commit: @escaping (Choice) -> String) {
        self.setup = setup
        self.commit = commit
        let named = models.contains { $0.0 == setup.model }
        _selected = State(initialValue: named || setup.model.isEmpty ? setup.model : "custom")
        _custom = State(initialValue: named ? "" : setup.model)
        _filesOnly = State(initialValue: setup.filesOnly)
        _auto = State(initialValue: setup.auto && !setup.filesOnly)
        _draft = State(initialValue: setup.saved)
    }
    var model: String { selected == "custom" ? custom.trimmingCharacters(in:.whitespacesAndNewlines) : selected }
    var options: [String] { ["default"] + (setup.known[model] ?? []) }
    var effort: String {
        guard let value = draft[model], options.contains(value) else { return "default" }
        return value
    }
    var keep: Bool { setup.active && setup.model == model && setup.filesOnly == filesOnly }
    var ready: Bool { !model.isEmpty && (setup.hasKey || !secret.isEmpty) && (keep || consent) }
    func reset() { consent = false; auto = keep && setup.auto && !filesOnly; error = "" }
    func save() {
        guard ready && !done else { return }
        error = commit(Choice(model:model,effort:effort,secret:secret,filesOnly:filesOnly,consent:consent,auto:auto && !filesOnly))
        secret = ""
        done = error.isEmpty
    }
    func heading(_ text: String, symbol: String) -> some View {
        Label(text,systemImage:symbol).font(.system(size:14, weight:.semibold)).foregroundColor(.white)
    }
    var modelSection: some View {
        VStack(alignment:.leading,spacing:9) {
            HStack(spacing:16) {
                VStack(alignment:.leading,spacing:8) {
                    heading("选择模型", symbol:"cpu")
                    Menu {
                        ForEach(models, id:\.0) { entry in
                            Button(entry.1) { selected = entry.0; reset() }
                        }
                    } label: {
                        Text(models.first { $0.0 == selected }?.1 ?? "请选择模型")
                            .frame(maxWidth:.infinity,alignment:.leading)
                    }.menuStyle(.borderlessButton).modifier(GlassField()).accessibilityLabel("选择模型")
                }
                VStack(alignment:.leading, spacing:8) {
                    heading("推理强度", symbol:"dial.medium")
                    Menu {
                        ForEach(options,id:\.self) { value in
                            Button(names[value] ?? value) { draft[model] = value }
                        }
                    } label: {
                        Text(names[effort] ?? effort).frame(maxWidth:.infinity,alignment:.leading)
                    }.menuStyle(.borderlessButton).modifier(GlassField())
                     .disabled(options.count == 1).accessibilityLabel("推理强度")
                }
            }
            if selected == "custom" {
                TextField("填写项目支持的模型名", text:Binding(get:{ custom }, set:{ custom = $0; reset() }))
                    .textFieldStyle(.plain).modifier(GlassField())
            }
            Text(model.isEmpty ? "选择模型后会显示支持的推理强度。" :
                (options.count == 1 ? "未核实该模型的可用档位，将使用模型默认值。" : "每个模型单独记住强度。调高后可能更慢、费用更高。"))
                .font(.system(size:12)).foregroundColor(muted)
        }
    }
    var keySection: some View {
        VStack(alignment:.leading,spacing:8) {
            heading("个人项目密钥",symbol:"key")
            if setup.hasKey {
                HStack(spacing:8) {
                    Image(systemName:"checkmark.circle.fill").foregroundColor(Color(hex:0x8EE7CE))
                    Text("已保存在本机，无需再次输入").foregroundColor(muted)
                    Spacer()
                }.modifier(GlassField())
            } else {
                SecureField("粘贴项目密钥，输入时隐藏",text:$secret).textFieldStyle(.plain).modifier(GlassField())
                Text("密钥以明文保存在仅本人可读的文件中，请使用可信设备。").font(.system(size:12)).foregroundColor(muted)
            }
        }
    }
    func scopeButton(_ only: Bool, _ title: String, _ icon: String) -> some View {
        let selected = filesOnly == only
        return Button {
            if !selected { filesOnly = only; reset() }
        } label: {
            HStack(spacing:7) {
                Image(systemName: selected ? "checkmark.circle.fill" : icon)
                Text(title).fontWeight(.medium)
            }.frame(maxWidth:.infinity,minHeight:38)
             .background(RoundedRectangle(cornerRadius:9).fill(ice.opacity(selected ? 0.18 : 0)))
             .overlay(RoundedRectangle(cornerRadius:9).stroke(ice.opacity(selected ? 0.57 : 0)))
             .foregroundColor(selected ? .white : muted).contentShape(Rectangle())
        }.buttonStyle(.plain).accessibilityAddTraits(selected ? .isSelected : [])
    }
    var scopeSection: some View {
        VStack(alignment:.leading, spacing:8) {
            heading("允许发送的内容",symbol:"paperplane")
            HStack(spacing:3) {
                scopeButton(false,"指定聊天正文或文件","text.bubble")
                scopeButton(true,"仅指定文件","doc")
            }.padding(3).background(.black.opacity(0.20),in:RoundedRectangle(cornerRadius:12))
            Text(filesOnly ? "只发送你放进投递目录并点名的文件，聊天正文不会发出。"
                 : auto ? "允许发送你指定的内容，以及自动分担所需的脱敏摘要。" : "每次只发你点名的文字或文件，不会发送整段聊天。")
                .foregroundColor(muted).font(.system(size:12))
        }
    }
    var permission: some View {
        VStack(alignment:.leading,spacing:8) {
            if keep {
                Label("已开启持续授权",systemImage:"checkmark.shield.fill")
                    .font(.system(size:14,weight:.semibold)).foregroundColor(Color(hex:0x9AE9D5))
            } else {
                Toggle("我同意持续调用此模型，后续任务无需逐次确认", isOn:$consent)
                   .toggleStyle(.checkbox).font(.system(size:14,weight:.semibold))
            }
            Text(keep ? "只改推理强度无需重新授权。可随时撤销。" :
                 setup.active ? "保存后替换原授权。同一系统用户下的程序也能调用。" : "可随时撤销。同一系统用户下的程序也能调用。")
                .font(.system(size:12)).foregroundColor(muted)
            Toggle("用 API 自动分担独立编程和长输出任务", isOn:$auto)
                .toggleStyle(.checkbox).font(.system(size:14,weight:.semibold)).disabled(filesOnly)
            Text(filesOnly ? "仅指定文件时无法自动发送需求摘要。" :
                 "跨项目发送脱敏摘要，无需逐次确认。API 费用另计。")
                .font(.system(size:12)).foregroundColor(muted).fixedSize(horizontal:false,vertical:true)
            HStack(alignment:.top,spacing:8) {
                Image(systemName:"exclamationmark.triangle").foregroundColor(Color(hex:0xFFDAA2))
                Text("按项目用量计费，无本地金额上限。赠额用完后可能继续扣费或自动充值，收到余额耗尽提示后暂停。")
                    .font(.system(size:12)).foregroundColor(Color(hex:0xFFE4BA))
                    .lineSpacing(3).fixedSize(horizontal:false,vertical:true)
            }.padding(11).frame(maxWidth:.infinity,alignment:.leading)
                .background(Color(hex:0xF7C48D).opacity(0.08),in:RoundedRectangle(cornerRadius:10))
        }
    }
    var actions: some View {
        HStack(spacing:14) {
            if !error.isEmpty {
                Text(error).foregroundColor(Color(hex:0xFFC4C4)).font(.system(size:12))
                    .fixedSize(horizontal:false,vertical:true)
            } else {
                Text("保存时不联网").font(.system(size:12)).foregroundColor(muted)
            }
            Spacer(minLength:0)
            Button("取消") { NSApp.terminate(nil) }.buttonStyle(.plain).keyboardShortcut(.cancelAction)
            Button(action:save) {
                Text(keep ? "保存设置" : "保存并授权")
                    .font(.system(size:14,weight:.semibold)).foregroundColor(ready ? Color(hex:0x0A203E) : Color.white)
                    .frame(width:124,height:41)
                    .background(LinearGradient(colors:ready ? [Color(hex:0xD6F5FF),Color(hex:0xA0BEFF)] : [Color(hex:0x3F587E),Color(hex:0x364C75)],
                                               startPoint:.topLeading,endPoint:.bottomTrailing),
                                in:RoundedRectangle(cornerRadius:12))
            }.buttonStyle(.plain).disabled(!ready)
        }
    }
    var form: some View {
        VStack(alignment:.leading,spacing:13) {
            Text("连接设置").font(.system(size:23,weight:.semibold))
            modelSection
            keySection
            scopeSection
            Rectangle().fill(line).frame(height:1)
            permission
            actions
        }.fixedSize(horizontal:false,vertical:true)
    }
    var success: some View {
        VStack(spacing:18) {
            Image(systemName:"checkmark.circle").font(.system(size:48)).foregroundColor(ice)
            Text("设置已保存").font(.system(size:24,weight:.semibold))
            Text(model+"  ·  "+(names[effort] ?? effort)).foregroundColor(ice)
            Text("回到对话，告诉助手要处理哪项任务。\n保存本身不会发起请求。")
                .multilineTextAlignment(.center).lineSpacing(4).foregroundColor(muted)
            Button("完成") { NSApp.terminate(nil) }.controlSize(.large).keyboardShortcut(.defaultAction)
        }.frame(maxWidth:.infinity,minHeight:440)
    }
    var body: some View {
        HStack(alignment:.bottom,spacing:0) {
            VStack(alignment:.leading,spacing:11) {
                HStack(spacing:8) {
                    Image(systemName:"moon.stars.fill").font(.system(size:16))
                    Text("api.openai.com").font(.system(size:13,weight:.medium)).tracking(0.5)
                }.foregroundColor(ice)
                Text("codexAPIConn").font(.system(size:30,weight:.bold)).lineLimit(1).minimumScaleFactor(0.85)
                Text("Codex 负责集成和验证\n个人 API 分担重复工作").lineSpacing(5).font(.system(size:15)).foregroundColor(muted)
            }.padding(.leading,34).padding(.bottom,45).frame(width:304,alignment:.leading)
            Group {
                if done { success } else { form }
            }.padding(26).frame(width:494)
             .background(RoundedRectangle(cornerRadius:25).fill(LinearGradient(
                colors:[Color(hex:0x617DB4).opacity(0.36),Color(hex:0x203761).opacity(0.46),
                        Color(hex:0x12234A).opacity(0.65),Color(hex:0x5478C7).opacity(0.34)],
                startPoint:.topLeading,endPoint:.bottomTrailing)))
             .background(RoundedRectangle(cornerRadius:25).fill(.ultraThinMaterial).opacity(solid ? 1 : 0.24))
             .background(RoundedRectangle(cornerRadius:25).fill(Color(hex:0x0E1935).opacity(solid ? 1 : 0.61)))
             .overlay(RoundedRectangle(cornerRadius:25).stroke(LinearGradient(colors:[.white.opacity(0.50),.white.opacity(0.09),ice.opacity(0.29)],startPoint:.topLeading,endPoint:.bottomTrailing)))
             .shadow(color:.black.opacity(0.2),radius:16,y:10)
             .padding(.top,10).padding(.bottom,34).padding(.trailing,22)
        }.foregroundColor(.white).font(.system(size:14))
         .background(MoonLake()).preferredColorScheme(.dark)
         .environment(\.locale,Locale(identifier:"zh_Hans"))
    }
}

// Only the launcher owns the private socket. Neither stdout nor process arguments carry credentials.
func receive(_ channel: FileHandle) -> Data? {
    var data = Data()
    while data.count < 131072 {
        let part = channel.availableData
        if part.isEmpty { return nil }
        data.append(part)
        if data.last == 10 { return data }
    }
    return nil
}
let args = CommandLine.arguments
let preview = args.count == 3 && args[1] == "--preview"
var channel: FileHandle?
let initial: Setup
if preview {
    initial = Setup(model:"gpt-6.3-astra", known:["gpt-6.3-astra":["low","medium","high","xhigh","max"]],
                    saved:["gpt-6.3-astra":"high"],hasKey:false,active:false,filesOnly:false,auto:false)
} else {
    guard args.count == 2, let fd = Int32(args[1]), fd > 2 else { exit(2) }
    let link = FileHandle(fileDescriptor:fd,closeOnDealloc:true)
    guard let data = receive(link), let config = try? JSONDecoder().decode(Setup.self,from:data) else { exit(3) }
    initial = config
    channel = link
}
let app = NSApplication.shared
app.appearance = NSAppearance(named:.darkAqua)
app.setActivationPolicy(preview ? .accessory : .regular)
let content = SetupView(initial) { choice in
    guard let link = channel, var data = try? JSONEncoder().encode(choice) else { return "无法保存，请重新打开。" }
    data.append(10)
    link.write(data)
    guard let result = receive(link), let text = String(data:result,encoding:.utf8) else { return "连接已关闭，请重新打开。" }
    return text.trimmingCharacters(in:.newlines)
}
let host = NSHostingView(rootView:content)
let bounds = host.fittingSize
let window = NSWindow(contentRect:NSRect(origin:.zero,size:bounds),
                      styleMask:[.titled,.closable,.fullSizeContentView],backing:.buffered,defer:false)
window.title = "codexAPIConn · 连接设置"
window.isReleasedWhenClosed = false
window.titleVisibility = .hidden
window.titlebarAppearsTransparent = true
window.isMovableByWindowBackground = true
window.contentView = host
host.frame = NSRect(origin:.zero,size:bounds)
window.center()
if preview {
    // Render a built-in fictitious first-run state, never the user's screen or credentials.
    host.layoutSubtreeIfNeeded()
    guard let rep = host.bitmapImageRepForCachingDisplay(in:host.bounds) else { exit(3) }
    host.cacheDisplay(in:host.bounds,to:rep)
    guard let image = rep.representation(using:.png,properties:[:]) else { exit(3) }
    try image.write(to:URL(fileURLWithPath:args[2]))
    exit(0)
}
final class Delegate:NSObject,NSWindowDelegate {
    func windowWillClose(_ notification:Notification) { NSApp.terminate(nil) }
}
let menu = NSMenu()
let appMenu = NSMenu()
appMenu.addItem(withTitle:"退出连接设置",action:#selector(NSApplication.terminate(_:)),keyEquivalent:"q")
let appItem = NSMenuItem()
appItem.submenu = appMenu
menu.addItem(appItem)
let edit = NSMenu(title:"编辑")
for (title,action,key) in [("剪切","cut:","x"),("复制","copy:","c"),("粘贴","paste:","v"),("全选","selectAll:","a")] {
    edit.addItem(withTitle:title,action:Selector(action),keyEquivalent:key)
}
let item = NSMenuItem()
item.submenu = edit
menu.addItem(item)
app.mainMenu = menu
let delegate = Delegate()
window.delegate = delegate
window.makeKeyAndOrderFront(nil)
app.activate(ignoringOtherApps:true)
channel?.write(Data("ready\n".utf8))
app.run()
