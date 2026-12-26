// The "Claude Dashboard" app: a narrow window of its own that shows the dashboard page.
// Opening it starts the dashboard if it isn't running. Quitting it stops the one it started.
// Built by build.sh, which fills in the folder and port in Info.plist.
import AppKit
import WebKit

final class App: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
    let folder = Bundle.main.object(forInfoDictionaryKey: "DashboardFolder") as? String ?? ""
    let port = Bundle.main.object(forInfoDictionaryKey: "DashboardPort") as? String ?? "4777"
    var address: URL { URL(string: "http://127.0.0.1:\(port)/")! }
    var window: NSWindow!
    var page: WKWebView!
    var onTop: NSMenuItem!
    var server: Process?              // the dashboard, if this app started it
    var starting = false
    var missed = 0                    // checks in a row that got no answer

    func applicationDidFinishLaunching(_ note: Notification) {
        makeMenu()
        makeWindow()
        start()
        Timer.scheduledTimer(withTimeInterval: 10, repeats: true) { _ in self.check() }
    }

    // If the dashboard stops, for example because the Claude chat that ran it closed, start it again.
    func check() {
        if starting { return }
        isRunning { running in
            self.missed = running ? 0 : self.missed + 1
            if self.missed >= 2 {
                self.missed = 0
                self.start()
            }
        }
    }

    // ---------- the window ----------

    func makeWindow() {
        let settings = WKWebViewConfiguration()
        settings.userContentController.add(self, name: "pastTop")
        page = WKWebView(frame: .zero, configuration: settings)
        page.navigationDelegate = self
        page.uiDelegate = self
        page.underPageBackgroundColor = .windowBackgroundColor
        // The first time: a narrow strip down the left side of the screen.
        let screen = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1200, height: 800)
        window = NSWindow(contentRect: NSRect(x: screen.minX, y: screen.minY, width: 400, height: screen.height - 28),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = "Claude Dashboard"
        window.isReleasedWhenClosed = false
        window.contentMinSize = NSSize(width: 300, height: 300)
        window.contentView = page
        window.setFrameAutosaveName("dashboard")      // after that, wherever you left it
        setOnTop(UserDefaults.standard.object(forKey: "onTop") as? Bool ?? true)
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    // The page says which color to show past its top: red, green and blue up to 255, or nothing for the usual one.
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        let color = (message.body as? [NSNumber] ?? []).map { CGFloat($0.doubleValue) / 255 }
        page.underPageBackgroundColor = color.count == 3
            ? NSColor(srgbRed: color[0], green: color[1], blue: color[2], alpha: 1) : .windowBackgroundColor
    }

    // On top means a chat that opens can't cover it, even when Claude is full screen.
    func setOnTop(_ on: Bool) {
        window.level = on ? .floating : .normal
        window.collectionBehavior = on ? [.canJoinAllSpaces, .fullScreenAuxiliary] : []
        onTop.state = on ? .on : .off
        UserDefaults.standard.set(on, forKey: "onTop")
    }

    @objc func switchOnTop() { setOnTop(onTop.state != .on) }
    @objc func reload() { start() }

    func applicationShouldHandleReopen(_ app: NSApplication, hasVisibleWindows: Bool) -> Bool {
        window.makeKeyAndOrderFront(nil)
        start(onlyIfStopped: true)
        return true
    }

    // Closing the window keeps the dashboard going, so notifications still come.
    func applicationShouldTerminateAfterLastWindowClosed(_ app: NSApplication) -> Bool { false }

    // ---------- starting and stopping the dashboard ----------

    func isRunning(_ then: @escaping (Bool) -> Void) {
        var request = URLRequest(url: address, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 5)
        request.httpShouldHandleCookies = false
        URLSession.shared.dataTask(with: request) { data, _, _ in
            let text = data.flatMap { String(data: $0, encoding: .utf8) } ?? ""
            DispatchQueue.main.async { then(text.contains("<title>Claude dashboard</title>")) }
        }.resume()
    }

    func start(onlyIfStopped: Bool = false) {
        if starting { return }
        starting = true
        isRunning { running in
            if running {
                self.starting = false
                if !onlyIfStopped || self.page.url == nil { self.page.load(URLRequest(url: self.address)) }
                return
            }
            let process = Process()
            process.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
            process.arguments = ["dashboard.py"]
            process.currentDirectoryURL = URL(fileURLWithPath: self.folder)
            process.environment = ProcessInfo.processInfo.environment.merging(["DASHBOARD_PORT": self.port]) { $1 }
            process.standardInput = FileHandle.nullDevice
            process.standardOutput = FileHandle.nullDevice
            process.standardError = FileHandle.nullDevice
            do { try process.run() } catch { return self.failed() }
            self.server = process
            self.waitUntilRunning(tries: 40)
        }
    }

    func waitUntilRunning(tries: Int) {
        isRunning { running in
            if running {
                self.starting = false
                self.page.load(URLRequest(url: self.address))
            } else if tries == 0 {
                self.failed()
            } else {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) { self.waitUntilRunning(tries: tries - 1) }
            }
        }
    }

    func failed() {
        starting = false
        stopServer()
        let alert = NSAlert()
        alert.messageText = "The dashboard couldn’t start."
        alert.informativeText = "Another program may be using its address, or its folder may have moved. It should be here:\n\(folder)\n\nIf you moved it, run app/build.sh in the new place."
        alert.runModal()
        NSApp.terminate(nil)
    }

    func stopServer() {
        guard let process = server, process.isRunning else { return }
        process.terminate()
        let limit = Date().addingTimeInterval(6)
        while process.isRunning && Date() < limit { usleep(50_000) }
    }

    func applicationWillTerminate(_ note: Notification) { stopServer() }

    // ---------- links ----------

    // Only the dashboard itself opens in this window. Links in messages go to your browser.
    func webView(_ view: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url else { return decisionHandler(.cancel) }
        if url.scheme == "http", url.host == "127.0.0.1", url.port == address.port, action.targetFrame != nil {
            return decisionHandler(.allow)
        }
        decisionHandler(.cancel)
        openOutside(url, action)
    }

    func webView(_ view: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? { nil }

    func openOutside(_ url: URL, _ action: WKNavigationAction) {
        if action.navigationType == .linkActivated, ["http", "https"].contains(url.scheme ?? "") {
            NSWorkspace.shared.open(url)
        }
    }

    func webViewWebContentProcessDidTerminate(_ view: WKWebView) { start() }

    // ---------- the menu ----------

    func makeMenu() {
        let bar = NSMenu()
        func menu(_ title: String, _ items: [NSMenuItem]) {
            let holder = NSMenuItem()
            holder.submenu = NSMenu(title: title)
            items.forEach { holder.submenu!.addItem($0) }
            bar.addItem(holder)
        }
        func item(_ title: String, _ action: Selector, _ key: String, _ target: AnyObject? = nil) -> NSMenuItem {
            let item = NSMenuItem(title: title, action: action, keyEquivalent: key)
            item.target = target
            return item
        }
        onTop = item("Keep on Top", #selector(switchOnTop), "t", self)
        menu("Claude Dashboard", [item("Hide Claude Dashboard", #selector(NSApplication.hide(_:)), "h"), .separator(),
                                  item("Quit Claude Dashboard", #selector(NSApplication.terminate(_:)), "q")])
        menu("Edit", [item("Cut", #selector(NSText.cut(_:)), "x"), item("Copy", #selector(NSText.copy(_:)), "c"),
                      item("Paste", #selector(NSText.paste(_:)), "v"), item("Select All", #selector(NSText.selectAll(_:)), "a")])
        menu("Window", [onTop, item("Reload", #selector(reload), "r", self), .separator(),
                        item("Minimize", #selector(NSWindow.performMiniaturize(_:)), "m"),
                        item("Close", #selector(NSWindow.performClose(_:)), "w")])
        NSApp.mainMenu = bar
    }
}

let app = NSApplication.shared
let delegate = App()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
