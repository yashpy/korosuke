// Korosuke.app launcher.
// Runs a real (menu-bar-only) macOS app so the system can talk to it (open / reopen / quit),
// and starts the project's Python as a CHILD process, so macOS credits permissions to Korosuke.app.
import AppKit
import ApplicationServices
import Foundation

let fm = FileManager.default
let logDir = fm.homeDirectoryForCurrentUser.path + "/.korosuke/logs"
try? fm.createDirectory(atPath: logDir, withIntermediateDirectories: true)
let logPath = logDir + "/app.log"
if !fm.fileExists(atPath: logPath) { fm.createFile(atPath: logPath, contents: nil) }
let log = FileHandle(forWritingAtPath: logPath)!
log.seekToEndOfFile()

func note(_ s: String) { log.write(("[launcher] " + s + "\n").data(using: .utf8)!) }

func notify(_ text: String) {
    let p = Process()
    p.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
    p.arguments = ["-e", "display notification \"\(text)\" with title \"Korosuke\""]
    try? p.run()
}

// Key-press service. macOS grants Accessibility to Korosuke.app (this launcher), NOT to the Python child,
// so Python asks us to press keys through a FIFO:  "press <keycode> <flags>"  |  "prompt"
// and reads ~/.korosuke/ax_status ("1" = allowed) to know whether it can.
final class KeyService {
    let dir = fm.homeDirectoryForCurrentUser.path + "/.korosuke"
    var fifoPath: String { dir + "/keys.fifo" }
    var statusPath: String { dir + "/ax_status" }
    var source: DispatchSourceRead?
    var timer: Timer?
    var buffer = ""

    func start() {
        unlink(fifoPath)
        mkfifo(fifoPath, 0o600)
        let fd = open(fifoPath, O_RDWR | O_NONBLOCK)  // RDWR: never sees EOF when writers come and go
        guard fd >= 0 else { note("keys fifo failed"); return }
        let src = DispatchSource.makeReadSource(fileDescriptor: fd, queue: .main)
        src.setEventHandler { [weak self] in self?.drain(fd) }
        src.resume()
        source = src
        writeStatus()
        timer = Timer.scheduledTimer(withTimeInterval: 2.0, repeats: true) { [weak self] _ in self?.writeStatus() }
    }

    func trusted(prompt: Bool = false) -> Bool {
        let opts = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: prompt] as CFDictionary
        return AXIsProcessTrustedWithOptions(opts)
    }

    func writeStatus() {
        try? (trusted() ? "1" : "0").write(toFile: statusPath, atomically: true, encoding: .utf8)
    }

    func drain(_ fd: Int32) {
        var buf = [UInt8](repeating: 0, count: 1024)
        let n = read(fd, &buf, buf.count)
        guard n > 0 else { return }
        buffer += String(decoding: buf[0..<n], as: UTF8.self)
        while let nl = buffer.firstIndex(of: "\n") {
            let line = String(buffer[..<nl]).trimmingCharacters(in: .whitespaces)
            buffer = String(buffer[buffer.index(after: nl)...])
            handle(line)
        }
    }

    func handle(_ line: String) {
        let parts = line.split(separator: " ").map(String.init)
        guard let cmd = parts.first else { return }
        switch cmd {
        case "prompt":
            _ = trusted(prompt: true)
            writeStatus()
        case "press":
            guard parts.count >= 2, let code = UInt16(parts[1]) else { return }
            let flags = parts.count >= 3 ? (UInt64(parts[2]) ?? 0) : 0
            guard trusted() else { note("press refused: Accessibility off"); writeStatus(); return }
            for down in [true, false] {
                let ev = CGEvent(keyboardEventSource: nil, virtualKey: code, keyDown: down)
                ev?.flags = CGEventFlags(rawValue: flags)
                ev?.post(tap: .cghidEventTap)
                usleep(20_000)
            }
        default:
            note("unknown key command: \(line)")
        }
    }
}

final class Launcher: NSObject, NSApplicationDelegate {
    let child = Process()
    let keys = KeyService()
    let readyPath = fm.homeDirectoryForCurrentUser.path + "/.korosuke/menubar.ready"
    var startedAt = Date()
    var signalSources: [DispatchSourceSignal] = []

