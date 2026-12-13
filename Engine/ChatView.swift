#if AWAI_ENGINE
import SwiftUI
import Foundation
import CryptoKit
import WatchKit

private enum Subject: String, CaseIterable, Codable {
    case math, physics, chemistry, biology, general
    var label: String {
        switch self {
        case .math: return "数学"
        case .physics: return "物理"
        case .chemistry: return "化学"
        case .biology: return "生物"
        case .general: return "通用"
        }
    }
    var prompt: String {
        switch self {
        case .math: return "高考数学。检查定义域与解，列关键算式。"
        case .physics: return "高考物理。说明适用条件、方向与单位。"
        case .chemistry: return "高考化学。核对元素、电荷守恒与反应条件。"
        case .biology: return "高考生物。用教材术语，区分结论与依据。"
        case .general: return "日常对话与通用问答。无法离线核实的信息要说明。"
        }
    }
    func toolPrompt(_ text: String) -> String {
        let schema: String
        switch self {
        case .math:
            schema = #"{"tool":"calc","input":"x^2-5x+6=0"}、{"tool":"deriv","input":"2x^3-3x"}、{"tool":"sys","input":"2x+y=7;x-y=2"}、{"tool":"seq","kind":"ap","a1":2,"step":3,"n":5}、{"tool":"prob","op":"C","n":6,"k":3}、{"tool":"ellipse","a":5,"b":3}"#
        case .physics:
            schema = #"{"tool":"force","m":2,"a":3}、{"tool":"ohm","U":12,"R":3}、{"tool":"energy","m":2,"v":3}、{"tool":"circuit","mode":"parallel","R1":3,"R2":6,"U":12}、{"tool":"horizontal","v0":3,"h":20,"g":10}、{"tool":"incline","theta":30,"mu":0,"g":10}、{"tool":"closed","E":12,"r":1,"R":5}、{"tool":"lorentz","m":1,"v":4,"q":2,"B":1}"#
        case .chemistry:
            schema = #"{"tool":"balance","eq":"Fe+O2=Fe2O3"}、{"tool":"mass","formula":"CaCO3"}、{"tool":"moles","m":9,"M":18}、{"tool":"dilute","c1":0.4,"V1":25,"V2":100}、{"tool":"stp","n":0.5}"#
        case .biology:
            schema = #"{"tool":"cross","p1":"Aa","p2":"Aa"}、{"tool":"dihybrid","p1":"AaBb","p2":"AaBb"}、{"tool":"capture","M":50,"n":40,"m":10}、{"tool":"transfer","prev":1000,"next":150}"#
        case .general:
            schema = #"{"tool":"none"}"#
        }
        return #"仅输出一行 JSON 工具调用，不要附加文字。示例："# + schema + #"。物理使用国际单位。不能确定请输出 {"tool":"none"}。题目"# + "\n\(text)"
    }

    func evaluate(_ call: String) throws -> (input: String, answer: String, jsonValid: Bool) {
        guard let data = call.data(using: .utf8),
              let raw = try? JSONSerialization.jsonObject(with: data),
              let obj = raw as? [String: Any],
              let tool = obj["tool"] as? String else {
            throw TransferIssue("模型输出不是有效 JSON，请改用学科工具手动输入。")
        }
        func num(_ key: String) throws -> String {
            guard let n = obj[key] as? NSNumber, !(obj[key] is Bool), n.doubleValue.isFinite else {
                throw TransferIssue("参数 \(key) 无效，请核对。")
            }
            return String(format: "%.12g", n.doubleValue)
        }
        func str(_ key: String) throws -> String {
            guard let s = obj[key] as? String, !s.isEmpty, s.utf8.count <= 256 else {
                throw TransferIssue("参数 \(key) 缺失或过长。")
            }
            return s
        }
        if tool == "none" {
            throw TransferIssue("模型未识别出可确定求解的公式，请改用自由问答或学科工具。")
        }
        let input: String
        switch (self, tool) {
        case (.math, "calc"): input = try str("input")
        case (.math, "deriv"): input = "求导:" + (try str("input"))
        case (.math, "sys"): input = "方程组:" + (try str("input"))
        case (.math, "seq"):
            let kind = try str("kind")
            let tag = kind == "ap" ? "等差" : "等比"
            let stepKey = kind == "ap" ? "d" : "q"
            input = "\(tag):a1=\(try num("a1")),\(stepKey)=\(try num("step")),n=\(try num("n"))"
        case (.math, "prob"):
            let op = try str("op")
            input = "\(op)(\(try num("n")),\(try num("k")))"
        case (.math, "ellipse"):
            input = "椭圆:a=\(try num("a")),b=\(try num("b"))"
        case (.physics, "force"): input = "m=\(try num("m")),a=\(try num("a")),F=?"
        case (.physics, "ohm"): input = "U=\(try num("U")),R=\(try num("R")),I=?"
        case (.physics, "energy"): input = "m=\(try num("m")),v=\(try num("v")),Ek=?"
        case (.physics, "circuit"):
            let m = try str("mode") == "parallel" ? "并联" : "串联"
            input = "\(m):R1=\(try num("R1")),R2=\(try num("R2")),U=\(try num("U"))"
        case (.physics, "horizontal"):
            input = "平抛:v0=\(try num("v0")),h=\(try num("h")),g=\(try num("g"))"
        case (.physics, "incline"):
            input = "斜面:theta=\(try num("theta")),mu=\(try num("mu")),g=\(try num("g"))"
        case (.physics, "closed"):
            input = "闭合电路:E=\(try num("E")),r=\(try num("r")),R=\(try num("R"))"
        case (.physics, "lorentz"):
            input = "洛伦兹:m=\(try num("m")),v=\(try num("v")),q=\(try num("q")),B=\(try num("B"))"
        case (.chemistry, "balance"): input = "配平:" + (try str("eq"))
        case (.chemistry, "mass"): input = "摩尔质量:" + (try str("formula"))
        case (.chemistry, "moles"): input = "物质的量:m=\(try num("m")),M=\(try num("M"))"
        case (.chemistry, "dilute"): input = "稀释:c1=\(try num("c1")),V1=\(try num("V1")),V2=\(try num("V2"))"
        case (.chemistry, "stp"): input = "标况:n=\(try num("n"))"
        case (.biology, "cross"): input = "\(try str("p1"))*\(try str("p2"))"
        case (.biology, "dihybrid"): input = "\(try str("p1"))*\(try str("p2"))"
        case (.biology, "capture"): input = "标记重捕:M=\(try num("M")),n=\(try num("n")),m=\(try num("m"))"
        case (.biology, "transfer"): input = "能量传递:前=\(try num("prev")),后=\(try num("next"))"
        default:
            throw TransferIssue("未知工具 \(tool)，请改用学科工具手动输入。")
        }
        let json = Lab.decode(awai_solve(rawValue, input))
        guard json["ok"] as? Bool == true, let result = json["answer"] as? String,
              !result.isEmpty else { throw TransferIssue("请检查模型提取的参数（\(input)），或在学科工具中手动输入。") }
        return (input, "提取式 \(input)\n\(result)", true)
    }
}

