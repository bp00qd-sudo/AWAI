import Foundation
import Combine
import WatchConnectivity
import CryptoKit

/// Only small journal updates and file moves run on io. Hashing always runs separately.
final class WatchTransfer: NSObject, ObservableObject, WCSessionDelegate, URLSessionDownloadDelegate, @unchecked Sendable {
    static let shared = WatchTransfer()
    static let sessionID = "org.awai.lan.v1"
    @Published var status = "等待导入"
    let io = DispatchQueue(label: "awai.watch.transfer")
    private let hashing = DispatchQueue(label: "awai.watch.hash", qos: .utility)
    private let state = NSLock()
    private var active = false
    private var checking = Set<UUID>()
    private var initialized = false
    let fm = FileManager.default
    var inbox: URL { URL.applicationSupportDirectory.appendingPathComponent("Inbox") }
    var isActive: Bool { state.withLock { active } }
    var currentLAN: UUID? {
        get { UserDefaults.standard.string(forKey: "currentP7").flatMap(UUID.init(uuidString:)) }
        set { UserDefaults.standard.set(newValue?.uuidString, forKey: "currentP7") }
    }
    // Construct one background session per identifier, on the serial queue.
    lazy var background: URLSession = {
        let config = URLSessionConfiguration.background(withIdentifier: Self.sessionID)
        config.isDiscretionary = false
        config.allowsCellularAccess = false
        return URLSession(configuration: config, delegate: self, delegateQueue: nil)
    }()
    var urlEventsDone = false
    struct Job: Codable {
        let id: UUID
        let spec: TransferSpec
        let url: URL?
        let start: Date
        let uptime: Double
        var retry: Int
        var item: String { url == nil ? "P6" : "P7" }
        var details: [String:Any] {
            ["transfer_id":id.uuidString, "name":spec.name, "bytes":spec.size,
             "sha256":spec.sha256, "chunk_bytes":spec.chunkSize, "retry":retry,
             "start_at":start.timeIntervalSince1970]
        }
    }
    func directory(_ id: UUID) -> URL { inbox.appendingPathComponent(id.uuidString) }
    func piece(_ id: UUID, _ i: Int) -> URL { directory(id).appendingPathComponent("\(i).part") }
    func load(_ id: UUID) throws -> Job {
        let data = try Data(contentsOf: directory(id).appendingPathComponent("job.json"))
        let job = try JSONDecoder().decode(Job.self, from: data)
        try job.spec.validate()
        guard job.id == id else { throw TransferIssue("传输编号不匹配") }
        return job
    }
    func save(_ job: Job) throws {
        let dir = try TransferSpec.directory(directory(job.id))
        try JSONEncoder().encode(job).write(to: dir.appendingPathComponent("job.json"), options: .atomic)
    }
    func show(_ text: String) { DispatchQueue.main.async { self.status = text } }
    func record(_ item: String, _ status: String, _ details: [String:Any]) {
        ProbeLog.shared.write(item: item, status: status, details: details)
    }
    func failure(_ item: String, _ error: Error, _ details: [String:Any] = [:]) {
        var context = details
        let e = error as NSError
        context["error"] = e.localizedDescription
        context["domain"] = e.domain
        context["code"] = e.code
        let ats = e.domain == NSURLErrorDomain && e.code == -1022
        if ats { context["reason"] = "blocked_ats" }
        record(item, "failed", context)
        show(ats ? "HTTP 受到 ATS 限制，请改用手机传输" : e.localizedDescription)
        if item == "P6", let id = context["transfer_id"] as? String, WCSession.default.activationState == .activated {
            WCSession.default.transferUserInfo(["type":"error","id":id,"message":e.localizedDescription])
        }
    }
    func start() {
        guard state.withLock({ if initialized { return false }; initialized = true; return true }) else { return }
        if WCSession.isSupported() {
            WCSession.default.delegate = self
            WCSession.default.activate()
        }
        io.async { _ = self.background }
    }
    func setActive(_ value: Bool) {
        state.withLock { active = value }
        guard value else { return }
        io.async {
            for dir in (try? self.fm.contentsOfDirectory(at: self.inbox, includingPropertiesForKeys: nil)) ?? [] {
                if let id = UUID(uuidString: dir.lastPathComponent), let job = try? self.load(id) {
                    self.checkIfReady(job)
                }
            }
        }
    }
    func cancelLAN() {
        io.async {
            guard let id = self.currentLAN else { self.show("当前没有局域网下载"); return }
            guard !self.checking.contains(id) else { self.show("正在校验，请稍候"); return }
            self.currentLAN = nil
            self.background.getAllTasks { tasks in
                for task in tasks where task.taskDescription?.hasPrefix(id.uuidString + "/") == true {
                    task.cancel()
                }
            }
            try? self.fm.removeItem(at: self.directory(id))
            self.record("P7", "cancelled", ["transfer_id":id.uuidString])
            self.show("已清除未完成的局域网下载")
        }
    }
    func sendExport(_ url: URL) throws {
        guard WCSession.isSupported(), WCSession.default.activationState == .activated else {
            throw TransferIssue("已封存，连接手机后请重新点导出")
        }
        WCSession.default.transferFile(url, metadata: ["type":"export","name":url.lastPathComponent])
        show("已排队导出 \(url.lastPathComponent)")
    }
    func session(_ session: WCSession, activationDidCompleteWith activationState: WCSessionActivationState, error: Error?) {
        if let error { show(error.localizedDescription) }
    }
    func session(_ session: WCSession, didFinish fileTransfer: WCSessionFileTransfer, error: Error?) {
        if let error { show("导出失败，请重试。\(error.localizedDescription)") }
    }
    func handleBackgroundConnectivity() async {
        start()
        for _ in 0..<25 {
            if Task.isCancelled { return }
            try? await Task.sleep(nanoseconds: 80_000_000)
            if WCSession.default.activationState == .activated && !WCSession.default.hasContentPending { return }
        }
    }
    func session(_ session: WCSession, didReceive file: WCSessionFile) {
        guard let meta = file.metadata, meta["type"] as? String == "part",
              let raw = meta["info"] as? Data, let index = meta["index"] as? Int else { return }
        // The temporary URL expires when this callback returns.
        io.sync {
            var context: [String:Any] = [:]
            do {
                let info = try JSONDecoder().decode(PhoneTransfer.self, from: raw)
                if UserDefaults.standard.bool(forKey: "cancel-" + info.id.uuidString) { return }
                context["transfer_id"] = info.id.uuidString
                try info.spec.validate()
                guard info.spec.chunks.indices.contains(index) else { throw TransferIssue("分块编号无效") }
                if let digest = UserDefaults.standard.string(forKey: "receipt-" + info.id.uuidString),
                   digest == info.spec.sha256 {
                    self.receipt(info.id, digest)
                    return
                }
                var job = Job(id: info.id, spec: info.spec, url: nil, start: info.start,
                              uptime: info.uptime, retry: meta["retry"] as? Int ?? 0)
                context = job.details
                if let old = try? load(info.id) {
                    guard old.spec == info.spec, old.item == "P6" else { throw TransferIssue("分块清单冲突") }
                    job.retry = max(old.retry, job.retry)
                } else {
                    record("P6","started",job.details)
                    try TransferSpec.requireSpace(job.spec.size * 2, in: TransferSpec.directory(inbox))
                }
                try save(job)
                try receive(file.fileURL, job: job, index: index)
            } catch { failure("P6", error, context) }
        }
    }
    func session(_ session: WCSession, didReceiveUserInfo userInfo: [String:Any]) {
        if userInfo["type"] as? String == "abandon",
           let code = userInfo["id"] as? String, let id = UUID(uuidString: code) {
            io.async {
                UserDefaults.standard.set(true, forKey: "cancel-" + id.uuidString)
                guard !self.checking.contains(id), let job = try? self.load(id), job.url == nil else { return }
                try? self.fm.removeItem(at: self.directory(id))
                self.record("P6","cancelled",job.details)
                self.show("传输已取消")
            }
            return
        }
        guard userInfo["type"] as? String == "timing", let id = userInfo["id"] as? String,
              let digest = userInfo["sha256"] as? String,
              UserDefaults.standard.string(forKey: "receipt-" + id) == digest else { return }
        let valid = userInfo["valid"] as? Bool == true
        var payload = userInfo
        payload["transfer_id"] = id
        record("P6",valid ? "completed" : "failed",payload)
        let seconds = userInfo["elapsed_s"] as? Double ?? 0
        show(valid ? String(format:"P6 校验通过，%.1f 秒", seconds) : "P6 校验通过，计时无效")
    }
    private func receipt(_ id: UUID, _ digest: String) {
        guard WCSession.default.activationState == .activated else { show("等待手机重新连接后重发"); return }
        WCSession.default.transferUserInfo(["type":"receipt","id":id.uuidString,"sha256":digest,
                                             "verified_at":Date().timeIntervalSince1970])
    }
    func receive(_ temp: URL, job: Job, index: Int) throws {
        guard try TransferSpec.byteCount(temp) == job.spec.length(index) else { throw TransferIssue("分块长度错误") }
        let staged = piece(job.id, index)
        let duplicate = fm.fileExists(atPath: staged.path)
        if !duplicate { try fm.moveItem(at: temp, to: staged) }
        var details = job.details
        details["index"] = index
        details["received_at"] = Date().timeIntervalSince1970
        details["duplicate"] = duplicate
        record(job.item,"received",details)
        checkIfReady(job)
    }
    func checkIfReady(_ job: Job) {
        guard !checking.contains(job.id) else { return }
        let count = job.spec.chunks.indices.filter { fm.fileExists(atPath: piece(job.id, $0).path) }.count
        guard count == job.spec.chunks.count else {
            show("\(job.item) 已收到 \(count)/\(job.spec.chunks.count) 块")
            return
        }
        guard isActive else { show("返回应用完成文件校验"); return }
        checking.insert(job.id)
        show("正在校验 \(job.spec.name)")
        hashing.async {
            let result = Result { try self.verify(job) }
            self.io.async {
                self.checking.remove(job.id)
                switch result {
                case .failure(is CancellationError):
                    self.show("文件校验暂停")
                    if self.isActive { self.checkIfReady(job) }
                case .failure(let error): self.failure(job.item, error, job.details)
                case .success: self.finish(job)
                }
            }
        }
    }
    private func verify(_ job: Job) throws {
        let spec = job.spec
        let dir = directory(job.id)
        let assembly = dir.appendingPathComponent("assembled.tmp")
        if fm.fileExists(atPath: assembly.path) { try fm.removeItem(at: assembly) }
        try TransferSpec.requireSpace(spec.size, in: dir)
        let output = try TransferSpec.createFile(assembly)
        defer { try? output.close(); try? fm.removeItem(at: assembly) }
        var hash = SHA256()
        for index in spec.chunks.indices {
            let file = piece(job.id,index)
            let input = try FileHandle(forReadingFrom: file)
            defer { try? input.close() }
            var part = SHA256()
            try TransferSpec.stream(input, bytes: spec.length(index)) { data in
                guard self.isActive else { throw CancellationError() }
                part.update(data: data)
                hash.update(data: data)
                try output.write(contentsOf: data)
            }
            guard TransferSpec.hex(part.finalize()) == spec.chunks[index] else {
                try? fm.removeItem(at: file)
                throw TransferIssue("第 \(index + 1) 块校验失败，请补传")
            }
        }
        try output.synchronize()
        try output.close()
        guard TransferSpec.hex(hash.finalize()) == spec.sha256,
              try TransferSpec.byteCount(assembly) == spec.size else { throw TransferIssue("整文件校验失败，原文件保留") }
        let folder = spec.name.lowercased().hasSuffix(".gguf") ? "Models" : "Resources"
        let target = try TransferSpec.directory(URL.applicationSupportDirectory.appendingPathComponent(folder))
        var destination = target.appendingPathComponent(spec.name)
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        if spec.name == "awai.sqlite" {
            awai_close_knowledge()
            defer { Lab.openKnowledge() }
            let meta = Lab.decode(awai_open_knowledge(assembly.path))
            guard meta["ok"] as? Bool == true else { throw TransferIssue("知识库格式不兼容") }
            awai_close_knowledge()
            try TransferSpec.publish(assembly, as: destination)
        } else {
            try TransferSpec.publish(assembly, as: destination)
        }
        try destination.setResourceValues(values)
    }
    private func finish(_ job: Job) {
        var details = job.details
        let now = Date()
        details["verified_at"] = now.timeIntervalSince1970
        if job.item == "P6" {
            UserDefaults.standard.set(job.spec.sha256, forKey: "receipt-" + job.id.uuidString)
            record("P6","verified",details)
            receipt(job.id,job.spec.sha256)
            show("校验通过，等待手机回传耗时")
        } else {
            if currentLAN == job.id { currentLAN = nil }
            let elapsed = TransferSpec.clock - job.uptime
            let valid = elapsed > 0 && abs(now.timeIntervalSince(job.start) - elapsed) < 3
            details["elapsed_s"] = elapsed
            details["bytes_per_s"] = valid ? Double(job.spec.size) / elapsed : 0
            details["valid"] = valid
            record("P7", valid ? "completed" : "failed", details)
            show(valid ? String(format:"P7 校验通过，%.1f 秒",elapsed) : "P7 校验通过，计时无效")
        }
        try? fm.removeItem(at: directory(job.id))
    }
}