    func fail(_ msg: String) {
        note(msg)
        NSApp.activate(ignoringOtherApps: true)
        let alert = NSAlert()
        alert.messageText = "Korosuke can't start"
        alert.informativeText = msg
        alert.runModal()
        NSApp.terminate(nil)
    }

    func applicationDidFinishLaunching(_ n: Notification) {
        keys.start()
        note("accessibility for Korosuke.app: \(keys.trusted() ? "granted" : "NOT granted")")
        // Quit cleanly on Ctrl-C / logout / kill, taking the child with us.
        for sig in [SIGTERM, SIGINT, SIGHUP] {
            signal(sig, SIG_IGN)
            let src = DispatchSource.makeSignalSource(signal: sig, queue: .main)
            src.setEventHandler { NSApp.terminate(nil) }
            src.resume()
            signalSources.append(src)
        }
        guard let pathFile = Bundle.main.path(forResource: "project_path", ofType: "txt"),
              let raw = try? String(contentsOfFile: pathFile, encoding: .utf8) else {
            return fail("project_path.txt is missing. Rebuild with packaging/build_app.sh --install.")
        }
        let project = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        let python = project + "/.venv/bin/python"
        guard fm.isExecutableFile(atPath: python) else {
            return fail("Python environment not found at:\n\(python)\n\nRebuild: packaging/build_app.sh --install")
        }
        child.executableURL = URL(fileURLWithPath: python)
        let extra = CommandLine.arguments.dropFirst().filter { !$0.hasPrefix("-psn") && !$0.hasPrefix("-NS") }
        child.arguments = ["-m", "korosuke"] + (extra.isEmpty ? ["--menubar"] : Array(extra))
        child.currentDirectoryURL = URL(fileURLWithPath: project)
        var env = ProcessInfo.processInfo.environment
        env["KOROSUKE_APP"] = "1"
        env["KOROSUKE_KEYS_FIFO"] = keys.fifoPath
        env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
        env["PYTHONUNBUFFERED"] = "1"
        child.environment = env
        child.standardOutput = log
        child.standardError = log
        child.terminationHandler = { p in
            note("korosuke exited (\(p.terminationStatus))")
            DispatchQueue.main.async { NSApp.terminate(nil) }
        }
        try? fm.removeItem(atPath: readyPath)
        startedAt = Date()
        do { try child.run() } catch { return fail("Couldn't start Python: \(error)") }
        note("started pid \(child.processIdentifier)")
    }

    // Dock icon clicked / Spotlight / ⌘-Tab while running → ask Korosuke to show its window.
    func showWindow() {
        // Only signal once Korosuke wrote its ready file (an unhandled SIGUSR1 would kill it).
        guard child.isRunning,
              let attrs = try? fm.attributesOfItem(atPath: readyPath),
              let modified = attrs[.modificationDate] as? Date, modified >= startedAt.addingTimeInterval(-1) else { return }
        kill(child.processIdentifier, SIGUSR1)
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        showWindow()
        return false
    }

    func applicationDidBecomeActive(_ n: Notification) { showWindow() }

    @objc func showFromMenu(_ sender: Any?) { showWindow() }

    func applicationWillTerminate(_ n: Notification) {
        if child.isRunning { child.terminate() }
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.regular)  // Dock icon with a running dot, ⌘-Tab, right-click → Quit — like WhatsApp
let delegate = Launcher()
app.delegate = delegate

// Minimal app menu so ⌘Q works and the menu bar says "Korosuke".
let mainMenu = NSMenu()
let appItem = NSMenuItem()
mainMenu.addItem(appItem)
let appMenu = NSMenu()
let show = NSMenuItem(title: "Show Korosuke", action: #selector(Launcher.showFromMenu(_:)), keyEquivalent: "k")
show.target = delegate
appMenu.addItem(show)
appMenu.addItem(.separator())
appMenu.addItem(NSMenuItem(title: "Quit Korosuke", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q"))
appItem.submenu = appMenu
app.mainMenu = mainMenu
app.run()
