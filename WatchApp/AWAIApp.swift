import SwiftUI
import WatchKit
import Foundation

@main
struct AWAIApp: App {
    @Environment(\.scenePhase) private var phase
    var body: some Scene {
        WindowGroup {
            NavigationStack {
                List {
                    Section {
                        #if AWAI_ENGINE
                        NavigationLink { ChatView() } label: { Label("离线问答", systemImage:"bubble.left.and.bubble.right.fill") }
                        #endif
                        NavigationLink { StudyTools() } label: { Label("学科工具", systemImage:"function") }
                        NavigationLink { TransferView() } label: { Label("导入资源", systemImage:"arrow.down.circle.fill") }
                        NavigationLink { ProbeView() } label: { Label("真机测试", systemImage:"waveform.path.ecg") }
                    } header: {
                        Text(Bundle.main.object(forInfoDictionaryKey:"AWAIProbeATS") as? Bool == true ? "局域网测试 B" : "本机离线")
                    }
                }
                .tint(.mint)
                .navigationTitle("AWAI")
            }
            .onAppear {
                WKInterfaceDevice.current().isBatteryMonitoringEnabled = true
                Lab.openKnowledge()
                WatchTransfer.shared.start()
                WatchTransfer.shared.setActive(phase == .active)
                ProbeLog.shared.write(item:"P5",status:"event",details:["launch":true])
            }
            .onChange(of:phase) { _, new in
                WatchTransfer.shared.setActive(new == .active)
                ProbeLog.shared.write(item:"P5",status:"event",details:["phase":String(describing:new)])
            }
        }
        .backgroundTask(.urlSession(WatchTransfer.sessionID)) {
            await WatchTransfer.shared.handleBackgroundURLSession()
        }
        .backgroundTask(.watchConnectivity) {
            await WatchTransfer.shared.handleBackgroundConnectivity()
        }
    }
}

enum Lab {
    static func openKnowledge() {
        let custom = URL.applicationSupportDirectory.appendingPathComponent("Resources/awai.sqlite")
        let bundled = Bundle.main.url(forResource:"awai",withExtension:"sqlite")
        for url in [Optional(custom),bundled].compactMap({$0}) where FileManager.default.fileExists(atPath:url.path) {
            let meta = decode(awai_open_knowledge(url.path))
            if meta["ok"] as? Bool == true {
                ProbeLog.shared.write(item:"P4",status:"event",details:meta)
                break
            }
        }
    }
    static var now: Double { ProcessInfo.processInfo.systemUptime }
    static let minRAM: UInt64 = 64*1024*1024

    static func stats(_ s: AWAIStats = awai_probe_stats()) -> [String:Any] {
        func counter(_ n: Int64) -> Any { if n < 0 { return NSNull() }; return n }
        return ["available":s.available, "footprint":s.footprint,
                "pageins":counter(s.pageins), "majflt":counter(s.major),
                "statuses":[s.footprint_status,s.events_status,s.usage_status],
                "thermal":ProcessInfo.processInfo.thermalState.rawValue,
                "uptime":now]
    }

    static func feature(_ name: String, expected: Int) -> [String:Any] {
        var value: UInt64 = 0, size = 0, err: Int32 = 0
        let status = awai_read_feature(name,&value,&size,&err)
        var result: [String:Any] = ["code":status,"size":size,"errno":err,"value":"unknown"]
        if status == 0 && size == expected { result["value"] = value }
        return result
    }

    static func system() -> [String:Any] {
        let device = WKInterfaceDevice.current()
        var size = 0
        var machine = "unknown"
        if sysctlbyname("hw.machine",nil,&size,nil,0) == 0, size > 0, size < 1024 {
            var bytes = [CChar](repeating:0,count:size)
            if sysctlbyname("hw.machine",&bytes,&size,nil,0) == 0 { machine = String(cString:bytes) }
        }
        var result: [String:Any] = ["device":machine,"watchOS":device.systemVersion,
            "battery":device.batteryLevel,"memory":feature("hw.memsize",expected:8),"stats":stats(),
            "bundle":Bundle.main.bundleIdentifier ?? "unknown"]
        for name in ["FEAT_DotProd","FEAT_I8MM","FEAT_FP16","FEAT_BF16"] {
            result[name] = feature("hw.optional.arm."+name,expected:4)
        }
        return result
    }

