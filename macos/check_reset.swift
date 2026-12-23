// Compiled only by check_reset.py. Run the real desktop bootstrap,
// authentication and production page without ever displaying a window.
import Cocoa
import WebKit

private struct CheckFailure: Error {
    let message: String
    init(_ message: String) { self.message = message }
}

@MainActor
private final class ResetCheck {
    let suite = "app.splash.check." + UUID().uuidString
    lazy var host = Splash(personal:true,preferences:UserDefaults(suiteName:suite)!)
    let resources = URL(fileURLWithPath: CommandLine.arguments[1])
    let profile = URL(fileURLWithPath: FileManager.default.currentDirectoryPath)
        .appendingPathComponent("profile", isDirectory: true)

    func boot() async throws {
        host.launch(resources: resources, workspace: profile)
        let limit = Date().addingTimeInterval(185)
        while !host.ready {
            guard host.child != nil, Date() < limit else { throw CheckFailure("Startup failed") }
            try await Task.sleep(nanoseconds: 100_000_000)
        }
        host.page.setAllMediaPlaybackSuspended(true, completionHandler: nil)
    }

    func stop() async {
        guard let child = host.child else { return }
        host.closeSession(child)
        // Disposal and the launch callback both need the main event loop.
        while host.child != nil { try? await Task.sleep(nanoseconds: 100_000_000) }
    }

    func test(_ script: String) async throws -> Bool {
        guard let page = host.page else { throw CheckFailure("WebKit window was closed") }
        return try await page.evaluateJavaScript(script) as? Bool == true
    }

    func wait(_ label: String, _ test: String, timeout: TimeInterval = 30) async throws {
        let limit = Date().addingTimeInterval(timeout)
        while Date() < limit {
            if try await self.test(test) { return }
            try await Task.sleep(nanoseconds: 100_000_000)
        }
        throw CheckFailure("Timed out waiting for \(label)")
    }

    func today() async throws {
        try await wait("Today", """
            location.pathname === '/today' && window.splashDesktop === true &&
            !!document.querySelector('button[aria-label="Chats"],button[aria-label="Settings"]')
        """)
        let limit = Date().addingTimeInterval(3)
        while host.settingsItem.isHidden {
            guard Date() < limit else { throw CheckFailure("Settings remained hidden") }
            try await Task.sleep(nanoseconds: 100_000_000)
        }
    }

    func requestReset() async throws -> NSWindow {
        try await wait("Settings reset button", """
            (() => {
                const button = document.querySelector('#settings-reset:enabled')
                button?.click()
                return !!button
            })()
        """)
        let limit = Date().addingTimeInterval(5)
        while host.window.attachedSheet == nil {
            guard Date() < limit else { throw CheckFailure("Missing native confirmation") }
            try await Task.sleep(nanoseconds: 100_000_000)
        }
        return host.window.attachedSheet!
    }

    func verifyReset() async throws {
        let dir = profile.appendingPathComponent("data")
        let marker = dir.appendingPathComponent("before-reset")
        try Data("test".utf8).write(to: marker)
        let namespace = dir.appendingPathComponent(".connections-profile")
        let oldNamespace = try Data(contentsOf:namespace)
        let token = host.attempt
        guard let oldChild = host.child else {throw CheckFailure("Lost the original service")}
        host.preferences.set("closed",forKey:"splash-chats-earlier")
        host.preferences.set("preserve",forKey:"unrelated")
        // A hidden WebKit window can suspend requestAnimationFrame. Click the
        // sidebar control directly, as a user would, without a menu animation.
        try await wait("Settings", """
            (() => {
                const button = document.querySelector('button[aria-label="Settings"]')
                button?.click()
                return !!button
            })()
        """)
        let cancel = try await requestReset()
        host.window.endSheet(cancel,returnCode:NSApplication.ModalResponse.alertFirstButtonReturn)
        try await Task.sleep(nanoseconds:500_000_000)
        guard host.child === oldChild, host.attempt == token, host.ready,
              host.preferences.string(forKey:"splash-chats-earlier") == "closed",
              FileManager.default.fileExists(atPath:marker.path)
        else { throw CheckFailure("Cancel did not leave the workspace untouched") }
        print("WebKit verified Cancel")
        let erase = try await requestReset()
        host.window.endSheet(erase,returnCode:NSApplication.ModalResponse.alertSecondButtonReturn)
        let limit = Date().addingTimeInterval(200)
        while host.attempt == token || !host.ready {
            if Date() > limit || (host.failure != nil && host.child == nil) {
                throw CheckFailure(host.failure ?? "Reset did not reopen")
            }
            try await Task.sleep(nanoseconds:100_000_000)
        }
        try await today()
        guard host.attempt == token + 1, !oldChild.isRunning,
              host.preferences.object(forKey:"splash-chats-earlier") == nil,
              host.preferences.string(forKey:"unrelated") == "preserve",
              !FileManager.default.fileExists(atPath:marker.path),
              try Data(contentsOf:namespace) != oldNamespace
        else { throw CheckFailure("The new workspace retained old state") }
        print("WebKit verified confirmed reset and fresh account namespace")
        await stop()
        try await boot()
        try await today()
        print("WebKit verified the new workspace after relaunch")
    }

    func run() async throws {
        defer {host.preferences.removePersistentDomain(forName:suite)}
        guard !FileManager.default.fileExists(atPath: profile.path) else { throw CheckFailure("Expected fresh scratch directory") }
        host.window = NSWindow(contentRect: NSRect(x:0,y:0,width:1240,height:828),
                               styleMask: .borderless, backing: .buffered, defer: false)
        host.menus()
        try await boot()
        try await today()
        await stop()
        try await boot()
        try await today()
        print("WebKit verified Today after a full relaunch")
        try await verifyReset()
    }
}

func runResetCheck() {
    let app = NSApplication.shared
    app.setActivationPolicy(.prohibited)
    Task { @MainActor in
        let check = ResetCheck()
        do {
            try await check.run()
            await check.stop()
            exit(EXIT_SUCCESS)
        } catch {
            await check.stop()
            FileHandle.standardError.write(Data("Reset check failed: \(error)\n".utf8))
            exit(EXIT_FAILURE)
        }
    }
    app.run()
}