private func resource<T: Decodable>(_ name: String) throws -> T {
    guard let url = Bundle.main.url(forResource: name, withExtension: "json") else {
        throw TransferIssue("安装包缺少 \(name).json")
    }
    return try JSONDecoder().decode(T.self, from: Data(contentsOf: url))
}

private struct Turn {
    let question, answer: String
    let modelSHA: String
    let adapter: AdapterSpec?
}

private struct AdapterSpec: Codable, Equatable {
    let base_sha256, filename, sha256: String
    let subject: Subject
    let scale: Float
    var url: URL { URL.applicationSupportDirectory.appendingPathComponent("Models").appendingPathComponent(filename) }

    static func match(_ model:LocalModel, _ subject:Subject) throws -> Self {
        let path = URL.applicationSupportDirectory.appendingPathComponent("Resources/adapters.json")
        guard subject != .general, let size = try? TransferSpec.byteCount(path), size <= 65536,
              let data = try? Data(contentsOf:path),
              let catalog = try? JSONDecoder().decode([Self].self, from:data) else {
            throw TransferIssue("未导入有效的 adapters.json")
        }
        let matches = catalog.filter { $0.subject == subject && $0.base_sha256 == model.sha256 }
        guard matches.count == 1, let entry = matches.first,
              TransferSpec.safeName(entry.filename), entry.filename.lowercased().hasSuffix(".gguf"),
              entry.filename.lowercased() != model.filename.lowercased(),
              TransferSpec.validDigest(entry.sha256), entry.sha256 != entry.base_sha256,
              entry.scale.isFinite, entry.scale != 0 else {
            throw TransferIssue("当前模型与科目没有唯一匹配的 LoRA")
        }
        return entry
    }
}

private struct LocalModel: Decodable, Identifiable {
    let id, name, family, filename, sha256: String
    let size: Int
    var url: URL {
        URL.applicationSupportDirectory.appendingPathComponent("Models").appendingPathComponent(filename)
    }
    var installed: Bool { (try? TransferSpec.byteCount(url)) == size }
    var sampling: Int32 { family == "qwen35" ? 2 : (family == "qwen3" ? 1 : 0) }

    func format(_ input: String, subject: Subject, deep: Bool, history: [Turn] = [],
                knowledge: Bool = false, benchmark: Bool = false) -> String {
        func plain(_ s: String) -> String {
            s.replacingOccurrences(of: "<|", with: "＜|")
                .replacingOccurrences(of: "<think>", with: "＜think＞")
                .replacingOccurrences(of: "</think>", with: "＜/think＞")
        }
        var instruction = "请用中文简答，先给结论。条件不足请说明。"
        if !benchmark { instruction += subject.prompt }
        var prompt = "<|im_start|>system\n\(instruction)<|im_end|>\n"
        for turn in history {
            prompt += "<|im_start|>user\n\(plain(turn.question))<|im_end|>\n"
            prompt += "<|im_start|>assistant\n\(plain(turn.answer))<|im_end|>\n"
        }
        var userTurn = plain(input)
        if knowledge && subject != .general {
            let deterministic = Lab.decode(awai_solve(subject.rawValue, input))["ok"] as? Bool == true
            if !deterministic {
                let json = Lab.decode(awai_search(subject.rawValue, input))
                let topScore = ((json["hits"] as? [[String: Any]])?.first?["bm25"] as? Double) ?? 0
                if json["ok"] as? Bool == true, topScore <= -4.5, let card = json["answer"] as? String {
                    userTurn = "题目：\(userTurn)\n参考知识（仅作提示，无关请忽略，只解原题）：\(plain(String(card.prefix(120))))"
                }
            }
        }
        prompt += "<|im_start|>user\n\(userTurn)<|im_end|>\n<|im_start|>assistant\n"
        if sampling != 0 {
            if !deep { prompt += "<think>\n\n</think>\n\n" }
            else if family == "qwen35" { prompt += "<think>\n" }
        }
        return prompt
    }
}

private struct BenchQuestion: Decodable {
    let id, text, reference: String
    let short: Bool
    let subject: Subject
}