    static func memory() throws -> [String:Any] {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at:url) }
        guard awai_probe_stats().available > minRAM + 4*1024*1024 else { throw TransferIssue("可用内存不足") }
        let allocated = awai_memory_test(minRAM)
        let handle = try TransferSpec.createFile(url)
        do {
            let chunk = Data(repeating:0x51, count:250_000)
            for _ in 0..<200 { try handle.write(contentsOf:chunk) }
            try handle.synchronize()
            try handle.close()
        } catch { try? handle.close(); throw error }
        var samples = [AWAIStats](repeating:AWAIStats(),count:4)
        var time = [Double](repeating:0,count:2)
        var sum = [UInt64](repeating:0,count:2)
        let rc = awai_touch_pass(url.path,&samples,&time,&sum)
        guard rc == 0 && sum[0] == sum[1] && sum[0] > 0 else { throw TransferIssue("映射读取失败 (\(rc))") }
        return ["allocated":allocated,"size":50_000_000,"seconds":time,
                "sums":sum,"samples":samples.map { stats($0) }]
    }

    static func decode(_ result: UnsafeMutablePointer<CChar>?) -> [String:Any] {
        guard let raw = result else { return [:] }
        defer { awai_free(raw) }
        let data = Data(String(cString:raw).utf8)
        return (try? JSONSerialization.jsonObject(with:data) as? [String:Any]) ?? [:]
    }
}

struct ProbeView: View {
    @Environment(\.scenePhase) private var phase
    @State private var info = "请选择测试"
    @State private var busy = false
    @State private var run = ProbeLog.shared.runID
    @State private var sending = false
    @State private var confirmation = false
    @State private var load: Task<Void,Never>?
    @State private var loadingItem = ""
    @AppStorage("AWAIResumeItem") private var saved = ""
    @AppStorage("AWAIResumeTime") private var savedSeconds = 0.0
    private let log = ProbeLog.shared

    var body: some View {
        List {
            Section {
                Text(info).font(.footnote).foregroundStyle(.mint)
                Text("批次 " + String(run.prefix(8))).font(.caption2)
                if !saved.isEmpty {
                    Button("继续 \(saved)") { startLoad(saved, resume:true) }.disabled(busy)
                }
                if !loadingItem.isEmpty { Button("暂停") { load?.cancel() } }
            }
            Section("本机") {
                Button("P1  设备与内存") {
                    simple("P1") { Lab.system() }
                }
                Button("P2  安装记录") {
                    simple("P2") {
                        let b = Bundle.main
                        return ["bundle":b.bundleIdentifier ?? "unknown",
                                "companion":b.object(forInfoDictionaryKey:"WKCompanionAppBundleIdentifier") ?? "unknown",
                                "variant":b.object(forInfoDictionaryKey:"AWAIVariant") ?? "unknown",
                                "ATS":b.object(forInfoDictionaryKey:"AWAIProbeATS") ?? false,
                                "sdk":b.object(forInfoDictionaryKey:"DTSDKName") ?? "unknown",
                                "minOS":b.object(forInfoDictionaryKey:"MinimumOSVersion") ?? "unknown"]
                    }
                }
                Button("P3  文件映射") { memory() }
                Button("P4  中文检索") {
                    simple("P4") {
                        let result = Lab.decode(awai_probe_sqlite())
                        guard result["ok"] as? Bool == true else { throw TransferIssue("FTS5 校验失败") }
                        return result
                    }
                }
                Button("P5  落腕恢复") { startLoad("P5") }.disabled(!saved.isEmpty)
                NavigationLink("P6 / P7  传输") { TransferView() }
                NavigationLink("P8  续签台账") { SigningView() }
                NavigationLink("P9  离线输入") { InputLab() }
                Button("P10  持续计算") { startLoad("P10") }.disabled(!saved.isEmpty)
            }.disabled(busy)
            Section("数据") {
                Button("封存并传到手机") { send() }.disabled(busy || sending)
                Button("新建批次") { confirmation=true }.disabled(busy || !saved.isEmpty)
                    .confirmationDialog("保留旧文件并开始新批次？",isPresented:$confirmation) {
                        Button("新建") { log.newRun(); run=log.runID; info="已创建" }
                    }
            }
        }.navigationTitle("真机测试")
         .onChange(of:phase) { _, p in if p != .active { load?.cancel() } }
         .onDisappear { load?.cancel() }
    }
    private func simple(_ item: String, _ operation: () throws -> [String:Any]) {
        log.write(item:item,status:"started")
        do {
            let details = try operation()
            log.write(item:item,status:"completed",details:details)
            info = item + " 完成 · 可用 \(awai_probe_stats().available / 1048576) MiB"
        } catch { fail(item,error) }
    }

