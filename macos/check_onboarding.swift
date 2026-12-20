// Compiled only by check_onboarding.py. Run the real desktop bootstrap,
// authentication and production page without ever displaying a window.
import Cocoa
import WebKit

private struct CheckFailure: Error {
    let message: String
    init(_ message: String) { self.message = message }
}

@MainActor
private final class OnboardingCheck {
    let host = Splash(personal: true)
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

    func step(_ expected: String) async throws {
        try await wait(expected, """
            !!document.querySelector('[data-testid="first-run"][data-step="\(expected)"]')
        """)
        if expected != "review" {
            try await wait("available composer", "!!document.querySelector('textarea#message:not(:disabled)')")
        }
        guard host.settingsItem.isHidden, try await test("""
            window.splashDesktop === true &&
            !document.querySelector('button[aria-label="Chats"], button[aria-label="Settings"], button[aria-label="Apps"], a[href="/today"]') &&
            !/Explore on my own|Finish later|New chat|Private chat/.test(document.body.innerText)
        """) else { throw CheckFailure("Workspace controls visible during \(expected)") }
        if expected == "name" {
            try await wait("the name question", "document.body.innerText.includes('What should I call you?')")
        }
        print("WebKit verified \(expected)")
    }

    func send(_ text: String) async throws {
        try await wait("Send control", "!!document.querySelector('button[aria-label=\"Send\"]')")
        // The native setter lets React observe a real input transition.
        guard try await test("""
            (() => {
                const field = document.querySelector('textarea#message')
                Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(field, '\(text)')
                field.dispatchEvent(new Event('input', { bubbles: true }))
                return true
            })()
        """) else { throw CheckFailure("Failed to fill the composer") }
        try await wait("Send", """
            (() => {
                const send = document.querySelector('button[aria-label="Send"]:enabled')
                send?.click()
                return !!send
            })()
        """)
    }

    func click(_ label: String) async throws {
        try await wait(label, """
            (() => {
                const button = Array.from(document.querySelectorAll('button:enabled'))
                    .find(node => node.textContent.trim() === '\(label)' && node.getClientRects().length)
                button?.click()
                return !!button
            })()
        """)
    }

    func today() async throws {
        try await wait("Today after completion", """
            location.pathname === '/today' && !document.querySelector('[data-testid="first-run"]') &&
            !!document.querySelector('button[aria-label="Chats"],button[aria-label="Settings"]')
        """)
        let limit = Date().addingTimeInterval(3)
        while host.settingsItem.isHidden {
            guard Date() < limit else { throw CheckFailure("Settings remained hidden") }
            try await Task.sleep(nanoseconds: 100_000_000)
        }
    }

    func navigate(_ url: URL) async throws {
        host.ready = false
        host.page.load(URLRequest(url: url))
        let limit = Date().addingTimeInterval(30)
        while !host.ready {
            guard Date() < limit else { throw CheckFailure("Navigation failed to load") }
            try await Task.sleep(nanoseconds: 100_000_000)
        }
    }

    func run() async throws {
        guard !FileManager.default.fileExists(atPath: profile.path) else { throw CheckFailure("Expected fresh scratch directory") }
        host.window = NSWindow(contentRect: NSRect(x:0,y:0,width:1240,height:828),
                               styleMask: .borderless, backing: .buffered, defer: false)
        host.menus()
        try await boot()
        try await step("name")
        guard let base = host.endpoint else { throw CheckFailure("Missing desktop URL") }
        try await navigate(base.deletingLastPathComponent().appendingPathComponent("c/unknown"))
        try await step("name")
        try await send("My name is Robin.")
        try await step("project")
        // Reload Today while the introduction is unfinished. Keep the draft
        // and the current question, with no route to the ordinary workspace.
        try await navigate(base)
        try await step("project")
        try await send("I build educational apps.")
        try await step("routine")
        try await send("I usually work in the mornings.")
        try await step("preference")
        try await send("I prefer short answers.")
        try await step("review")
        try await click("Review and finish")
        try await click("Save and finish")
        try await today()
        await stop()
        try await boot()
        try await today()
        print("WebKit verified Today after a full relaunch")
    }
}

func runOnboardingCheck() {
    let app = NSApplication.shared
    app.setActivationPolicy(.prohibited)
    Task { @MainActor in
        let check = OnboardingCheck()
        do {
            try await check.run()
            await check.stop()
            exit(EXIT_SUCCESS)
        } catch {
            await check.stop()
            FileHandle.standardError.write(Data("Onboarding check failed: \(error)\n".utf8))
            exit(EXIT_FAILURE)
        }
    }
    app.run()
}
