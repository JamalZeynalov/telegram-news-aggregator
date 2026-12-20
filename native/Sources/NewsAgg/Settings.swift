import Foundation

/// Where the aggregator lives and the token for its API. Stored in UserDefaults.
enum Settings {
    private static let d = UserDefaults.standard
    /// The repo the app was built from (build.sh writes it into Info.plist).
    static let localTokenFile = ((Bundle.main.object(forInfoDictionaryKey: "NewsAggRepo") as? String) ?? "")
        + "/.api_token"

    /// SSH host (an alias from ~/.ssh/config or user@address). When set, the app reaches
    /// the API through an SSH tunnel and the server never exposes it to the network.
    static var sshHost: String {
        get { d.string(forKey: "sshHost") ?? "" }
        set { d.set(newValue.trimmingCharacters(in: .whitespacesAndNewlines), forKey: "sshHost") }
    }

    /// Address used when there is no tunnel (the aggregator runs on this Mac).
    static var directURL: URL {
        get { URL(string: d.string(forKey: "serverURL") ?? "") ?? URL(string: "http://127.0.0.1:8765")! }
        set { d.set(newValue.absoluteString.trimmingCharacters(in: CharacterSet(charactersIn: "/")), forKey: "serverURL") }
    }

    /// Where requests actually go.
    static var serverURL: URL {
        sshHost.isEmpty ? directURL : URL(string: "http://127.0.0.1:\(Tunnel.localPort)")!
    }

    /// The app's and the admin page's language. macOS also gets it as the app's own
    /// AppleLanguages: the app's name next to the Apple menu and system dialogs follow it
    /// from the next launch.
    static var language: Language {
        get { Language(rawValue: d.string(forKey: "language") ?? "") ?? .uk }
        set {
            d.set(newValue.rawValue, forKey: "language")
            d.set([newValue.rawValue], forKey: "AppleLanguages")
        }
    }

    /// The admin page's colors.
    static var theme: Theme {
        get { Theme(rawValue: d.string(forKey: "theme") ?? "") ?? .navy }
        set { d.set(newValue.rawValue, forKey: "theme") }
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