private struct Request: Codable {
    let subject: Subject
    let question, sha: String
    var prompt: String
    let context, sampling, kv, threads, limit: Int32
    var adapter: AdapterSpec?
    var tokens: [Int32] = []
    var answer = ""
    var binaryDigest: String?
    var build = (Bundle.main.object(forInfoDictionaryKey:"AWAIRevision") as? String ?? "local")
    var snapshotThreads: Int32?
    var snapshotVersion: String?
    static let snapshotABI = "bbad387c-aw2"
    private static func journal(_ subject: Subject) -> URL {
        URL.applicationSupportDirectory.appendingPathComponent("chat-\(subject.rawValue).json")
    }
    var binary: URL {
        URL.applicationSupportDirectory.appendingPathComponent("chat-\(subject.rawValue).kv")
    }
    static func readAll() -> [Subject:Self] {
        var progress = [Subject:Self]()
        for s in Subject.allCases {
            let url = journal(s)
            guard let count = try? TransferSpec.byteCount(url), count < 512_000,
                  let data = try? Data(contentsOf:url),
                  let r = try? JSONDecoder().decode(Self.self, from:data),
                  r.subject == s else { continue }
            progress[s] = r
        }
        return progress
    }
    func persist() throws {
        try JSONEncoder().encode(self).write(to: Self.journal(subject), options: .atomic)
    }
    func clear() {
        try? FileManager.default.removeItem(at: Self.journal(subject))
        try? FileManager.default.removeItem(at: binary)
    }
}

// The only decoder queue owns all calls across the C interface, including unloads.
private final class ChatRunner: ObservableObject, @unchecked Sendable {
    static let shared = ChatRunner()
    @Published private(set) var busy = false
    @Published private(set) var output = ""
    @Published private(set) var status = ""
    @Published private(set) var saved = Request.readAll()
    @Published private(set) var thinking = false
    @Published private(set) var testing = false
    @Published private(set) var lastToolSummary = ""
    private let worker = DispatchQueue(label: "AWAI.decode", qos: .userInitiated)
    private let lock = NSLock()
    private var pause = false, finish = false
    private var engine: OpaquePointer?
    private var loaded = ""
    private var previous: [Subject:[Turn]] = [:]
    private let log = ProbeLog.shared
    private var thermal: ProcessInfo.ThermalState { ProcessInfo.processInfo.thermalState }
    private var shouldPause: Bool { lock.withLock { pause } }
    private var shouldFinish: Bool { lock.withLock { finish } }
    private var error: TransferIssue { TransferIssue(String(cString: awai_error())) }
    private var now: Double { ProcessInfo.processInfo.systemUptime }

    func stop() { lock.withLock { pause = true } }
    func conclude() { lock.withLock { finish = true } }
    func forget(_ subject:Subject) {
        guard !busy else { return }
        saved.removeValue(forKey:subject)?.clear()
        output = ""
        status = ""
        lastToolSummary = ""
        worker.async { self.previous[subject] = nil }
    }
    func clearDisplay() {
        guard !busy else { return }
        output = ""
        status = ""
        lastToolSummary = ""
        worker.async {
            if let ptr = self.engine, !awai_set_lora(ptr,-1,0) { self.release() }
        }
    }
    func unload() {
        stop()
        worker.async { self.release() }
    }
    private func release() {
        if let engine { awai_close(engine) }
        engine = nil
        loaded = ""
    }
    private func publish(_ text: String, answer: String? = nil, thinking: Bool = false) {
        DispatchQueue.main.sync {
            self.status = text
            if let answer { self.output = answer }
            self.thinking = thinking
        }
    }
    private func hash(_ path: URL) throws -> String {
        let f = try FileHandle(forReadingFrom: path)
        defer { try? f.close() }
        var h = SHA256()
        try TransferSpec.stream(f, bytes: TransferSpec.byteCount(path)) { data in
            guard !self.shouldPause && self.thermal != .critical else { throw TransferIssue("校验已暂停") }
            h.update(data: data)
        }
        return TransferSpec.hex(h.finalize())
    }
    private func load(_ model: LocalModel, _ r: Request) throws -> OpaquePointer {
        guard r.sha == model.sha256, model.installed else { throw TransferIssue("请先导入匹配的 GGUF 文件") }
        let attr = try FileManager.default.attributesOfItem(atPath: model.url.path)
        let inode = (attr[.systemFileNumber] as? NSNumber)?.uint64Value ?? 0
        let key = "\(r.sha)/\(r.context)/\(r.kv)/\(r.threads)/\(inode)"
        if let engine, loaded == key { return engine }
        release()
        publish("校验 \(model.name)")
        guard try hash(model.url) == model.sha256 else { throw TransferIssue("模型 SHA-256 不匹配") }
        guard !shouldPause, thermal != .critical else { throw TransferIssue("加载已暂停") }
        publish("加载本地模型…")
        let start = now
        let ptr = awai_open(model.url.path, r.context, r.kv, thermal == .serious ? 1 : r.threads)
        log.write(item:"engine", status:"event", details:[
            "sha256":model.sha256, "context":r.context, "kv":r.kv, "threads":r.threads,
            "load_seconds":now - start, "log":String(cString:awai_load_log()), "stats":Lab.stats()
        ])
        guard let ptr else { throw error }
        loaded = key
        engine = ptr
        return ptr
    }

    private func bind(_ entry: AdapterSpec, on ptr: OpaquePointer) throws {
        let f = try FileHandle(forReadingFrom:entry.url)
        defer { try? f.close() }
        let bytes = try f.seekToEnd()
        guard bytes >= 24 && bytes <= 128 * 1024 * 1024 else { throw TransferIssue("LoRA 文件大小无效") }
        try f.seek(toOffset:0)
        var h = SHA256()
        try TransferSpec.stream(f, bytes:Int(bytes)) { data in
            guard !self.shouldPause && self.thermal != .critical else { throw TransferIssue("LoRA 载入已暂停") }
            h.update(data:data)
        }
        guard TransferSpec.hex(h.finalize()) == entry.sha256 else { throw TransferIssue("LoRA 校验失败") }
        guard awai_set_lora(ptr, f.fileDescriptor, entry.scale) else { throw error }
    }