    private func fail(_ item: String, _ error: Error) {
        info = error.localizedDescription
        log.write(item:item,status:"failed",details:["message":info])
    }
    private func memory() {
        busy=true
        info="正在复读 50 MB"
        log.write(item:"P3",status:"started",details:Lab.stats())
        Task {
            defer { busy=false }
            do {
                let result = try await Task.detached(priority:.utility) { try Lab.memory() }.value
                log.write(item:"P3",status:"completed",details:result)
                info="P3 完成"
            } catch { fail("P3",error) }
        }
    }
    private func startLoad(_ item:String, resume:Bool=false) {
        let budget = item == "P5" ? 20.0 : 60.0
        if !resume {
            savedSeconds=0
            saved=item
            log.write(item:item,status:"started",details:["budget":budget])
        }
        loadingItem=item
        busy=true
        load=Task { @MainActor in
            var last = savedSeconds
            var count: UInt64 = 0
            let initial = savedSeconds
            let initialBattery = WKInterfaceDevice.current().batteryLevel
            var elapsed = initial
            while elapsed < budget && !Task.isCancelled {
                let state = ProcessInfo.processInfo.thermalState
                guard state != .critical, awai_probe_stats().available >= Lab.minRAM else { break }
                let before = Lab.now
                let iterations = await Task.detached(priority:.utility) {
                    let t=Lab.now
                    var n: UInt64=0, seed: UInt64=7
                    repeat { seed=awai_load_chunk(seed); n += 1 } while Lab.now-t < 0.08
                    return seed == 0 ? 0 : n
                }.value
                count += iterations
                elapsed += min(Lab.now-before,0.15)
                if elapsed-last >= 1 {
                    last=elapsed
                    savedSeconds=elapsed
                    info="\(item) · \(Int(elapsed)) / \(Int(budget)) 秒"
                    var sample=Lab.stats()
                    sample["battery"]=WKInterfaceDevice.current().batteryLevel
                    sample["chunks"]=count
                    sample["seconds"]=elapsed
                    log.write(item:item,status:"sample",details:sample)
                }
                if state == .serious { try? await Task.sleep(nanoseconds:100_000_000) }
            }
            let done = elapsed >= budget
            savedSeconds=elapsed
            if done { saved="" }
            log.write(item:item,status:done ? "completed":"paused",details:[
                "elapsed":elapsed, "segment":elapsed-initial, "chunks":count,
                "battery_start":initialBattery,"battery_end":WKInterfaceDevice.current().batteryLevel])
            info=done ? "\(item) 已完成" : "\(item) 已暂停"
            loadingItem=""
            busy=false
        }
    }
    private func send() {
        sending=true
        defer { sending=false }
        do {
            for file in try log.export() { try WatchTransfer.shared.sendExport(file) }
            info="已排队，请在手机核对两个文件"
        } catch { info=error.localizedDescription }
    }
}

struct SigningView: View {
    @State private var note=""
    @State private var event="首次安装"
    @State private var message=""
    var body: some View {
        Form {
            Picker("节点",selection:$event) {
                ForEach(["首次安装","覆盖续签","自然到期","恢复启动"],id:\.self) { Text($0) }
            }
            Text("填写手机版本、Team ID、证书序列号、到期时间及数据是否保留。").font(.caption2)
            TextField("实测记录",text:$note)
            Button("记录") {
                ProbeLog.shared.write(item:"P8",status:"observing",
                    details:["event":event,"note":note,"device":Lab.system()])
                message="已记录"
            }.disabled(note.isEmpty)
            Text(message)
        }.navigationTitle("续签台账")
    }
}

struct InputLab: View {
    @State private var method="键盘"
    @State private var entered=""
    @State private var active=false
    @State private var start=0.0
    @State private var message=""
    let goal="已知函数的图像经过原点"
    var body: some View {
        Form {
            Picker("输入方式",selection:$method) {
                ForEach(["键盘","手写","听写"],id:\.self) { Text($0) }
            }.disabled(active)
            Text("断开手机和网络，输入「\(goal)」。")
            if active {
                TextField("输入示例",text:$entered)
                Button("结束并核对") {
                    let match = entered == goal
                    ProbeLog.shared.write(item:"P9",status:match ? "completed":"failed",
                       details:["method":method,"duration":Lab.now-start,
                                "characters":entered.count,"match":match])
                    active=false
                    message=match ? "内容一致" : "未完成或不一致"
                }
            } else {
                Button("开始计时") {
                    entered=""
                    start=Lab.now
                    active=true
                    ProbeLog.shared.write(item:"P9",status:"started",details:["method":method])
                }
                Text(message)
            }
        }.navigationTitle("离线输入")
    }
}
