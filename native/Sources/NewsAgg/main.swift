import AppKit
import ServiceManagement
import UserNotifications

/// Menu-bar-only app (LSUIElement): status icon, quick actions, and the admin window.
final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate {
    private var item: NSStatusItem!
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
        let menu = NSMenu()
        menu.delegate = self
        item.menu = menu
        setIcon(ok: nil)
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
                    notify("Агрегатор недоступний понад 5 хвилин")
                }
            }
            setIcon(ok: health?.ok)
        }
    }

    private func setIcon(ok: Bool?) {
        let name = ok == false || (ok == nil && lastError != nil) ? "exclamationmark.triangle" : "newspaper"
        let image = NSImage(systemSymbolName: name, accessibilityDescription: "Агрегатор новин")
        image?.isTemplate = true
        item.button?.image = image
        item.button?.toolTip = ok == true ? "Агрегатор працює" : "Агрегатор недоступний"
    }

    private func notify(_ text: String) {
        let content = UNMutableNotificationContent()
        content.title = "Агрегатор новин"
        content.body = text
        UNUserNotificationCenter.current().add(
            UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil))
    }

    // MARK: menu (rebuilt every time it opens)

    func menuNeedsUpdate(_ menu: NSMenu) {
        menu.removeAllItems()
        if let h = health {
            menu.addItem(disabled("● Працює · \(Self.duration(h.uptime))"))
            menu.addItem(disabled("Сьогодні: \(h.today.sent) переслано · \(h.today.dup) дублів · \(h.today.filtered) відфільтровано"))
        } else {
            menu.addItem(disabled("○ Недоступний"))
            if let e = lastError { menu.addItem(disabled(e)) }
        }
        menu.addItem(.separator())

        let dedup = NSMenuItem(title: "Дублікати", action: nil, keyEquivalent: "")
        let sub = NSMenu()
        for (mode, title) in [("off", "Вимк"), ("shadow", "Тест: позначати"), ("on", "Увімк: ховати")] {
            let mi = NSMenuItem(title: title, action: #selector(setDedup(_:)), keyEquivalent: "")
            mi.target = self
            mi.representedObject = mode
            mi.state = health?.dedup_mode == mode ? .on : .off
            mi.isEnabled = health != nil
            sub.addItem(mi)
        }
        dedup.submenu = sub
        menu.addItem(dedup)

        menu.addItem(action("Відкрити адмінку", #selector(openAdmin), key: "o"))
        menu.addItem(action("Перезапустити агрегатор", #selector(restart), key: "r"))
        menu.addItem(.separator())
        menu.addItem(action("Сервер і токен…", #selector(editSettings), key: ","))
        let login = action("Запускати при вході", #selector(toggleLogin), key: "")
        login.state = SMAppService.mainApp.status == .enabled ? .on : .off
        menu.addItem(login)
        menu.addItem(action("Перезапустити застосунок", #selector(relaunch), key: "R"))
        menu.addItem(action("Вийти", #selector(quit), key: "q"))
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
        if m < 1 { return "щойно запущено" }
        if m < 60 { return "\(m) хв" }
        if m < 60 * 48 { return "\(m / 60) год" }
        return "\(m / 1440) дн"
    }

    // MARK: actions

    @objc private func openAdmin() { admin.show() }

    @objc private func setDedup(_ sender: NSMenuItem) {
        guard let mode = sender.representedObject as? String else { return }
        Task { @MainActor in
            do { try await API.setDedup(mode); poll() } catch { alert("Не вдалося", error.localizedDescription) }
        }
    }

    @objc private func restart() {
        Task { @MainActor in
            try? await API.restart()
            health = nil
            setIcon(ok: nil)
            notify("Перезапускаю агрегатор…")
            try? await Task.sleep(nanoseconds: 8_000_000_000)
            poll()
        }
    }

    @objc private func editSettings() {
        NSApp.activate(ignoringOtherApps: true)
        let a = NSAlert()
        a.messageText = "Сервер агрегатора"
        a.informativeText = "SSH-хост сервера (псевдонім з ~/.ssh/config або ubuntu@адреса) — застосунок сам тримає тунель. Порожньо — агрегатор на цьому Маку, тоді потрібна адреса API. Токен — з файлу .api_token."
        let host = NSTextField(string: Settings.sshHost)
        let url = NSTextField(string: Settings.directURL.absoluteString)
        let token = NSSecureTextField(string: Settings.token)
        host.placeholderString = "SSH-хост, напр. newsagg"
        url.placeholderString = "без SSH: http://127.0.0.1:8765"
        token.placeholderString = "токен"
        let stack = NSStackView(views: [host, url, token])
        stack.orientation = .vertical
        stack.frame = NSRect(x: 0, y: 0, width: 360, height: 84)
        for f in [host, url, token] { f.frame.size.width = 360 }
        a.accessoryView = stack
        a.addButton(withTitle: "Зберегти")
        a.addButton(withTitle: "Скасувати")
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
        } catch { alert("Не вдалося змінити автозапуск", error.localizedDescription) }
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
        appMenu.addItem(withTitle: "Закрити вікно", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        appMenu.addItem(withTitle: "Вийти", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu
        main.addItem(appItem)
        let editItem = NSMenuItem()
        let edit = NSMenu(title: "Edit")
        edit.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "Z")
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = edit
        main.addItem(editItem)
        return main
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
