import AppKit

/// The admin page's colors, chosen in the app's menu or in the page's header: switching it
/// in either place switches both. The colors themselves live in app/index.html.
enum Theme: String, CaseIterable {
    case navy, black, warm, graphite, charcoal

    var title: String {
        switch self {
        case .navy: return t("Синя", "Navy")
        case .black: return t("Чорна", "Black")
        case .warm: return t("Тепла сіра", "Warm gray")
        case .graphite: return t("Графітова", "Graphite")
        case .charcoal: return t("Вугільна", "Charcoal")
        }
    }

    /// Background, text and secondary text, as in the page: for the window behind it and the offline screen.
    var colors: (bg: String, ink: String, mute: String) {
        switch self {
        case .navy: return ("#0b1433", "#eef1ff", "#9aa6d6")
        case .black: return ("#000000", "#f5f5f5", "#9b9b9b")
        case .warm: return ("#262624", "#faf9f5", "#a8a69c")
        case .graphite: return ("#1e1f22", "#dfe1e5", "#a9acb3")
        case .charcoal: return ("#2b2b2b", "#d4d4d4", "#adadad")
        }
    }

    var background: NSColor {
        let v = Int(colors.bg.dropFirst(), radix: 16) ?? 0
        return NSColor(red: CGFloat(v >> 16 & 255) / 255, green: CGFloat(v >> 8 & 255) / 255,
                       blue: CGFloat(v & 255) / 255, alpha: 1)
    }
}