    private func saveSnapshot(_ ptr: OpaquePointer, _ r: inout Request) throws {
        let temp = URL.applicationSupportDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: temp) }
        guard !shouldPause, thermal != .critical, awai_save(ptr, temp.path) else { return }
        let f = try FileHandle(forWritingTo:temp)
        try f.synchronize()
        try f.close()
        let digest = try hash(temp)
        try TransferSpec.publish(temp, as: r.binary)
        r.binaryDigest = digest
        r.snapshotThreads = awai_stats(ptr).threads
        r.snapshotVersion = Request.snapshotABI
        try r.persist()
    }

    private func run(_ model: LocalModel, _ request: Request, bench: BenchQuestion? = nil,
                     warm: Bool = false, start: Double, useLoRA:Bool = false, resuming:Bool = false,
                     knowledge:Bool = false) throws -> (result:String, details:[String:Any]) {
        var r = request
        var ptr = try load(model,r)
        let isTest = bench != nil
        var adapterStatus = ""
        if awai_has_lora(ptr) && !awai_set_lora(ptr,-1,0) { throw error }
        if !isTest && r.subject != .general && (resuming ? r.adapter != nil : useLoRA) {
            do {
                let entry = try AdapterSpec.match(model,r.subject)
                if resuming && entry != r.adapter { throw TransferIssue("LoRA 与上次记录不一致") }
                try bind(entry,on:ptr)
                r.adapter = entry
                adapterStatus = " · LoRA"
            } catch {
                if awai_has_lora(ptr) {
                    release()
                    ptr = try load(model,r)
                }
                log.write(item:"lora",status:"event",details:[
                    "subject":r.subject.rawValue, "error":error.localizedDescription, "resuming":resuming
                ])
                if resuming {
                    throw TransferIssue("原 LoRA 不可用。请重新导入，或改用基础模型重答。")
                }
                r.adapter = nil
                adapterStatus = " · LoRA 不可用，已用基础模型"
            }
        }
        guard !resuming || (r.adapter != nil) == awai_has_lora(ptr) else {
            throw TransferIssue("已暂停题目的适配器不匹配。")
        }
        if !isTest && !resuming {
            let maxTurns = (r.subject == .general && r.context >= 1024) ? 3 : 1
            let turns = (previous[r.subject] ?? []).filter { $0.modelSHA == r.sha && $0.adapter == r.adapter }
            r.prompt = model.format(r.question, subject:r.subject, deep:r.sampling != 0,
                                    history:Array(turns.suffix(maxTurns)), knowledge:knowledge)
        }
        guard !shouldPause && thermal != .critical else { throw TransferIssue("已暂停") }
        let result = r.tokens.withUnsafeBufferPointer { ids in
            awai_start(ptr, r.prompt, r.limit, r.sampling, warm, ids.baseAddress, Int32(ids.count))
        }
        guard result else { throw error }
        var stats = awai_stats(ptr)
        let lengthOK = bench.map { $0.short ? stats.input_count <= 128 :
            (129...320).contains(stats.input_count) } ?? true
        var restored = false
        if let digest = r.binaryDigest, r.snapshotThreads == stats.threads,
           r.build == (Bundle.main.object(forInfoDictionaryKey:"AWAIRevision") as? String ?? "local"),
           r.snapshotVersion == Request.snapshotABI, !shouldPause,
           (try? hash(r.binary)) == digest {
            restored = awai_restore(ptr, r.binary.path)
        }
        r.binaryDigest = nil
        if !isTest { try r.persist() }
        let segment = now
        var outcome = "paused"
        var code: Int32 = 0
        var shown = r.answer
        var reduced = false
        let budget = r.sampling != 0 || bench?.short == false ? 60.0 : 20.0
        while !shouldPause && thermal != .critical && now - segment < budget {
            let threads: Int32 = thermal == .serious ? 1 : r.threads
            if threads < r.threads { reduced = true }
            code = awai_step(ptr, threads, shouldFinish)
            guard code >= 0 else { throw error }
            stats = awai_stats(ptr)
            if let ids = awai_output(ptr), Int(stats.generated) > r.tokens.count {
                r.tokens = Array(UnsafeBufferPointer(start:ids, count:Int(stats.generated)))
                if let text = String(validatingUTF8: awai_answer(ptr)) { r.answer = text }
                if !isTest { try r.persist() }
            }
            let progress = stats.thinking ? "思考中" : "作答中"
            let label = bench.map { "\($0.id) / 40" } ?? progress
            if r.answer != shown || stats.generated % 4 == 0 {
                publish("\(label) · \(stats.generated)", answer:r.answer, thinking:stats.thinking)
                shown = r.answer
            }
            if code == 1 { outcome = "eog"; break }
            if code == 2 { outcome = "truncated"; break }
            if code == 3 { outcome = "loop_stopped"; break }
        }
        if code == 0 {
            if thermal == .critical { outcome = "critical" }
            else if shouldPause { outcome = "interrupted" }
            else { outcome = "timeout" }
        }
        let complete = code == 1 && !stats.thinking && !r.answer.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty
        let headline = complete ? "已完成" : (code == 0 ? "已暂停" : (code == 3 ? "检测到重复循环，已停止" : "未获得完整回答"))
        publish(headline + adapterStatus, answer:r.answer)
        let seconds = now - start
        var details: [String:Any] = [
            "seconds":seconds, "complete":complete, "outcome":outcome, "model_sha256":model.sha256,
            "input_tokens":stats.input_count, "generated":stats.generated,
            "cached":stats.cached, "expected_warm":warm, "restored":restored,
            "ctx":r.context, "threads":stats.threads, "reduced_threads":reduced,
            "kv":r.kv, "sampling":r.sampling, "forced_end":stats.forced_end,
            "loop_detected":stats.loop_detected,
            "available_min":stats.available_min, "stats":Lab.stats(),
            "prefill_ms":stats.prefill_ms, "eval_ms":stats.eval_ms
        ]
        if let adapter = r.adapter {
            details["lora_sha256"] = adapter.sha256
            details["lora_scale"] = adapter.scale
        }
        if let bench {
            details["short"] = bench.short
            details["length_ok"] = lengthOK
            details["answer"] = r.answer
            details["reference"] = bench.reference
            details["prompt_hash"] = TransferSpec.hex(SHA256.hash(data:Data(r.prompt.utf8)))
            details["battery"] = DispatchQueue.main.sync { WKInterfaceDevice.current().batteryLevel }
        } else if code == 0 {
            if !shouldPause && thermal != .critical { try? saveSnapshot(ptr, &r) }
        } else {
            r.clear()
            if complete {
                let entry = Turn(question:String(r.question.prefix(90)), answer:String(r.answer.prefix(90)),
                                 modelSHA:r.sha, adapter:r.adapter)
                var turns = (previous[r.subject] ?? []).filter { $0.modelSHA == r.sha && $0.adapter == r.adapter }
                turns.append(entry)
                let cap = r.subject == .general ? 3 : 1
                if turns.count > cap { turns = Array(turns.suffix(cap)) }
                previous[r.subject] = turns
            }
        }
        return (outcome, details)
    }

    private func launch(test:Bool = false, _ job:@escaping () throws -> Void) {
        guard !busy else { return }
        lock.withLock { pause = false; finish = false }
        busy = true
        testing = test
        status = "准备中…"
        output = ""
        lastToolSummary = ""
        worker.async {
            do {
                try job()
            } catch {
                self.release()
                self.publish(error.localizedDescription)
            }
            let checkpoint = Request.readAll()
            DispatchQueue.main.async {
                self.saved = checkpoint
                self.thinking = false
                self.busy = false
                self.testing = false
            }
        }
    }
    func ask(_ question:String, subject:Subject, model:LocalModel, deep:Bool, knowledge:Bool,
             context:Int32, kv:Int32, threads:Int32, resume:Request? = nil, end:Bool = false,
             useLoRA:Bool = false) {
        let start = now
        launch {
            self.lock.withLock { self.finish = end }
            let sampling = deep ? model.sampling : 0
            let r = resume ?? Request(subject:subject, question:question, sha:model.sha256,
                prompt:"", context:context, sampling:sampling, kv:kv, threads:threads,
                limit:sampling > 0 ? 0 : 96)
            let item = "chat-" + UUID().uuidString
            self.log.write(item:item,status:"started")
            do {
                let reply = try self.run(model,r,start:start,useLoRA:useLoRA,resuming:resume != nil,knowledge:knowledge)
                self.log.write(item:item, status:"completed", details:reply.details)
            } catch {
                self.log.write(item:item,status:"failed",details:["error":error.localizedDescription])
                throw error
            }
        }
    }

    func solve(_ question:String, subject:Subject, model:LocalModel, context:Int32, kv:Int32, threads:Int32) {
        guard subject != .general else { return }
        launch {
            let item = "tool-" + UUID().uuidString
            self.log.write(item:item,status:"started",details:["subject":subject.rawValue])
            do {
                let prompt = model.format(subject.toolPrompt(question),subject:subject,deep:false,benchmark:true)
                let r = Request(subject:subject,question:question,sha:model.sha256,prompt:prompt,
                                context:context,sampling:0,kv:kv,threads:threads,limit:96)
                let ptr = try self.load(model,r)
                if awai_has_lora(ptr) && !awai_set_lora(ptr,-1,0) { throw self.error }
                guard awai_start(ptr,prompt,96,0,false,nil,0),
                      awai_tool_grammar(ptr,subject.rawValue) else { throw self.error }
                let start = self.now
                var code: Int32 = 0
                self.publish("正在提取 JSON 参数…")
                while code == 0 && !self.shouldPause && self.thermal != .critical && self.now - start < 20 {
                    code = awai_step(ptr,self.thermal == .serious ? 1 : threads,false)
                }
                guard code >= 0 else { throw self.error }
                guard code == 1 else { throw TransferIssue("提取未完成，请重试或使用学科工具。") }
                let rawJSON = String(cString:awai_answer(ptr))
                let reply = try subject.evaluate(rawJSON)
                DispatchQueue.main.sync { self.lastToolSummary = reply.answer }
                self.publish("已通过 C++ 确定性求解，请核对提取式及单位", answer:reply.answer)
                self.log.write(item:item,status:"completed",details:["seconds":self.now - start,
                    "generated":awai_stats(ptr).generated,"sha256":model.sha256,
                    "json_valid":reply.jsonValid,"tool_input":reply.input])
            } catch {
                self.log.write(item:item,status:"failed",details:["error":error.localizedDescription])
                throw error
            }
        }
    }

    func modeSwitchBenchmark(model:LocalModel, context:Int32, kv:Int32, threads:Int32, useLoRA:Bool) {
        launch(test:true) {
            self.log.newRun()
            self.release()
            let dummy = Request(subject:.math, question:"switch", sha:model.sha256, prompt:"",
                                context:context, sampling:0, kv:kv, threads:threads, limit:16)
            let ptr = try self.load(model, dummy)
            var pairs: [(Subject, Subject)] = []
            for src in Subject.allCases {
                for dst in Subject.allCases where src != dst {
                    pairs.append((src, dst))
                }
            }
            var index = 0, passed = 0
            var maxSeconds = 0.0
            for round in 1...5 {
                for (src, dst) in pairs {
                    if self.shouldPause || self.thermal == .critical { throw TransferIssue("切换测试已中断") }
                    index += 1
                    let item = String(format:"SW%03d", index)
                    self.log.write(item:item, status:"started", details:["from":src.rawValue,"to":dst.rawValue,"round":round])
                    let t0 = self.now
                    var loraActive = false
                    do {
                        if awai_has_lora(ptr) && !awai_set_lora(ptr, -1, 0) { throw self.error }
                        if useLoRA && dst != .general, let entry = try? AdapterSpec.match(model, dst) {
                            try self.bind(entry, on:ptr)
                            loraActive = true
                        }
                        if dst != .general { _ = Lab.decode(awai_search(dst.rawValue, "函数")) }
                        let prompt = model.format("简述核心定义。", subject:dst, deep:false, knowledge:false)
                        guard awai_start(ptr, prompt, 16, 0, false, nil, 0) else { throw self.error }
                        let elapsed = self.now - t0
                        maxSeconds = max(maxSeconds, elapsed)
                        let ok = elapsed <= 5.0
                        if ok { passed += 1 }
                        self.log.write(item:item, status:"completed", details:[
                            "from":src.rawValue, "to":dst.rawValue, "round":round,
                            "seconds":elapsed, "within_5s":ok, "lora_active":loraActive,
                            "available_min":awai_stats(ptr).available_min
                        ])
                        if index % 5 == 0 {
                            self.publish(String(format:"切换 %d / 100 · 最长 %.2f 秒", index, maxSeconds))
                        }
                    } catch {
                        self.log.write(item:item, status:"failed", details:[
                            "from":src.rawValue, "to":dst.rawValue, "error":error.localizedDescription
                        ])
                        throw error
                    }
                }
            }
            self.publish(String(format:"100 次切换完成 · 最长 %.2f 秒 · 达标 %d/100", maxSeconds, passed))
        }
    }

    func recoveryBenchmark(model:LocalModel, context:Int32, kv:Int32, threads:Int32) {
        launch(test:true) {
            let questions:[BenchQuestion] = try resource("benchmark")
            let subset = Array(questions.prefix(10))
            guard subset.count == 10 else { throw TransferIssue("测试题集不完整") }
            self.log.newRun()
            self.release()
            let dummy = Request(subject:.math, question:"recovery", sha:model.sha256, prompt:"",
                                context:context, sampling:0, kv:kv, threads:threads, limit:32)
            let ptr = try self.load(model, dummy)
            func decodeTokens(_ prompt:String, resume:[Int32], target:Int, snapshotPath:String?,
                              restorePath:String?) throws -> (ids:[Int32], text:String, saved:Bool, restored:Bool) {
                let okStart = resume.withUnsafeBufferPointer { buf in
                    awai_start(ptr, prompt, 32, 0, false, buf.baseAddress, Int32(buf.count))
                }
                guard okStart else { throw self.error }
                var didRestore = false
                if let restorePath { didRestore = awai_restore(ptr, restorePath) }
                var code: Int32 = 0
                while code == 0 && !self.shouldPause && self.thermal != .critical {
                    let s = awai_stats(ptr)
                    if Int(s.generated) >= target { break }
                    code = awai_step(ptr, self.thermal == .serious ? 1 : threads, false)
                    guard code >= 0 else { throw self.error }
                }
                let s = awai_stats(ptr)
                let count = Int(s.generated)
                let ids: [Int32] = count > 0 ? (awai_output(ptr).map { Array(UnsafeBufferPointer(start:$0, count:count)) } ?? []) : []
                let text = String(validatingUTF8: awai_answer(ptr)) ?? ""
                var didSave = false
                if let snapshotPath, code == 0 {
                    didSave = awai_save(ptr, snapshotPath)
                }
                return (ids, text, didSave, didRestore)
            }
            var checkIndex = 0, lightOK = 0, binMatch = 0, binSkip = 0, binDiverge = 0
            let snapURL = FileManager.default.temporaryDirectory.appendingPathComponent("awai-rc-\(UUID().uuidString).kv")
            defer { try? FileManager.default.removeItem(at:snapURL) }
            for q in subset {
                if self.shouldPause || self.thermal == .critical { throw TransferIssue("恢复测试已中断") }
                var prompt = model.format(q.text, subject:q.subject, deep:false, benchmark:true)
                var base = try decodeTokens(prompt, resume:[], target:12, snapshotPath:nil, restorePath:nil)
                if base.ids.count < 4 {
                    prompt = model.format(q.text + "请简要分步说明依据。", subject:q.subject, deep:false, benchmark:true)
                    base = try decodeTokens(prompt, resume:[], target:12, snapshotPath:nil, restorePath:nil)
                }
                guard !self.shouldPause && self.thermal != .critical else { throw TransferIssue("恢复测试已中断") }
                guard base.ids.count >= 3 else { throw TransferIssue("基线输出过短，无法建立双中断点") }
                let cuts = [max(1, min(2, base.ids.count - 2)), max(2, min(base.ids.count / 2, base.ids.count - 1))]
                for (pt, cut) in cuts.enumerated() {
                    checkIndex += 1
                    let item = String(format:"RC%02d", checkIndex)
                    self.log.write(item:item, status:"started", details:["question":q.id,"point":pt+1,"cut":cut])
                    do {
                        try? FileManager.default.removeItem(at:snapURL)
                        let part = try decodeTokens(prompt, resume:[], target:cut, snapshotPath:snapURL.path, restorePath:nil)
                        let prefixIDs = part.ids
                        let prefixText = part.text
                        let binStatus: String
                        if part.saved {
                            let binRun = try decodeTokens(prompt, resume:prefixIDs, target:base.ids.count,
                                                          snapshotPath:nil, restorePath:snapURL.path)
                            if binRun.restored && binRun.ids == base.ids {
                                binStatus = "matched"; binMatch += 1
                            } else if !binRun.restored {
                                binStatus = "skipped"; binSkip += 1
                            } else {
                                binStatus = "diverged"; binDiverge += 1
                            }
                        } else {
                            binStatus = "skipped"; binSkip += 1
                        }
                        let lightRun = try decodeTokens(prompt, resume:prefixIDs, target:base.ids.count,
                                                        snapshotPath:nil, restorePath:nil)
                        let preserved = lightRun.ids.starts(with:prefixIDs) && lightRun.text.hasPrefix(prefixText)
                        if preserved { lightOK += 1 }
                        self.log.write(item:item, status:"completed", details:[
                            "question":q.id, "point":pt+1, "cut":cut, "baseline_tokens":base.ids.count,
                            "binary_status":binStatus, "light_preserved":preserved,
                            "light_exact_match":lightRun.ids == base.ids,
                            "available_min":awai_stats(ptr).available_min
                        ])
                        self.publish("恢复测试 \(checkIndex)/20 · 轻量 \(lightOK) · 二进制 \(binMatch)")
                    } catch {
                        self.log.write(item:item, status:"failed", details:["question":q.id,"error":error.localizedDescription])
                        throw error
                    }
                }
            }
            self.publish("恢复 20 点 · 轻量保留 \(lightOK)/20 · 二进制一致 \(binMatch)/\(20 - binSkip)（跳过 \(binSkip) · 分叉 \(binDiverge)）")
        }
    }

    func benchmark(model:LocalModel, context:Int32, kv:Int32, threads:Int32) {
        launch(test:true) {
            let questions:[BenchQuestion] = try resource("benchmark")
            guard questions.count == 40, questions.filter({ $0.short }).count == 30 else {
                throw TransferIssue("测试题集不完整")
            }
            self.log.newRun()
            self.release()
            var durations = [Double]()
            var badLengths = 0, misses = 0
            for (i,q) in questions.enumerated() {
                if self.shouldPause || self.thermal == .critical { throw TransferIssue("基准已中断，请另开实验") }
                let start = self.now
                let prompt = model.format(q.text, subject:q.subject, deep:false, benchmark:true)
                let r = Request(subject:q.subject, question:q.text, sha:model.sha256, prompt:prompt,
                    context:context, sampling:0, kv:kv, threads:threads, limit:q.short ? 96 : 160)
                self.log.write(item:q.id,status:"started",details:["short":q.short])
                do {
                    let trial = try self.run(model,r,bench:q,warm:i >= 10,start:start)
                    let d = trial.details
                    if d["length_ok"] as? Bool != true { badLengths += 1 }
                    if i >= 10 && (d["cached"] as? Int32 ?? 0) == 0 { misses += 1 }
                    if q.short {
                        durations.append(d["complete"] as? Bool == true ?
                            (d["seconds"] as? Double ?? .infinity) : .infinity)
                    }
                    self.log.write(item:q.id,status:"completed",details:d)
                } catch {
                    self.log.write(item:q.id,status:"failed",
                                   details:["short":q.short, "error":error.localizedDescription])
                    throw error
                }
            }
            let p90 = durations.sorted()[26]
            let time = p90.isFinite ? String(format:"%.1f 秒",p90) : "未达标"
            self.publish("短题 P90 \(time) · 长度异常 \(badLengths) · 热前缀未命中 \(misses)")
        }
    }
}

