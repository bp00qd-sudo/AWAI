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
    var operations: [String:String] {
        switch self {
        case .math: return ["calc":"x^2-5x+6=0"]
        case .physics: return ["force":"m=2,a=3,F=?", "current":"U=12,R=3,I=?", "energy":"m=2,v=3,Ek=?"]
        case .chemistry: return ["balance":"Fe+O2=Fe2O3","mass":"CaCO3"]
        case .biology: return ["cross":"Aa*Aa"]
        case .general: return [:]
        }
    }

    func toolPrompt(_ text: String) -> String {
        let forms = operations.sorted { $0.key < $1.key }.map { "\($0.key):\($0.value)" }.joined(separator:" 或 ")
        return "仅输出工具调用。可用格式 \(forms)。依据题目替换参数。物理使用国际单位。不能确定请输出 none。题目\n\(text)"
    }

    func evaluate(_ call: String) throws -> String {
        let parts = call.split(separator:":",maxSplits:1)
        guard parts.count == 2, operations[String(parts[0])] != nil,
              parts[1].utf8.count <= 256 else { throw TransferIssue("未识别出可计算的问题，请改用自由问答。") }
        let input = (parts[0] == "mass" ? "摩尔质量:" : "") + String(parts[1])
        let json = Lab.decode(awai_solve(rawValue,input))
        guard json["ok"] as? Bool == true, let result = json["answer"] as? String,
              !result.isEmpty else { throw TransferIssue("请检查模型提取的参数，或在学科工具中手动输入。") }
        return "提取式 \(input)\n\(result)"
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

    func format(_ input: String, subject: Subject, deep: Bool, previous: Turn? = nil,
                knowledge: Bool = false, benchmark: Bool = false) -> String {
        func plain(_ s: String) -> String {
            s.replacingOccurrences(of: "<|", with: "＜|")
                .replacingOccurrences(of: "<think>", with: "＜think＞")
                .replacingOccurrences(of: "</think>", with: "＜/think＞")
        }
        var instruction = "请用中文简答，先给结论。条件不足请说明。"
        if !benchmark { instruction += subject.prompt }
        var prompt = "<|im_start|>system\n\(instruction)<|im_end|>\n"
        if let previous {
            prompt += "<|im_start|>user\n\(plain(previous.question))<|im_end|>\n"
            prompt += "<|im_start|>assistant\n\(plain(previous.answer))<|im_end|>\n"
        }
        var context = ""
        if knowledge && subject != .general {
            let json = Lab.decode(awai_search(subject.rawValue, input))
            if json["ok"] as? Bool == true, let card = json["answer"] as? String {
                context = "可参考本地知识（无关则忽略）\n\(plain(String(card.prefix(120))))\n"
            }
        }
        prompt += "<|im_start|>user\n\(context)\(plain(input))<|im_end|>\n<|im_start|>assistant\n"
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
    private let worker = DispatchQueue(label: "AWAI.decode", qos: .userInitiated)
    private let lock = NSLock()
    private var pause = false, finish = false
    private var engine: OpaquePointer?
    private var loaded = ""
    private var previous: [Subject:Turn] = [:]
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
        worker.async { self.previous[subject] = nil }
    }
    func clearDisplay() {
        guard !busy else { return }
        output = ""
        status = ""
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
            var turn = previous[r.subject]
            if turn?.modelSHA != r.sha || turn?.adapter != r.adapter { turn = nil }
            r.prompt = model.format(r.question,subject:r.subject,deep:r.sampling != 0,previous:turn,knowledge:knowledge)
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
        }
        if code == 0 {
            if thermal == .critical { outcome = "critical" }
            else if shouldPause { outcome = "interrupted" }
            else { outcome = "timeout" }
        }
        let complete = code == 1 && !stats.thinking && !r.answer.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty
        publish((complete ? "已完成" : (code == 0 ? "已暂停" : "未获得完整回答")) + adapterStatus, answer:r.answer)
        let seconds = now - start
        var details: [String:Any] = [
            "seconds":seconds, "complete":complete, "outcome":outcome, "model_sha256":model.sha256,
            "input_tokens":stats.input_count, "generated":stats.generated,
            "cached":stats.cached, "expected_warm":warm, "restored":restored,
            "ctx":r.context, "threads":stats.threads, "reduced_threads":reduced,
            "kv":r.kv, "sampling":r.sampling, "forced_end":stats.forced_end,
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
                previous[r.subject] = Turn(question:String(r.question.prefix(90)), answer:String(r.answer.prefix(90)),
                                           modelSHA:r.sha, adapter:r.adapter)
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
                                context:context,sampling:0,kv:kv,threads:threads,limit:64)
                let ptr = try self.load(model,r)
                if awai_has_lora(ptr) && !awai_set_lora(ptr,-1,0) { throw self.error }
                guard awai_start(ptr,prompt,64,0,false,nil,0),
                      awai_tool_grammar(ptr,subject.rawValue) else { throw self.error }
                let start = self.now
                var code: Int32 = 0
                self.publish("正在提取计算参数…")
                while code == 0 && !self.shouldPause && self.thermal != .critical && self.now - start < 20 {
                    code = awai_step(ptr,self.thermal == .serious ? 1 : threads,false)
                }
                guard code >= 0 else { throw self.error }
                guard code == 1 else { throw TransferIssue("提取未完成，请重试或使用学科工具。") }
                let reply = try subject.evaluate(String(cString:awai_answer(ptr)))
                self.publish("请核对提取式及单位", answer:reply)
                self.log.write(item:item,status:"completed",details:["seconds":self.now - start,
                    "generated":awai_stats(ptr).generated,"sha256":model.sha256])
            } catch {
                self.log.write(item:item,status:"failed",details:["error":error.localizedDescription])
                throw error
            }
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
            if !chat.output.isEmpty { Text(PaperMath.display(chat.output, chemistry:subject == .chemistry)) }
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
        }
    }
}
#endif
