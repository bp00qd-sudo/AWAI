import Foundation
import SwiftUI

struct TransferView: View {
    private struct Preset: Decodable {
        let name, sha256: String
    }
    private static let presets: [Preset] = {
        guard let url = Bundle.main.url(forResource:"manifest", withExtension:"json"),
              let bytes = try? Data(contentsOf:url),
              let items = try? JSONDecoder().decode([Preset].self, from:bytes) else { return [] }
        return items.filter { TransferSpec.validDigest($0.sha256) }
    }()
    @ObservedObject private var transfer = WatchTransfer.shared
    @AppStorage("awai.lan.base") private var host = "http://192.168.1.2:8080"
    @AppStorage("awai.lan.digest") private var digest = TransferSpec.testDigest
    @AppStorage("awai.lan.mib") private var chunkMiB = 32
    var body: some View {
        List {
            Section("传输进度") {
                Text(transfer.status).font(.footnote)
                Text("P6 在手机发起。保持本页活跃以完成校验。").font(.caption2).foregroundStyle(.secondary)
            }
            Section("P7 · 局域网") {
                TextField("Windows 地址", text: $host)
                if !Self.presets.isEmpty {
                    NavigationLink("选择模型摘要") {
                        List(Self.presets, id:\.sha256) { item in
                            Button {
                                digest = item.sha256
                            } label: {
                                HStack {
                                    Text(item.name)
                                    if digest == item.sha256 { Image(systemName:"checkmark") }
                                }
                            }
                        }.navigationTitle("内置清单")
                    }
                    if let item = Self.presets.first(where: { $0.sha256 == digest }) {
                        Text(item.name).font(.caption2).foregroundStyle(.mint)
                    }
                }
                TextField("文件 SHA-256", text: $digest)
                Button("恢复测试文件摘要") { digest = TransferSpec.testDigest }
                Picker("每块 MiB", selection: $chunkMiB) {
                    Text("整文件").tag(0)
                    Text("32").tag(32)
                    Text("64").tag(64)
                }
                Button("校验清单并下载") {
                    transfer.requestLAN(host, digest: digest, mib: chunkMiB)
                }
                Button("继续未完成的下载") { transfer.resumeLAN() }
                Button("取消局域网下载", role: .destructive) { transfer.cancelLAN() }
                Text("仅在可信局域网使用。请从 Windows 单独核对文件摘要。").font(.caption2)
            }
        }
        .navigationTitle("文件传输")
    }
}

private final class NoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