struct ChatView: View {
    private let draft: QuestionDocument?
    @State private var importedDraft = false
    init(draft: QuestionDocument? = nil) { self.draft = draft }
    @Environment(\.scenePhase) private var phase
    @ObservedObject private var chat = ChatRunner.shared
    @AppStorage("chatSubject") private var subject: Subject = .math
    @State private var question = ""
    @State private var models: [LocalModel] = []
    @AppStorage("chatModel") private var modelID = "qwen25"
    @State private var deep = false
    @State private var knowledge = true
    @AppStorage("subjectLoRA") private var useLoRA = false
    @State private var capacity = 1024
    @State private var threads = 2
    @State private var kv = 0
    @State private var confirmTest = false
    @State private var confirmSwitch = false
    @State private var confirmRecovery = false
    @State private var resourceError = ""
    private var model:LocalModel? { models.first { $0.id == modelID } }
    private var context: Int32 { Int32(model?.family == "qwen3" ? min(1024,capacity) : capacity) }

    private func submit() {
        guard let model else { return }
        chat.ask(question, subject:subject, model:model, deep:deep, knowledge:knowledge,
                 context:context, kv:Int32(kv), threads:Int32(threads), useLoRA:useLoRA)
    }
    private func refresh() {
        do {
            let list:[LocalModel] = try resource("manifest")
            models = list.filter { $0.installed }
            if model == nil { modelID = models.first?.id ?? "qwen25" }
            resourceError = ""
        } catch { resourceError = error.localizedDescription }
    }
    var body: some View {
        List {
            if !chat.busy {
                Picker("模式",selection:Binding(get:{ subject },set:{ value in
                    if value != subject {
                        chat.clearDisplay()
                        question = ""
                        subject = value
                    }
                })) {
                    ForEach(Subject.allCases,id:\.self) { s in
                        Text(s.label + (chat.saved[s] == nil ? "" : " · 暂停")).tag(s)
                    }
                }
            }
            if !chat.status.isEmpty {
                Text(chat.status).font(.caption2).foregroundStyle(.mint)
            }
            if chat.busy {
                if chat.thinking { Button("现在作答") { chat.conclude() } }
                Button(chat.testing ? "中止测试" : "暂停") { chat.stop() }
            }
            if !chat.output.isEmpty {
                Text(PaperMath.display(chat.output, chemistry:subject == .chemistry))
                if !chat.busy && !chat.lastToolSummary.isEmpty, let model {
                    Button("核验并中文讲解") {
                        let prompt = "原题：\(question)\n本地确定性工具已给出结果：\n\(chat.lastToolSummary)\n请用中文简短核验适用条件与单位，并给出解题步骤，不要更改已核对的数值结论。"
                        chat.ask(prompt, subject:subject, model:model, deep:false, knowledge:knowledge,
                                 context:context, kv:Int32(kv), threads:Int32(threads), useLoRA:useLoRA)
                    }
                }
            }
            if !chat.busy {
                if let saved = chat.saved[subject] {
                    Section("上次暂停 · " + saved.subject.label) {
                        Text(PaperMath.display(saved.question, chemistry:subject == .chemistry))
                        if chat.output.isEmpty && !saved.answer.isEmpty {
                            Text(PaperMath.display(saved.answer, chemistry:subject == .chemistry))
                        }
                        if let matching = models.first(where: { $0.sha256 == saved.sha }) {
                            Button(saved.sampling > 0 ? "继续 +60 秒" : "继续作答") {
                                modelID = matching.id
                                chat.ask(saved.question,subject:saved.subject,model:matching,deep:saved.sampling > 0,
                                         knowledge:false,context:saved.context,kv:saved.kv,threads:saved.threads,resume:saved)
                            }
                            if saved.sampling > 0 {
                                Button("直接作答") {
                                    chat.ask(saved.question,subject:saved.subject,model:matching,deep:true,
                                             knowledge:false,context:saved.context,kv:saved.kv,threads:saved.threads,resume:saved,end:true)
                                }
                            }
                            if saved.adapter != nil {
                                Text("本题包含学科 LoRA").font(.caption2)
                                Button("用基础模型重答") {
                                    modelID = matching.id
                                    chat.ask(saved.question,subject:saved.subject,model:matching,deep:saved.sampling > 0,
                                             knowledge:knowledge,context:saved.context,kv:saved.kv,threads:saved.threads)
                                }
                            }
                        } else { Text("请重新导入原模型") }
                        Button("放弃本题",role:.destructive) { chat.forget(subject) }
                    }
                } else if let model {
                    editor(model)
                    settings(model)
                }
                if models.isEmpty {
                    Text(resourceError.isEmpty ? "请从“导入资源”安装清单中的 GGUF。保持原文件名。" : resourceError)
                    Button("重新检测") { refresh() }
                }
            }
        }
        .navigationTitle("离线问答")
        .onAppear {
            refresh()
            if !importedDraft, let draft {
                importedDraft = true
                chat.clearDisplay()
                subject = Subject(rawValue:draft.mode) ?? .general
                question = draft.question
            }
        }
        .onDisappear { chat.unload() }
        .onChange(of:phase) { _, new in if new != .active { chat.stop() } }
        .confirmationDialog("新建一轮 40 题测试，现有日志请先导出。",isPresented:$confirmTest) {
            Button("开始测试") {
                if let model {
                    chat.benchmark(model:model,context:context,kv:Int32(kv),threads:Int32(threads))
                }
            }
        }
        .confirmationDialog("新建一轮 100 次有向模式切换测试（20 种切换×5），现有日志请先导出。",isPresented:$confirmSwitch) {
            Button("开始切换测试") {
                if let model {
                    chat.modeSwitchBenchmark(model:model,context:context,kv:Int32(kv),threads:Int32(threads),useLoRA:useLoRA)
                }
            }
        }
        .confirmationDialog("新建一轮 20 点恢复一致性测试（10 题×2 中断点），现有日志请先导出。",isPresented:$confirmRecovery) {
            Button("开始恢复测试") {
                if let model {
                    chat.recoveryBenchmark(model:model,context:context,kv:Int32(kv),threads:Int32(threads))
                }
            }
        }
    }

