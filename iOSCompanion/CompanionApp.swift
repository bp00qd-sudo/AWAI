import Foundation
import SwiftUI
import WatchConnectivity
import CryptoKit
import UniformTypeIdentifiers

@main
struct CompanionApp: App {
    @StateObject private var bridge = CompanionSessionManager.shared
    init() {
        // A background launch for a WatchConnectivity callback may have no window.
        CompanionSessionManager.shared.start()
    }
    var body: some Scene {
        WindowGroup {
            CompanionView(bridge: bridge)
        }
    }
}

struct CompanionView: View {
    @ObservedObject var bridge: CompanionSessionManager
    @State private var importing = false
    @State private var abandoning = false
    @State private var chunkMiB = 32

    var body: some View {
        NavigationStack {
            List {
                Section("配对状态") {
                    Text(bridge.connection)
                    Text(bridge.note).font(.callout).textSelection(.enabled)
                }
                Section {
                    Picker("每块大小", selection: $chunkMiB) {
                        Text("32 MiB").tag(32)
                        Text("64 MiB").tag(64)
                    }.pickerStyle(.segmented)
                    Button("生成并发送 50 MB 测试文件") { bridge.prepare(nil, chunkMiB: chunkMiB) }
                    Button("导入 GGUF 或资源文件") { importing = true }
                    Button("重发上次未确认的文件") { bridge.retry() }
                    Button("取消待确认的发送", role: .destructive) { abandoning = true }
                        .confirmationDialog("停止排队及重发，已经送达的文件会保留。", isPresented: $abandoning) {
                            Button("取消发送", role: .destructive) { bridge.abandon() }
                        }
                } header: {
                    Text("发送到手表")
                } footer: {
                    Text("手表会核对每个分块和完整文件。一次发送一个文件，待手表回执后再发送下一个。模型运算只在手表上进行。")
                }
                Section("手表导出文件") {
                    if bridge.exports.isEmpty { Text("尚未收到文件").foregroundStyle(.secondary) }
                    ForEach(bridge.exports, id: \.self) { item in
                        ShareLink(item: item) {
                            Label(item.lastPathComponent, systemImage: "square.and.arrow.up")
                        }
                    }
                }
            }
            .navigationTitle("AWAI")
            .fileImporter(isPresented: $importing, allowedContentTypes: [.data]) { result in
                switch result {
                case .success(let url): bridge.prepare(url, chunkMiB: chunkMiB)
                case .failure(let error): bridge.note = error.localizedDescription
                }
            }
        }
    }
}

final class CompanionSessionManager: NSObject, ObservableObject, WCSessionDelegate {
    static let shared = CompanionSessionManager()
    @Published var connection = "正在连接手表"
    @Published var note = "等待操作"
    @Published var exports: [URL] = []
    private let work = DispatchQueue(label: "awai.companion.io", qos: .utility)
    private let fm = FileManager.default
    private var outgoing: URL { URL.applicationSupportDirectory.appendingPathComponent("Outgoing") }
    private var exportDir: URL { URL.documentsDirectory.appendingPathComponent("WatchExports") }
    private var envelope: URL { outgoing.appendingPathComponent("pending.json") }