extension WatchTransfer {
    private func endpoint(_ text: String) throws -> URL {
        let value = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let parts = URLComponents(string: value), ["http","https"].contains(parts.scheme ?? ""),
              let host = parts.host, let url = parts.url, parts.user == nil, parts.password == nil,
              parts.query == nil, parts.fragment == nil, ["","/"].contains(parts.path) else {
            throw TransferIssue("请填 http://局域网IP:端口")
        }
        let digits = host.components(separatedBy: ".")
        let bytes = digits.compactMap { UInt8($0) }
        guard bytes.count == 4, bytes.map({ String($0) }) == digits,
              bytes[0] == 10 || (bytes[0] == 172 && (16...31).contains(bytes[1]))
                 || (bytes[0] == 192 && bytes[1] == 168) else { throw TransferIssue("地址必须是局域网 IPv4") }
        return url
    }
    func requestLAN(_ host: String, digest: String, mib: Int) {
        let id = UUID()
        let start = Date(), uptime = TransferSpec.clock
        let expected = digest.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let details: [String:Any] = ["transfer_id":id.uuidString, "chunk_mib":mib,
                                    "start_at":start.timeIntervalSince1970, "discretionary":false]
        guard currentLAN == nil else { show("已有局域网下载，请选择继续或取消"); return }
        record("P7","started",details)
        show("正在读取清单")
        Task {
            do {
                guard TransferSpec.validDigest(expected), [0,32,64].contains(mib) else { throw TransferIssue("请填写完整 SHA-256") }
                let base = try endpoint(host)
                let manifest = base.appendingPathComponent("manifest.json")
                    .appending(queryItems: [URLQueryItem(name: "chunk_size", value: String(mib * TransferSpec.mib))])
                var request = URLRequest(url: manifest, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 15)
                request.allowsCellularAccess = false
                let (bytes, response) = try await URLSession.shared.bytes(for: request, delegate: NoRedirect())
                guard response.url == manifest, (response as? HTTPURLResponse)?.statusCode == 200 else {
                    throw TransferIssue("清单请求被拒绝")
                }
                var data = Data()
                for try await byte in bytes {
                    guard data.count < 65_536 else { throw TransferIssue("清单超过长度限制") }
                    data.append(byte)
                }
                let spec = try JSONDecoder().decode(TransferSpec.self, from: data)
                try spec.validate()
                guard spec.chunkSize == (mib == 0 ? spec.size : mib * TransferSpec.mib), spec.sha256 == expected else {
                    throw TransferIssue("清单与预期摘要或分块大小不符")
                }
                let job = Job(id:id, spec:spec, url:base.appendingPathComponent("file"),
                              start:start, uptime:uptime, retry:0)
                try io.sync {
                    guard self.isActive else { throw TransferIssue("请在前台发起下载") }
                    if let old = self.currentLAN, let prior = try? self.load(old) {
                        guard prior.url == job.url, prior.spec == spec else {
                            throw TransferIssue("先完成已排队的下载，或取消旧任务")
                        }
                        throw TransferIssue("此文件已在队列中，请选择继续下载")
                    }
                    try TransferSpec.requireSpace(spec.size * 2, in: TransferSpec.directory(self.inbox))
                    try self.save(job)
                    self.currentLAN = id
                    self.schedule(job)
                }
            } catch { failure("P7",error,details) }
        }
    }
    func resumeLAN() {
        io.async {
            guard let id = self.currentLAN else { self.show("没有未完成的下载"); return }
            do {
                var job = try self.load(id)
                job.retry += 1
                try self.save(job)
                self.record("P7","retry",job.details)
                self.schedule(job)
            } catch { self.failure("P7",error,["transfer_id":id.uuidString]) }
        }
    }
    private func schedule(_ job: Job) {
        guard let url = job.url else { return }
        background.getAllTasks { tasks in
            self.io.async {
                guard self.currentLAN == job.id, self.isActive else { self.show("回到前台后可继续下载"); return }
                let queued = Set(tasks.compactMap { $0.taskDescription })
                var added = 0
                for index in job.spec.chunks.indices {
                    let key = "\(job.id.uuidString)/\(index)"
                    guard !queued.contains(key),
                          !self.fm.fileExists(atPath:self.piece(job.id,index).path) else { continue }
                    var request = URLRequest(url:url,cachePolicy:.reloadIgnoringLocalCacheData)
                    if job.spec.chunkSize != job.spec.size {
                        request.setValue("bytes=" + job.spec.range(index),forHTTPHeaderField:"Range")
                    }
                    request.setValue("identity",forHTTPHeaderField:"Accept-Encoding")
                    let task = self.background.downloadTask(with:request)
                    task.taskDescription = key
                    task.resume()
                    added += 1
                }
                self.record("P7","queued",job.details.merging(["new_parts":added,
                    "queued_at":Date().timeIntervalSince1970]) { _,new in new })
                self.checkIfReady(job)
            }
        }
    }
    private func identity(_ task: URLSessionTask) -> (UUID, Int)? {
        guard let key = task.taskDescription else { return nil }
        let parts = key.split(separator:"/")
        guard parts.count == 2, let id = UUID(uuidString:String(parts[0])), let i = Int(parts[1]) else { return nil }
        return (id,i)
    }
    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask,
                    didFinishDownloadingTo location: URL) {
        guard let (id,i) = identity(downloadTask) else { return }
        io.sync {
            guard currentLAN == id else { return }
            do {
                let job = try load(id)
                guard job.spec.chunks.indices.contains(i), let response = downloadTask.response as? HTTPURLResponse,
                      response.url == job.url else { throw TransferIssue("下载地址变化") }
                let whole = job.spec.chunkSize == job.spec.size
                let validRange = response.statusCode == 206 &&
                    response.value(forHTTPHeaderField:"Content-Range") == "bytes \(job.spec.range(i))/\(job.spec.size)"
                if !(whole && response.statusCode == 200) && !validRange {
                    throw TransferIssue("请检查 HTTP 响应及 Content-Range")
                }
                try receive(location,job:job,index:i)
            } catch { failure("P7",error,["transfer_id":id.uuidString,"index":i]) }
        }
    }
    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        guard let error, let (id,i) = identity(task), currentLAN == id else { return }
        failure("P7",error,["transfer_id":id.uuidString,"index":i])
    }
    func urlSession(_ session: URLSession, task: URLSessionTask, didFinishCollecting metrics: URLSessionTaskMetrics) {
        guard let (id,i) = identity(task) else { return }
        var data: [String:Any] = ["transfer_id":id.uuidString,"index":i,"task_s":metrics.taskInterval.duration]
        if let first = metrics.transactionMetrics.first?.fetchStartDate {
            data["fetch_at"] = first.timeIntervalSince1970
            data["observed_wait_s"] = first.timeIntervalSince(metrics.taskInterval.start)
        }
        record("P7","metrics",data)
    }
    func urlSessionDidFinishEvents(forBackgroundURLSession session: URLSession) {
        io.async { self.urlEventsDone = true }
    }
    func handleBackgroundURLSession() async {
        start()
        for _ in 0..<35 {
            if Task.isCancelled { return }
            let done = await withCheckedContinuation { (done: CheckedContinuation<Bool,Never>) in
                io.async {
                    _ = self.background
                    done.resume(returning:self.urlEventsDone)
                    self.urlEventsDone = false
                }
            }
            if done { return }
            try? await Task.sleep(nanoseconds:80_000_000)
        }
    }
}
