import Foundation
import CryptoKit

/// Serializes append operations. A snapshot never changes after it is handed to WCSession.
final class ProbeLog: @unchecked Sendable {
    static let shared = ProbeLog()
    private let queue = DispatchQueue(label: "AWAI.probe")
    private let root = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
    private var current = ""
    private var sequence = 0
    private var lastError: Error?
    private var live: URL { root.appendingPathComponent(current + ".jsonl") }

    private init() {
        current = UserDefaults.standard.string(forKey: "run") ?? UUID().uuidString
        UserDefaults.standard.set(current, forKey: "run")
        if let data = try? Data(contentsOf: live) {
            let lines = data.split(separator: 10)
            sequence = lines.count
            var unfinished = Set<String>()
            for line in lines {
                guard let row = try? JSONSerialization.jsonObject(with: Data(line)) as? [String:Any],
                      let item = row["item_id"] as? String, let status = row["status"] as? String else { continue }
                if status == "started" { unfinished.insert(item) }
                if ["failed","completed","cancelled","interrupted_unexplained"].contains(status) {
                    unfinished.remove(item)
                }
            }
            for item in unfinished.sorted() where !["P6","P7"].contains(item) {
                append(item, "interrupted_unexplained", ["reason":"app restarted"])
            }
        }
    }

    var runID: String { queue.sync { current } }
    func newRun() {
        queue.sync {
            current = UUID().uuidString
            UserDefaults.standard.set(current, forKey: "run")
            sequence = 0
            lastError = nil
        }
    }

    func write(item: String, status: String, details: [String:Any] = [:]) {
        queue.sync { append(item, status, details) }
    }

    private func append(_ item: String, _ status: String, _ details: [String:Any]) {
        let row: [String:Any] = ["run_id":current, "seq":sequence+1, "item_id":item,
            "status":status, "details":details, "utc":ISO8601DateFormatter().string(from: Date()),
            "uptime":ProcessInfo.processInfo.systemUptime,
            "build":Bundle.main.object(forInfoDictionaryKey:"AWAIRevision") as? String ?? "local"]
        do {
            var line = try JSONSerialization.data(withJSONObject:row, options:[.sortedKeys])
            line.append(10)
            if !FileManager.default.fileExists(atPath: live.path) { try Data().write(to:live, options:.atomic) }
            let f = try FileHandle(forWritingTo:live)
            defer { try? f.close() }
            try f.seekToEnd()
            try f.write(contentsOf:line)
            try f.synchronize()
            sequence += 1
        } catch { lastError = error }
    }

    func export() throws -> [URL] {
        try queue.sync {
            if let err = lastError { throw err }
            let base = root.appendingPathComponent("Exports", isDirectory:true)
            try FileManager.default.createDirectory(at:base, withIntermediateDirectories:true)
            let path = base.appendingPathComponent("\(current)_\(sequence).jsonl")
            let checksum = path.deletingPathExtension().appendingPathExtension("sha256")
            let bytes = try Data(contentsOf:live)
            let hash = SHA256.hash(data:bytes).map { String(format:"%02x",$0) }.joined()
            if !FileManager.default.fileExists(atPath:path.path) {
                try bytes.write(to:path, options:.atomic)
            }
            try "\(hash)  \(path.lastPathComponent)\n".write(to:checksum, atomically:true, encoding:.utf8)
            return [path, checksum]
        }
    }
}
