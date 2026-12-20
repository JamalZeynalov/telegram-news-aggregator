import AppKit
import WebKit
import UniformTypeIdentifiers

/// The admin page, served by the aggregator, in a native window. The token is
/// injected as window.NEWSAGG before the page's script runs, and only into that page:
/// any other site opens in the browser.
final class AdminWindow: NSWindowController, WKNavigationDelegate, WKUIDelegate, NSWindowDelegate,
                         WKScriptMessageHandler {
    private var webView: WKWebView!
    /// The page switched the language (its UA/EN buttons).
    var onLanguage: ((Language) -> Void)?

    convenience init() {
        let window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1180, height: 760),
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered, defer: false)
        window.title = t("Агрегатор новин", "News aggregator")
        window.minSize = NSSize(width: 760, height: 480)
        window.isReleasedWhenClosed = false
        window.collectionBehavior = [.fullScreenPrimary, .managed]  // green button = full screen
        window.setFrameAutosaveName("AdminWindow")
        if window.frame.origin == .zero { window.center() }
        self.init(window: window)
        window.delegate = self
        build()
    }

    private func build() {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.userContentController.add(self, name: "newsagg")
        webView = WKWebView(frame: .zero, configuration: config)
        webView.navigationDelegate = self
        webView.uiDelegate = self
        webView.setValue(false, forKey: "drawsBackground")  // no white flash before the dark page paints
        window?.backgroundColor = Settings.theme.background
        window?.contentView = webView
        reload()
    }

    func reload() {
        injectSettings()
        webView.load(URLRequest(url: Settings.serverURL, cachePolicy: .reloadIgnoringLocalCacheData))
    }

    /// The token, the language and the theme, for the admin page only, before its script runs.
    private func injectSettings() {
        let controller = webView.configuration.userContentController
        controller.removeAllUserScripts()
        let token = Settings.token.replacingOccurrences(of: "\\", with: "").replacingOccurrences(of: "\"", with: "")
        let origin = Self.origin(Settings.serverURL)
        controller.addUserScript(WKUserScript(
            source: "if (location.origin === \"\(origin)\") window.NEWSAGG = {token: \"\(token)\", lang: \"\(Settings.language.rawValue)\", theme: \"\(Settings.theme.rawValue)\"};",
            injectionTime: .atDocumentStart, forMainFrameOnly: true))
    }

    /// The menu switched the language: the open page follows without reloading.
    func languageChanged() {
        injectSettings()
        window?.title = t("Агрегатор новин", "News aggregator")
        webView.evaluateJavaScript("typeof i18n !== 'undefined' && i18n.set('\(Settings.language.rawValue)')")
    }

    /// The menu switched the theme: the open page follows without reloading.
    func themeChanged() {
        injectSettings()
        window?.backgroundColor = Settings.theme.background
        webView.evaluateJavaScript("typeof setTheme === 'function' && setTheme('\(Settings.theme.rawValue)', true)")
    }

    // The page's UA/EN buttons and theme select: {lang: "uk" | "en"} or {theme: "navy" | …},
    // accepted from the admin page only.
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        let o = message.frameInfo.securityOrigin
        let from = "\(o.protocol)://\(o.host)" + (o.port == 0 ? "" : ":\(o.port)")
        guard message.frameInfo.isMainFrame, from == Self.origin(Settings.serverURL),
              let body = message.body as? [String: Any] else { return }
        if let raw = body["theme"] as? String, let theme = Theme(rawValue: raw), theme != Settings.theme {
            Settings.theme = theme
            injectSettings()
            window?.backgroundColor = theme.background
        }
        guard let raw = body["lang"] as? String, let lang = Language(rawValue: raw), lang != Settings.language else { return }
        Settings.language = lang
        injectSettings()
        window?.title = t("Агрегатор новин", "News aggregator")
        onLanguage?(lang)
    }

    private var offline = false
    private var retry: DispatchWorkItem?

    func show() {
        if offline { reload() }
        // A menu-bar-only app can't own a full-screen Space or show up in Cmd+Tab:
        // be a regular app (Dock icon) while the admin window is open.
        NSApp.setActivationPolicy(.regular)
        NSApp.activate(ignoringOtherApps: true)
        showWindow(nil)
        window?.makeKeyAndOrderFront(nil)
    }

    /// "http://127.0.0.1:18765": what JavaScript's location.origin says for the admin page.
    static func origin(_ url: URL) -> String {
        "\(url.scheme ?? "http")://\(url.host ?? "")" + (url.port.map { ":\($0)" } ?? "")
    }

    // Links to Telegram and elsewhere open in their own apps, never inside this window:
    // a click, a redirect or a script, whatever leads the window away from the admin page.
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if let url = action.request.url, action.targetFrame?.isMainFrame != false,
           !["about", "data", "blob"].contains(url.scheme ?? ""), Self.origin(url) != Self.origin(Settings.serverURL) {
            NSWorkspace.shared.open(url)
            return decisionHandler(.cancel)
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = action.request.url { NSWorkspace.shared.open(url) }
        return nil
    }

    // <input type="file">: the group picture upload.
    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = false
        panel.allowedContentTypes = [.image]
        guard let window else { return completionHandler(nil) }
        panel.beginSheetModal(for: window) { completionHandler($0 == .OK ? panel.urls : nil) }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) { showOffline(error) }
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        showOffline(error)
    }

    func windowWillClose(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        if let url = webView.url, Self.origin(url) == Self.origin(Settings.serverURL) { offline = false; retry?.cancel() }
    }

    private func showOffline(_ error: Error) {
        offline = true
        // Server restarting or tunnel reconnecting: try again on our own while the window is open.
        retry?.cancel()
        let item = DispatchWorkItem { [weak self] in
            guard let self, self.offline, self.window?.isVisible == true else { return }
            self.reload()
        }
        retry = item
        DispatchQueue.main.asyncAfter(deadline: .now() + 4, execute: item)
        let c = Settings.theme.colors
        let html = """
        <body style="background:\(c.bg);color:\(c.ink);font:15px -apple-system;display:grid;place-items:center;height:90vh;text-align:center">
        <div><h2>\(t("Агрегатор недоступний", "The aggregator is unreachable"))</h2><p style="color:\(c.mute)">\(Settings.serverURL.absoluteString)<br>
        \(t("Перевір, що сервер працює і є інтернет. Пробую знову кожні кілька секунд…",
             "Check that the server is running and you are online. Trying again every few seconds…"))</p>
        <p style="color:\(c.mute);font-size:12px">\(error.localizedDescription)</p></div></body>
        """
        webView.loadHTMLString(html, baseURL: nil)
    }
}