    @ViewBuilder private func editor(_ model: LocalModel) -> some View {
        Section {
            TextField("输入问题",text:$question)
            NavigationLink("符号键盘") { SymbolPad(text:$question) }
            if model.sampling != 0 {
                Toggle("深思",isOn:$deep)
                    .onChange(of:deep) { _,value in capacity = value && model.family == "qwen35" ? 2048 : 1024 }
            }
            Button(deep ? "深思 60 秒" : "快速回答") { submit() }
                .disabled(question.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty)
            if subject != .general {
                Button("提取并计算") {
                    chat.solve(question,subject:subject,model:model,context:context,kv:Int32(kv),threads:Int32(threads))
                }.disabled(question.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty)
            }
            Button("清空本模式") { chat.forget(subject); question = "" }
        }
    }

    @ViewBuilder private func settings(_ model:LocalModel) -> some View {
        Section("推理设置") {
            Picker("模型",selection:$modelID) {
                ForEach(models) { item in Text(item.name).tag(item.id) }
            }
            .onChange(of:modelID) { _,_ in
                deep = false
                capacity = 1024
                kv = 0
                chat.clearDisplay()
            }
            if subject != .general {
                Toggle("知识补充",isOn:$knowledge)
                Toggle("学科 LoRA",isOn:$useLoRA)
                    .onChange(of:useLoRA) { _,_ in chat.clearDisplay() }
            }
            Picker("上下文",selection:$capacity) {
                Text("512").tag(512)
                Text("1024").tag(1024)
                if model.family != "qwen3" { Text("2048").tag(2048) }
            }
            Picker("线程",selection:$threads) {
                Text("1").tag(1)
                Text("2").tag(2)
            }
            Picker("KV",selection:$kv) {
                Text("F16").tag(0)
                Text("F16 + FA").tag(1)
                Text("Q8 + FA").tag(2)
            }
            Button("基准测试 · 40 题") { confirmTest = true }
            Button("模式切换 · 100 次") { confirmSwitch = true }
            Button("恢复一致性 · 20 点") { confirmRecovery = true }
        }
    }
}
#endif
