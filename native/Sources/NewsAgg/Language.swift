import Foundation

/// The app speaks Ukrainian or English, the same language as the admin page:
/// switching it in either place switches both.
enum Language: String, CaseIterable {
    case uk, en

    var title: String { self == .uk ? "Українська" : "English" }
}

/// t("Відкрити адмінку", "Open admin"): the text in the chosen language.
func t(_ uk: String, _ en: String) -> String { Settings.language == .en ? en : uk }