    func start() {
        guard WCSession.isSupported() else { connection = "此设备不支持手表连接"; return }
        let session = WCSession.default
        session.delegate = self
        session.activate()
        work.async { self.refreshExports() }
    }
    private func show(_ text: String) { DispatchQueue.main.async { self.note = text } }
    private func refreshExports() {
        let files = (try? fm.contentsOfDirectory(at: exportDir, includingPropertiesForKeys: nil)) ?? []
        DispatchQueue.main.async {
            self.exports = files.filter { !$0.lastPathComponent.hasPrefix(".") }.sorted { $0.path > $1.path }
        }
    }
    private func update(_ session: WCSession, _ error: Error? = nil) {
        let ready = session.activationState == .activated
        let summary = !ready ? "会话尚未激活" : !session.isPaired ? "没有配对手表"
            : !session.isWatchAppInstalled ? "手表尚未安装 AWAI" : "已配对 · 可以排队传输"
        DispatchQueue.main.async { self.connection = error?.localizedDescription ?? summary }
    }
    private func checkSession() throws {
        guard WCSession.isSupported(), WCSession.default.activationState == .activated,
              WCSession.default.isPaired, WCSession.default.isWatchAppInstalled else {
            throw TransferIssue("请确认手表应用已安装并等待会话激活")
        }
    }
    func prepare(_ source: URL?, chunkMiB: Int) {
        work.async {
            do {
                try self.checkSession()
                guard !self.fm.fileExists(atPath: self.envelope.path) else {
                    throw TransferIssue("上一次传输仍待确认，可重发")
                }
                let dir = try TransferSpec.directory(self.outgoing)
                let access = source?.startAccessingSecurityScopedResource() ?? false
                defer { if access { source?.stopAccessingSecurityScopedResource() } }
                let bytes = try source.map { try TransferSpec.byteCount($0) } ?? TransferSpec.testBytes
                let name = source?.lastPathComponent ?? TransferSpec.testName
                guard TransferSpec.safeName(name), bytes > 0, bytes <= 4096 * TransferSpec.mib else {
                    throw TransferIssue("文件名无效或大小超出范围")
                }
                try TransferSpec.requireSpace(bytes * 2, in: dir)
                self.show("正在准备 \(name)")
                let reader = try source.map { try FileHandle(forReadingFrom: $0) }
                defer { try? reader?.close() }
                let seed = Data(SHA256.hash(data: Data("AWAI-P6-v1".utf8)))
                var pattern = seed
                while pattern.count < 256 * 1024 { pattern += pattern }
                let id = UUID()
                let stage = try TransferSpec.directory(dir.appendingPathComponent(id.uuidString))
                var ready = false
                defer { if !ready { try? self.fm.removeItem(at: stage) } }
                var total = SHA256(), chunks: [String] = []
                let chunkSize = chunkMiB * TransferSpec.mib
                for offset in stride(from: 0, to: bytes, by: chunkSize) {
                    let piece = stage.appendingPathComponent("\(chunks.count).part")
                    let output = try TransferSpec.createFile(piece)
                    defer { try? output.close() }
                    var hash = SHA256()
                    func append(_ data: Data) throws {
                        try output.write(contentsOf: data)
                        hash.update(data: data)
                        total.update(data: data)
                    }
                    var length = min(bytes - offset, chunkSize)
                    if let reader {
                        try TransferSpec.stream(reader, bytes: length, consume: append)
                    } else {
                        while length > 0 {
                            let count = min(length, pattern.count)
                            try append(pattern.prefix(count))
                            length -= count
                        }
                    }
                    chunks.append(TransferSpec.hex(hash.finalize()))
                }
                let spec = TransferSpec(name: name, size: bytes, sha256: TransferSpec.hex(total.finalize()),
                                        chunkSize: chunkSize, chunks: chunks)
                try spec.validate()
                let info = PhoneTransfer(id: id, spec: spec, start: Date(), uptime: TransferSpec.clock)
                try JSONEncoder().encode(info).write(to: self.envelope, options: .atomic)
                ready = true
                try self.enqueue(info, retry: 0)
            } catch { self.show(error.localizedDescription) }
        }
    }
    private func pending() throws -> PhoneTransfer {
        try JSONDecoder().decode(PhoneTransfer.self, from: Data(contentsOf: envelope))
    }
    private func enqueue(_ info: PhoneTransfer, retry: Int) throws {
        try checkSession()
        let session = WCSession.default
        let encoded = try JSONEncoder().encode(info)
        let queued = Set(session.outstandingFileTransfers.compactMap { $0.file.metadata?["key"] as? String })
        for i in info.spec.chunks.indices {
            let key = "\(info.id.uuidString)/\(i)"
            guard !queued.contains(key) else { continue }
            let file = outgoing.appendingPathComponent("\(key).part")
            guard try TransferSpec.byteCount(file) == info.spec.length(i) else { throw TransferIssue("分块长度异常") }
            session.transferFile(file, metadata: ["type": "part", "key": key, "info": encoded, "index": i, "retry": retry])
        }
        show("已排队 \(info.spec.chunks.count) 块，等待手表校验。\nSHA-256 \(info.spec.sha256)")
    }
    func retry() {
        work.async {
            do {
                guard self.fm.fileExists(atPath: self.envelope.path) else { throw TransferIssue("没有待确认的文件") }
                let info = try self.pending()
                let key = info.id.uuidString
                let attempt = UserDefaults.standard.integer(forKey: key) + 1
                UserDefaults.standard.set(attempt, forKey: key)
                try self.enqueue(info, retry: attempt)
            } catch { self.show(error.localizedDescription) }
        }
    }
    func abandon() {
        work.async {
            do {
                let id = try self.pending().id.uuidString
                if WCSession.isSupported(), WCSession.default.activationState == .activated {
                    let session = WCSession.default
                    for task in session.outstandingFileTransfers where
                        (task.file.metadata?["key"] as? String)?.hasPrefix(id + "/") == true { task.cancel() }
                    session.transferUserInfo(["type":"abandon","id":id])
                }
                try self.fm.removeItem(at: self.envelope)
                try? self.fm.removeItem(at: self.outgoing.appendingPathComponent(id))
                UserDefaults.standard.removeObject(forKey: id)
                self.show("已取消待确认的发送")
            } catch { self.show(error.localizedDescription) }
        }
    }
    func session(_ session: WCSession, activationDidCompleteWith activationState: WCSessionActivationState, error: Error?) {
        update(session, error)
        work.async {
            if let info = try? self.pending() { self.show("\(info.spec.name) 仍在等待手表回执，可手动重发") }
        }
    }
    func sessionDidBecomeInactive(_ session: WCSession) { update(session) }
    func sessionDidDeactivate(_ session: WCSession) { session.activate() }
    func sessionWatchStateDidChange(_ session: WCSession) { update(session) }
    func session(_ session: WCSession, didFinish fileTransfer: WCSessionFileTransfer, error: Error?) {
        if let error { show("文件发送失败，可重发。\(error.localizedDescription)") }
    }
    func session(_ session: WCSession, didReceiveUserInfo userInfo: [String : Any]) {
        let received = Date(), uptime = TransferSpec.clock
        work.async {
            guard let type = userInfo["type"] as? String, let id = userInfo["id"] as? String,
                  let info = try? self.pending(), id == info.id.uuidString else { return }
            if type == "error" {
                self.show(userInfo["message"] as? String ?? "手表校验失败，请重发")
                return
            }
            guard type == "receipt", userInfo["sha256"] as? String == info.spec.sha256 else { return }
            let elapsed = uptime - info.uptime
            let wall = received.timeIntervalSince(info.start)
            let valid = elapsed > 0 && abs(wall - elapsed) < 3
            let speed = valid ? Double(info.spec.size) / elapsed : 0
            var result: [String: Any] = ["type":"timing", "id":id, "sha256":info.spec.sha256,
                "sent_at": info.start.timeIntervalSince1970, "receipt_at": received.timeIntervalSince1970,
                "elapsed_s":elapsed, "valid":valid, "bytes_per_s":speed,
                "retry":UserDefaults.standard.integer(forKey: id), "bytes":info.spec.size]
            result["verified_at"] = userInfo["verified_at"]
            guard session.activationState == .activated else { self.show("回执会话未激活，请重发"); return }
            session.transferUserInfo(result)
            for queued in session.outstandingFileTransfers where
                (queued.file.metadata?["key"] as? String)?.hasPrefix(id + "/") == true { queued.cancel() }
            do {
                try self.fm.removeItem(at: self.envelope)
                try? self.fm.removeItem(at: self.outgoing.appendingPathComponent(id))
                UserDefaults.standard.removeObject(forKey: id)
                self.show(valid ? String(format: "手表校验通过，端到端 %.1f 秒，%.2f MB/s", elapsed, speed / 1e6)
                                : "手表已校验通过，但时钟变化使本次计时无效")
            } catch { self.show(error.localizedDescription) }
        }
    }
    func session(_ session: WCSession, didReceive file: WCSessionFile) {
        guard file.metadata?["type"] as? String == "export",
              let name = file.metadata?["name"] as? String, TransferSpec.safeName(name),
              name.hasSuffix(".sha256") || name.hasSuffix(".jsonl") || name.hasSuffix(".json") else { return }
        do {
            let dest = try TransferSpec.directory(exportDir)
            let staging = dest.appendingPathComponent("." + UUID().uuidString)
            try fm.moveItem(at: file.fileURL, to: staging)
            try TransferSpec.publish(staging, as: dest.appendingPathComponent(name))
            work.async { self.refreshExports() }
        } catch { show("保存导出文件失败。\(error.localizedDescription)") }
    }
}
