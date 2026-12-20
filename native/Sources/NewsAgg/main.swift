import AppKit
import ServiceManagement
import UserNotifications

/// Menu-bar-only app (LSUIElement): status icon, quick actions, and the admin window.
final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate {
    private var item: NSStatusItem!
    private let menu = NSMenu()
    private let admin = AdminWindow()
    private let tunnel = Tunnel()
    private var health: Health?
    private var lastError: String?
    private var downSince: Date?
    private var notifiedDown = false
    private var timer: Timer?

    func applicationDidFinishLaunching(_ note: Notification) {
        NSApp.mainMenu = Self.editMenu()  // Cmd+C / Cmd+V / Cmd+A in the admin page
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        menu.delegate = self
        // The click opens the menu itself (see showMenu), not through item.menu, so the app can
        // step back to menu-bar-only first and the menu shows over a full-screen app.
        item.button?.target = self
        item.button?.action = #selector(showMenu(_:))
        item.button?.sendAction(on: [.leftMouseDown, .rightMouseDown])
        setIcon(ok: nil)
        admin.onLanguage = { [weak self] _ in self?.languageChanged() }
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert]) { _, _ in }
        tunnel.start()
        // After sleep the old TCP connection is dead: reconnect right away instead of waiting for keepalive.
        NSWorkspace.shared.notificationCenter.addObserver(forName: NSWorkspace.didWakeNotification, object: nil, queue: .main) { [weak self] _ in
            self?.tunnel.restart()
            DispatchQueue.main.asyncAfter(deadline: .now() + 4) { self?.poll() }
        }
        timer = Timer.scheduledTimer(withTimeInterval: 20, repeats: true) { [weak self] _ in self?.poll() }
        DispatchQueue.main.asyncAfter(deadline: .now() + 3) { [weak self] in self?.poll() }
    }

    // Dock icon click while the admin window is hidden or minimized.
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        admin.show()
        return true
    }

    func applicationWillTerminate(_ note: Notification) {
        tunnel.stop()
    }

    // MARK: status

    private func poll() {
        Task { @MainActor in
            do {
                health = try await API.health()
                lastError = nil
                downSince = nil
                notifiedDown = false
            } catch {
                health = nil
                lastError = tunnel.lastError ?? error.localizedDescription
                if !Settings.sshHost.isEmpty && !tunnel.isRunning { tunnel.start() }
                if downSince == nil { downSince = Date() }
                if let since = downSince, Date().timeIntervalSince(since) > 300, !notifiedDown {
                    notifiedDown = true
                    notify(t("Агрегатор недоступний понад 5 хвилин", "The aggregator has been unreachable for over 5 minutes"))
                }
            }
            setIcon(ok: health?.ok)
        }
    }

    private func setIcon(ok: Bool?) {
        let name = ok == false || (ok == nil && lastError != nil) ? "exclamationmark.triangle" : "newspaper"
        let image = NSImage(systemSymbolName: name, accessibilityDescription: t("Агрегатор новин", "News aggregator"))
        image?.isTemplate = true
        item.button?.image = image
        item.button?.toolTip = ok == true ? t("Агрегатор працює", "The aggregator is running")
                                          : t("Агрегатор недоступний", "The aggregator is unreachable")
    }

    private func notify(_ text: String) {
        let content = UNMutableNotificationContent()
        content.title = t("Агрегатор новин", "News aggregator")
        content.body = text
        UNUserNotificationCenter.current().add(
            UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil))
    }

    // MARK: menu (rebuilt every time it opens)

    func menuNeedsUpdate(_ menu: NSMenu) {
        menu.removeAllItems()
        if let h = health {
            menu.addItem(disabled(t("● Працює · ", "● Running · ") + Self.duration(h.uptime)))
            menu.addItem(disabled(t("Сьогодні: \(h.today.sent) переслано · \(h.today.dup) дублів · \(h.today.filtered) відфільтровано",
                                    "Today: \(h.today.sent) forwarded · \(h.today.dup) duplicates · \(h.today.filtered) filtered")))
        } else {
            menu.addItem(disabled(t("○ Недоступний", "○ Unreachable")))
            if let e = lastError { menu.addItem(disabled(e)) }
        }
        menu.addItem(.separator())

        let dedup = NSMenuItem(title: t("Дублікати", "Duplicates"), action: nil, keyEquivalent: "")
        let sub = NSMenu()
        for (mode, title) in [("off", t("Вимк", "Off")), ("shadow", t("Тест: позначати", "Test: flag")),
                              ("on", t("Увімк: ховати", "On: hide"))] {
            let mi = NSMenuItem(title: title, action: #selector(setDedup(_:)), keyEquivalent: "")
            mi.target = self
            mi.representedObject = mode
            mi.state = health?.dedup_mode == mode ? .on : .off
            mi.isEnabled = health != nil
            sub.addItem(mi)
        }
        dedup.submenu = sub
        menu.addItem(dedup)

        menu.addItem(action(t("Відкрити адмінку", "Open admin"), #selector(openAdmin), key: "o"))
        menu.addItem(action(t("Перезапустити агрегатор", "Restart the aggregator"), #selector(restart), key: "r"))
        menu.addItem(.separator())
        menu.addItem(action(t("Сервер і токен…", "Server and token…"), #selector(editSettings), key: ","))
        let language = NSMenuItem(title: t("Мова", "Language"), action: nil, keyEquivalent: "")
        let languages = NSMenu()
        for lang in Language.allCases {
            let mi = action(lang.title, #selector(chooseLanguage(_:)), key: "")
            mi.representedObject = lang.rawValue
            mi.state = Settings.language == lang ? .on : .off
            languages.addItem(mi)
        }
        language.submenu = languages
        menu.addItem(language)
        let theme = NSMenuItem(title: t("Тема", "Theme"), action: nil, keyEquivalent: "")
        let themes = NSMenu()
        for th in Theme.allCases {
            let mi = action(th.title, #selector(chooseTheme(_:)), key: "")
            mi.representedObject = th.rawValue
            mi.state = Settings.theme == th ? .on : .off
            themes.addItem(mi)
        }
        theme.submenu = themes
        menu.addItem(theme)
        let login = action(t("Запускати при вході", "Open at login"), #selector(toggleLogin), key: "")
        login.state = SMAppService.mainApp.status == .enabled ? .on : .off
        menu.addItem(login)
        menu.addItem(action(t("Перезапустити застосунок", "Restart the app"), #selector(relaunch), key: "R"))
        menu.addItem(action(t("Вийти", "Quit"), #selector(quit), key: "q"))
        poll()
    }

    private func disabled(_ title: String) -> NSMenuItem {
        let mi = NSMenuItem(title: title, action: nil, keyEquivalent: "")
        mi.isEnabled = false
        return mi
    }

    private func action(_ title: String, _ sel: Selector, key: String) -> NSMenuItem {
        let mi = NSMenuItem(title: title, action: sel, keyEquivalent: key)
        mi.target = self
        return mi
    }

    private static func duration(_ s: Double) -> String {
        let m = Int(s / 60)
        if m < 1 { return t("щойно запущено", "just started") }
        if m < 60 { return "\(m) " + t("хв", "min") }
        if m < 60 * 48 { return "\(m / 60) " + t("год", "h") }
        return "\(m / 1440) " + t("дн", "d")
    }

    // MARK: actions

    @objc private func showMenu(_ sender: NSStatusBarButton) {
        // While the admin window is open the app is a regular one, and a regular app that is not
        // in front shows its menu on its own Space. A menu-bar-only app shows it where the click was.
        let away = NSApp.activationPolicy() == .regular && !NSApp.isActive
        if away { NSApp.setActivationPolicy(.accessory) }
        sender.highlight(true)
        menu.popUp(positioning: nil, at: NSPoint(x: 0, y: sender.bounds.maxY + 5), in: sender)
        sender.highlight(false)
        if away { NSApp.setActivationPolicy(.regular) }
    }

    @objc private func openAdmin() { admin.show() }

    @objc private func chooseLanguage(_ sender: NSMenuItem) {
        guard let raw = sender.representedObject as? String, let lang = Language(rawValue: raw),
              lang != Settings.language else { return }
        Settings.language = lang
        admin.languageChanged()
        languageChanged()
    }

    @objc private func chooseTheme(_ sender: NSMenuItem) {
        guard let raw = sender.representedObject as? String, let theme = Theme(rawValue: raw),
              theme != Settings.theme else { return }
        Settings.theme = theme
        admin.themeChanged()
    }

    /// Everything the app shows that is not rebuilt on its own (the status menu is, every time it opens).
    private func languageChanged() {
        NSApp.mainMenu = Self.editMenu()
        setIcon(ok: health?.ok)
    }

    @objc private func setDedup(_ sender: NSMenuItem) {
        guard let mode = sender.representedObject as? String else { return }
        Task { @MainActor in
            do { try await API.setDedup(mode); poll() } catch { alert(t("Не вдалося", "Failed"), error.localizedDescription) }
        }
    }

    @objc private func restart() {
        Task { @MainActor in
            try? await API.restart()
            health = nil
            setIcon(ok: nil)
            notify(t("Перезапускаю агрегатор…", "Restarting the aggregator…"))
            try? await Task.sleep(nanoseconds: 8_000_000_000)
            poll()
        }
    }

    @objc private func editSettings() {
        NSApp.activate(ignoringOtherApps: true)
        let a = NSAlert()
        a.messageText = t("Сервер агрегатора", "Aggregator server")
        a.informativeText = t(
            "SSH-хост сервера (псевдонім з ~/.ssh/config або ubuntu@адреса): застосунок сам тримає тунель. Порожньо: агрегатор на цьому Маку, тоді потрібна адреса API. Токен з файлу .api_token.",
            "The server's SSH host (an alias from ~/.ssh/config or ubuntu@address): the app keeps the tunnel itself. Empty: the aggregator runs on this Mac and needs the API address. The token is in the .api_token file.")
        let host = NSTextField(string: Settings.sshHost)
        let url = NSTextField(string: Settings.directURL.absoluteString)
        let token = NSSecureTextField(string: Settings.token)
        host.placeholderString = t("SSH-хост, напр. newsagg", "SSH host, e.g. newsagg")
        url.placeholderString = t("без SSH: http://127.0.0.1:8765", "without SSH: http://127.0.0.1:8765")
        token.placeholderString = t("токен", "token")
        let stack = NSStackView(views: [host, url, token])
        stack.orientation = .vertical
        stack.frame = NSRect(x: 0, y: 0, width: 360, height: 84)
        for f in [host, url, token] { f.frame.size.width = 360 }
        a.accessoryView = stack
        a.addButton(withTitle: t("Зберегти", "Save"))
        a.addButton(withTitle: t("Скасувати", "Cancel"))
        guard a.runModal() == .alertFirstButtonReturn,
              let u = URL(string: url.stringValue.trimmingCharacters(in: .whitespaces)), u.scheme != nil else { return }
        Settings.directURL = u
        Settings.sshHost = host.stringValue
        Settings.token = token.stringValue
        if Settings.sshHost.isEmpty { tunnel.stop() } else { tunnel.restart() }
        DispatchQueue.main.asyncAfter(deadline: .now() + 3) { [weak self] in
            self?.admin.reload()
            self?.poll()
        }
    }

    @objc private func toggleLogin() {
        do {
            if SMAppService.mainApp.status == .enabled { try SMAppService.mainApp.unregister() }
            else { try SMAppService.mainApp.register() }
        } catch { alert(t("Не вдалося змінити автозапуск", "Couldn't change opening at login"), error.localizedDescription) }
    }

    @objc private func quit() { NSApp.terminate(nil) }

    /// Quit and start again: a helper waits for this process to exit, then reopens the bundle.
    @objc private func relaunch() {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/sh")
        p.arguments = ["-c", "while kill -0 \(ProcessInfo.processInfo.processIdentifier) 2>/dev/null; do sleep 0.2; done; /usr/bin/open \"$0\"",
                       Bundle.main.bundlePath]
        try? p.run()
        NSApp.terminate(nil)
    }

    private func alert(_ title: String, _ text: String) {
        NSApp.activate(ignoringOtherApps: true)
        let a = NSAlert()
        a.messageText = title
        a.informativeText = text
        a.runModal()
    }

    private static func editMenu() -> NSMenu {
        let main = NSMenu()
        let appItem = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: t("Закрити вікно", "Close window"), action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        appMenu.addItem(withTitle: t("Вийти", "Quit"), action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu
        main.addItem(appItem)
        let editItem = NSMenuItem()
        let edit = NSMenu(title: t("Редагування", "Edit"))
        edit.addItem(withTitle: t("Скасувати", "Undo"), action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: t("Повторити", "Redo"), action: Selector(("redo:")), keyEquivalent: "Z")
        edit.addItem(withTitle: t("Вирізати", "Cut"), action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: t("Копіювати", "Copy"), action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: t("Вставити", "Paste"), action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: t("Вибрати все", "Select All"), action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = edit
        main.addItem(editItem)
        return main
    }
}

Settings.language = Settings.language  // before AppKit reads the bundle: its name in this language
let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
