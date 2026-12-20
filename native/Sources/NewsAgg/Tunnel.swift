import Foundation

/// Keeps `ssh -L` running to the server so the API (bound to the server's 127.0.0.1)
/// is reachable at 127.0.0.1:localPort here. Restarts after sleep, Wi-Fi changes, drops.
final class Tunnel {
    static let localPort = 18765
    private static let remote = "127.0.0.1:8765"

    private var process: Process?
    private var stopped = true
    private(set) var lastError: String?

    var isRunning: Bool { process?.isRunning == true }

    func start() {
        stopped = false
        guard !isRunning, !Settings.sshHost.isEmpty else { return }
        Self.killStale()
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/ssh")
        p.arguments = [
            "-N", "-L", "127.0.0.1:\(Self.localPort):\(Self.remote)",
            "-o", "BatchMode=yes",              // never wait for a password prompt
            "-o", "ExitOnForwardFailure=yes",
            "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3",
            "-o", "ConnectTimeout=10",
            "-o", "StrictHostKeyChecking=accept-new",
            Settings.sshHost,
        ]
        let err = Pipe()
        p.standardError = err
        p.standardOutput = FileHandle.nullDevice
        p.terminationHandler = { [weak self] proc in
            let text = String(data: err.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8)?
                .split(separator: "\n").last.map(String.init)
            DispatchQueue.main.async {
                guard let self else { return }
                self.lastError = text.map { "SSH: \($0)" } ?? t("SSH-тунель закрився (код \(proc.terminationStatus))", "SSH tunnel closed (code \(proc.terminationStatus))")
                self.process = nil
                if !self.stopped {
                    DispatchQueue.main.asyncAfter(deadline: .now() + 5) { self.start() }
                }
            }
        }
        do {
            try p.run()
            process = p
            lastError = nil
        } catch {
            lastError = t("Не вдалося запустити ssh: ", "Couldn't start ssh: ") + error.localizedDescription
            DispatchQueue.main.asyncAfter(deadline: .now() + 10) { [weak self] in self?.start() }
        }
    }

    func stop() {
        stopped = true
        process?.terminate()
        process = nil
    }

    func restart() {
        stop()
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { [weak self] in self?.start() }
    }

    /// A tunnel left over from a crashed run would hold the port.
    private static func killStale() {
        let k = Process()
        k.executableURL = URL(fileURLWithPath: "/usr/bin/pkill")
        k.arguments = ["-f", "ssh -N -L 127.0.0.1:\(localPort):"]
        try? k.run()
        k.waitUntilExit()
    }
}
