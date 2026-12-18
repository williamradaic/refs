import Foundation

/// JSON as the engine sends it: dictionaries and arrays of plain values.
typealias JSONDict = [String: Any]

/// An answer to a request that changes something. Like the page's `post`, it
/// carries the JSON whether or not the request worked; `detail` is the engine's
/// reason when it did not.
struct Reply {
    let json: JSONDict
    let status: Int
    var ok: Bool { (200..<300).contains(status) }
    var detail: String? {
        if let text = json["detail"] as? String { return text }
        return ok ? nil : "that did not work"
    }
    subscript(key: String) -> Any? { json[key] }
}

struct EngineError: LocalizedError {
    let message: String
    var errorDescription: String? { message }
}

/// The refs engine: the Python service that owns the library (src/refs). The
/// app is a front end on its JSON API, the same one the web page uses, so the
/// command line, the agent skill, the folder watcher and this app always agree.
final class Engine {
    static let shared = Engine()

    /// Where the engine answers. The login service listens on 8377;
    /// REFS_URL (or the `engineURL` default) points the app at another one,
    /// such as a sandbox library while developing.
    private(set) var base: URL
    private let session: URLSession
    private var child: Process?          // an engine this app started itself

    private init() {
        let fromEnv = ProcessInfo.processInfo.environment["REFS_URL"]
        let saved = UserDefaults.standard.string(forKey: "engineURL")
        base = URL(string: fromEnv ?? saved ?? "http://127.0.0.1:8377")!
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 120
        config.httpMaximumConnectionsPerHost = 8
        config.requestCachePolicy = .reloadIgnoringLocalCacheData
        session = URLSession(configuration: config)
    }

    /// The same engine under the name its own page uses (refs.localhost), for
    /// the screens that are still shown as the web page.
    var pageBase: URL {
        var parts = URLComponents(url: base, resolvingAgainstBaseURL: false)!
        if parts.host == "127.0.0.1" || parts.host == "localhost" { parts.host = "refs.localhost" }
        return parts.url!
    }

    private func url(_ path: String, _ query: [String: String]) -> URL {
        var parts = URLComponents(url: base.appendingPathComponent(path), resolvingAgainstBaseURL: false)!
        if !query.isEmpty {
            // A plus sign means a space to the engine's query parser: encode it.
            var allowed = CharacterSet.urlQueryAllowed
            allowed.remove(charactersIn: "+&=?#")
            parts.percentEncodedQuery = query.map { key, value in
                "\(key)=\(value.addingPercentEncoding(withAllowedCharacters: allowed) ?? "")"
            }.joined(separator: "&")
        }
        return parts.url!
    }

    func get(_ path: String, _ query: [String: String] = [:]) async throws -> JSONDict {
        let (data, _) = try await session.data(from: url(path, query))
        return (try JSONSerialization.jsonObject(with: data) as? JSONDict) ?? [:]
    }

    /// A search, decoded into typed rows off the main thread. `digest` tells one
    /// answer from another without comparing them field by field; pass the
    /// digest of the answer already shown as `unless` to get `nil` rows back
    /// when nothing changed (then nothing is decoded at all).
    func search(_ query: [String: String], unless shown: Int? = nil) async throws -> (answer: SearchAnswer?, digest: Int) {
        let (data, _) = try await session.data(from: url("api/search", query))
        return try await Task.detached(priority: .userInitiated) {
            let digest = data.hashValue
            if digest == shown { return (nil, digest) }
            return (try JSONDecoder().decode(SearchAnswer.self, from: data), digest)
        }.value
    }

    @discardableResult
    func post(_ path: String, _ body: JSONDict = [:]) async -> Reply {
        var request = URLRequest(url: url(path, [:]))
        request.httpMethod = "POST"
        request.timeoutInterval = 900            // a batch preview or a folder dialog can take minutes to answer
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("1", forHTTPHeaderField: "X-Refs")      // what the engine checks before changing anything
        request.httpBody = try? JSONSerialization.data(withJSONObject: body)
        return await send(request)
    }

    /// A PDF dropped on the window: saved into the library folder and added.
    func upload(pdf: Data, name: String, into collection: String?) async -> Reply {
        var query = ["name": name]
        if let collection { query["to"] = collection }
        var request = URLRequest(url: url("api/upload", query))
        request.httpMethod = "POST"
        request.setValue("application/pdf", forHTTPHeaderField: "Content-Type")
        request.setValue("1", forHTTPHeaderField: "X-Refs")
        request.httpBody = pdf
        return await send(request)
    }

    private func send(_ request: URLRequest) async -> Reply {
        do {
            let (data, response) = try await session.data(for: request)
            let status = (response as? HTTPURLResponse)?.statusCode ?? 0
            let json = (try? JSONSerialization.jsonObject(with: data) as? JSONDict) ?? [:]
            return Reply(json: json, status: status)
        } catch {
            return Reply(json: ["detail": "refs does not answer (\(error.localizedDescription))"], status: 0)
        }
    }

    /// The bytes of one PDF the index knows (the fallback when its file cannot be opened directly).
    func file(_ path: String) async throws -> Data {
        try await session.data(from: url("file", ["path": path])).0
    }

    // --- is it there? ----------------------------------------------------------

    func answers() async -> Bool {
        var request = URLRequest(url: url("api/changes", [:]))
        request.timeoutInterval = 1.5
        guard let (_, response) = try? await session.data(for: request) else { return false }
        return (response as? HTTPURLResponse)?.statusCode == 200
    }

    /// Make sure an engine answers: the login service normally does. If none
    /// does, start `refs serve` and keep it for as long as the app runs.
    func ensureRunning() async -> Bool {
        if await answers() { return true }
        guard child == nil, let refs = Self.findRefs() else { return false }
        let process = Process()
        process.executableURL = URL(fileURLWithPath: refs)
        process.arguments = ["serve", "--port", String(base.port ?? 8377)]
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        do { try process.run() } catch { return false }
        child = process
        for _ in 0..<60 {                               // the engine takes a moment to start
            try? await Task.sleep(nanoseconds: 250_000_000)
            if await answers() { return true }
            if !process.isRunning { break }
        }
        return false
    }

    func stopOwnEngine() {
        child?.terminate()
        child = nil
    }

    /// The `refs` command: where `uv tool install` puts it, or Homebrew's bin.
    private static func findRefs() -> String? {
        let home = NSHomeDirectory()
        return ["\(home)/.local/bin/refs", "/opt/homebrew/bin/refs", "/usr/local/bin/refs"]
            .first { FileManager.default.isExecutableFile(atPath: $0) }
    }
}
