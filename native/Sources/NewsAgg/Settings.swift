import Foundation

/// Where the aggregator lives and the token for its API. Stored in UserDefaults.
enum Settings {
    private static let d = UserDefaults.standard
    static let localTokenFile = NSString(string: "~/PycharmProjects/telegram-news-aggregator/.api_token")
        .expandingTildeInPath

    static var serverURL: URL {
        get { URL(string: d.string(forKey: "serverURL") ?? "") ?? URL(string: "http://127.0.0.1:8765")! }
        set { d.set(newValue.absoluteString.trimmingCharacters(in: CharacterSet(charactersIn: "/")), forKey: "serverURL") }
    }

    /// Saved token, or on first run the one the local aggregator wrote.
    static var token: String {
        get {
            if let t = d.string(forKey: "token"), !t.isEmpty { return t }
            return (try? String(contentsOfFile: localTokenFile, encoding: .utf8))?
                .trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        }
        set { d.set(newValue.trimmingCharacters(in: .whitespacesAndNewlines), forKey: "token") }
    }
}
