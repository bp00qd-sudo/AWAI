import Foundation
import CryptoKit
import Darwin

struct TransferIssue: LocalizedError {
    let message: String
    init(_ message: String) { self.message = message }
    var errorDescription: String? { message }
}

/// The wire format also describes the byte ranges served by the Windows helper.
struct TransferSpec: Codable, Equatable {
    let name: String
    let size: Int
    let sha256: String
    let chunkSize: Int
    let chunks: [String]
    enum CodingKeys: String, CodingKey {
        case name, size, sha256, chunks
        case chunkSize = "chunk_size"
    }

    static let testName = "awai-test.bin"
    static let testBytes = 50_000_000
    static let testDigest = "e4e994ed9ecbe5c437b8fa413c8c43da14a4495f5a231856cf6b37a4c32f660b"
    static let mib = 1_048_576
    static let fileManager = FileManager.default
    /// CLOCK_MONOTONIC on Darwin includes device sleep, unlike systemUptime.
    static var clock: Double { Double(clock_gettime_nsec_np(CLOCK_MONOTONIC)) / 1e9 }
    static func hex(_ hash: SHA256.Digest) -> String {
        hash.map { String(format: "%02x", $0) }.joined()
    }
    static func validDigest(_ text: String) -> Bool {
        text.utf8.count == 64 && text.utf8.allSatisfy { (48...57).contains($0) || (97...102).contains($0) }
    }
    static func safeName(_ text: String) -> Bool {
        !text.isEmpty && text.utf8.count <= 200 && !text.hasPrefix(".")
            && !text.contains("/") && !text.contains("\\") && !text.contains(":")
            && text.rangeOfCharacter(from: .controlCharacters) == nil
    }
    func validate() throws {
        guard Self.safeName(name), size > 0, size <= 4_096 * Self.mib,
            (chunkSize == size || [32, 64].contains(where: { $0 * Self.mib == chunkSize })),
              Self.validDigest(sha256), chunks.count == (size - 1) / chunkSize + 1,
              chunks.allSatisfy(Self.validDigest) else { throw TransferIssue("文件清单无效") }
        if name == Self.testName && (size != Self.testBytes || sha256 != Self.testDigest) {
            throw TransferIssue("测试文件与约定内容不符")
        }
    }
    func length(_ index: Int) -> Int { min(chunkSize, size - index * chunkSize) }
    func range(_ index: Int) -> String {
        let start = index * chunkSize
        return "\(start)-\(start + length(index) - 1)"
    }
    static func directory(_ url: URL) throws -> URL {
        try fileManager.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }
    static func requireSpace(_ size: Int, in directory: URL) throws {
        let attrs = try fileManager.attributesOfFileSystem(forPath: directory.path)
        guard let free = (attrs[.systemFreeSize] as? NSNumber)?.int64Value,
              free >= Int64(size) else { throw TransferIssue("存储空间不足，需至少 \(size / mib + 1) MiB") }
    }
    static func byteCount(_ url: URL) throws -> Int {
        guard let count = try url.resourceValues(forKeys: [.fileSizeKey]).fileSize else {
            throw TransferIssue("无法确定文件长度")
        }
        return count
    }
    static func createFile(_ url: URL) throws -> FileHandle {
        guard !fileManager.fileExists(atPath: url.path),
              fileManager.createFile(atPath: url.path, contents: nil) else {
            throw TransferIssue("无法创建 \(url.lastPathComponent)")
        }
        return try FileHandle(forWritingTo: url)
    }
    /// Keep temporary allocations bounded even when processing a multi-hundred-MB GGUF.
    static func stream(_ input: FileHandle, bytes: Int, consume: (Data) throws -> Void) throws {
        var left = bytes
        while left > 0 {
            try autoreleasepool {
                guard let data = try input.read(upToCount: min(left, 256 * 1024)), !data.isEmpty else {
                    throw TransferIssue("文件提前结束")
                }
                try consume(data)
                left -= data.count
            }
        }
    }
    static func publish(_ staged: URL, as target: URL) throws {
        if fileManager.fileExists(atPath: target.path) {
            _ = try fileManager.replaceItemAt(target, withItemAt: staged)
        } else {
            try fileManager.moveItem(at: staged, to: target)
        }
    }
}

struct PhoneTransfer: Codable {
    let id: UUID
    let spec: TransferSpec
    let start: Date
    let uptime: Double
}
