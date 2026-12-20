import Foundation

struct Health: Decodable {
    struct Today: Decodable { let sent: Int; let dup: Int; let filtered: Int }
    let ok: Bool
    let uptime: Double
    let dedup_mode: String
    let today: Today
}

enum APIError: LocalizedError {
    case server(String)
    var errorDescription: String? { if case .server(let m) = self { return m }; return nil }
}

/// The aggregator's HTTP API (same one the admin page uses).
enum API {
    private static let session: URLSession = {
        let c = URLSessionConfiguration.ephemeral
        c.timeoutIntervalForRequest = 10
        return URLSession(configuration: c)
    }()

    static func request(_ path: String, body: [String: Any]? = nil) async throws -> Data {
        var req = URLRequest(url: URL(string: Settings.serverURL.absoluteString + path)!)
        req.setValue(Settings.token, forHTTPHeaderField: "X-Token")
        if let body {
            req.httpMethod = "POST"
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = try JSONSerialization.data(withJSONObject: body)
        }
        let (data, resp) = try await session.data(for: req)
        if let http = resp as? HTTPURLResponse, http.statusCode >= 400 {
            let msg = (try? JSONSerialization.jsonObject(with: data) as? [String: Any])?["error"] as? String
            throw APIError.server(msg ?? "HTTP \(http.statusCode)")
        }
        return data
    }

    static func health() async throws -> Health {
        // "Today" starts at this Mac's midnight, not the server's.
        try JSONDecoder().decode(Health.self, from: try await request("/health?tz=\(-TimeZone.current.secondsFromGMT() / 60)"))
    }

    static func setDedup(_ mode: String) async throws {
        _ = try await request("/dedup", body: ["mode": mode])
    }

    static func restart() async throws {
        _ = try await request("/restart", body: [:])
    }
}
