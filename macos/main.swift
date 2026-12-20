import Cocoa
import WebKit

// A window owns the service across Cmd-W. Only the demo profile is disposable.
final class Splash: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate, WKScriptMessageHandler {
    let personal: Bool
    let settingsItem = NSMenuItem(title:"Settings…",action:#selector(settings),keyEquivalent:",")

    init(personal: Bool = Bundle.main.object(forInfoDictionaryKey:"SplashPersonal") as? Bool == true) {
        self.personal = personal
        super.init()
        settingsItem.target = self
        settingsItem.isHidden = personal
    }

    var window: NSWindow!
    var page: WKWebView!
    let status = NSTextField(labelWithString: "")
    let spinner = NSProgressIndicator()
    let retry = NSButton(title: "Try again", target: nil, action: nil)
    let cover = NSVisualEffectView()
    var child: Process?
    var life: Pipe?
    var feed: Pipe?
    var endpoint: URL?
    var stopping = false
    var restarting = false
    var failure: String?
    var attempt = 0
    var ready = false
    var buffer = ""
    var activeDownloads = [ObjectIdentifier: WKDownload]()

    func applicationDidFinishLaunching(_ notification: Notification) {
        menus()
        window = NSWindow(contentRect: NSRect(x:0,y:0,width:1240,height:828),
                          styleMask: [.titled,.closable,.resizable,.miniaturizable],
                          backing: .buffered,defer:false)
        window.title = "Splash"
        window.isReleasedWhenClosed = false
        window.delegate = self
        window.minSize = NSSize(width:420,height:520)
        if let frame = NSScreen.main?.visibleFrame {
            window.setContentSize(NSSize(width:min(1320,frame.width*0.93),height:min(864,frame.height*0.89)))
        }
        window.center()
        window.setFrameAutosaveName("Splash Main")
        window.tabbingMode = .disallowed
        let host = window.contentView!
        cover.translatesAutoresizingMaskIntoConstraints = false
        cover.material = .windowBackground
        host.addSubview(cover)
        let logo = NSImageView()
        logo.image = NSApp.applicationIconImage
        logo.imageScaling = .scaleProportionallyUpOrDown
        logo.setContentHuggingPriority(.defaultLow, for:.horizontal)
        let title = NSTextField(labelWithString: "Splash")
        title.font = .systemFont(ofSize:30,weight:.semibold)
        status.textColor = .secondaryLabelColor
        status.alignment = .center
        status.maximumNumberOfLines = 3
        status.lineBreakMode = .byWordWrapping
        spinner.style = .spinning
        spinner.controlSize = .small
        retry.target = self
        retry.action = #selector(reset)
        retry.bezelStyle = .rounded
        let stack = NSStackView(views:[logo,title,status,spinner,retry])
        stack.orientation = .vertical
        stack.alignment = .centerX
        stack.spacing = 13
        stack.translatesAutoresizingMaskIntoConstraints = false
        cover.addSubview(stack)
        NSLayoutConstraint.activate([
            cover.topAnchor.constraint(equalTo:host.topAnchor),cover.bottomAnchor.constraint(equalTo:host.bottomAnchor),
            cover.leadingAnchor.constraint(equalTo:host.leadingAnchor),cover.trailingAnchor.constraint(equalTo:host.trailingAnchor),
            stack.centerXAnchor.constraint(equalTo:cover.centerXAnchor),stack.centerYAnchor.constraint(equalTo:cover.centerYAnchor,constant:-18),
            status.widthAnchor.constraint(equalToConstant:354),logo.widthAnchor.constraint(equalToConstant:105),
            logo.heightAnchor.constraint(equalToConstant:105)
        ])
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps:true)
        launch()
    }

    func menus() {
        let bar = NSMenu()
        func menu(_ name:String) -> NSMenu {
            let m = NSMenu(title:name)
            bar.addItem(withTitle:name,action:nil,keyEquivalent:"").submenu = m
            return m
        }
        func item(_ menu:NSMenu,_ title:String,_ action:Selector,_ key:String = "",_ target:AnyObject? = nil) {
            menu.addItem(withTitle:title,action:action,keyEquivalent:key).target = target
        }
        let app = menu("Splash")
        item(app,"About Splash",#selector(about),"",self)
        app.addItem(.separator())
        app.addItem(settingsItem)
        if !personal {item(app,"Start Fresh…",#selector(confirmReset),"",self)}
        app.addItem(.separator())
        item(app,"Hide Splash",#selector(NSApplication.hide(_:)),"h")
        item(app,"Quit Splash",#selector(NSApplication.terminate(_:)),"q")
        let file = menu("File")
        item(file,"Close Window",#selector(NSWindow.performClose(_:)),"w")
        let edit = menu("Edit")
        item(edit,"Undo",Selector(("undo:")),"z")
        item(edit,"Redo",Selector(("redo:")),"Z")
        edit.addItem(.separator())
        item(edit,"Cut",#selector(NSText.cut(_:)),"x")
        item(edit,"Copy",#selector(NSText.copy(_:)),"c")
        item(edit,"Paste",#selector(NSText.paste(_:)),"v")
        item(edit,"Select All",#selector(NSText.selectAll(_:)),"a")
        let view = menu("View")
        item(view,"Back",#selector(goBack),"[",self)
        item(view,"Forward",#selector(goForward),"]",self)
        item(view,"Reload",#selector(reloadPage),"r",self)
        view.addItem(.separator())
        item(view,"Actual Size",#selector(zoomDefault),"0",self)
        item(view,"Zoom In",#selector(zoomIn),"=",self)
        item(view,"Zoom Out",#selector(zoomOut),"-",self)
        view.addItem(withTitle:"Enter Full Screen",action:#selector(NSWindow.toggleFullScreen(_:)),keyEquivalent:"f").keyEquivalentModifierMask = [.command,.control]
        let win = menu("Window")
        item(win,"Minimize",#selector(NSWindow.performMiniaturize(_:)),"m")
        item(win,"Show Splash",#selector(show),"",self)
        NSApp.windowsMenu = win
        NSApp.mainMenu = bar
    }

    @objc func about() {
        NSApp.orderFrontStandardAboutPanel(options:[.credits:NSAttributedString(
            string:personal ? "Personal workspace  ·  On this Mac" : "Local preview  ·  Sample workspace",
            attributes:[.foregroundColor:NSColor.secondaryLabelColor])])
    }
    @objc func settings() {
        guard ready, !settingsItem.isHidden else {return}
        page.evaluateJavaScript("""
            (() => {
               const button = name => document.querySelector('button[aria-label="'+name+'"]')
               if (!button('Settings')) button('Chats')?.click()
               requestAnimationFrame(()=>button('Settings')?.click())
            })()
        """)
    }
    // Closing a window leaves the personal workspace running. End its voice
    // session even when the web view misses a visibility change.
    private func endVoice() {
        page?.evaluateJavaScript("window.dispatchEvent(new Event('splash-window-hidden'))")
    }
    func windowWillClose(_ notification: Notification) {endVoice()}
    func windowWillMiniaturize(_ notification: Notification) {endVoice()}
    func applicationWillHide(_ notification: Notification) {endVoice()}

    @objc func show() {window.makeKeyAndOrderFront(nil)}
    @objc func goBack() {if page?.canGoBack == true { page.goBack() }}
    @objc func goForward() {if page?.canGoForward == true { page.goForward() }}
    @objc func reloadPage() {page?.reload()}
    @objc func zoomDefault() {page?.pageZoom = 1}
    @objc func zoomIn() {if let p = page { p.pageZoom = min(1.75,p.pageZoom+0.1) }}
    @objc func zoomOut() {if let p = page { p.pageZoom = max(0.7,p.pageZoom-0.1) }}
    @objc func confirmReset() {
        guard !personal, ready, window.attachedSheet == nil else {return}
        let confirm=NSAlert()
        confirm.messageText="Start a fresh sample day?"
        confirm.informativeText="This removes the chats, files and changes from this sample session."
        confirm.addButton(withTitle:"Cancel")
        confirm.addButton(withTitle:"Start Fresh")
        confirm.beginSheetModal(for: window) { [weak self] result in
            if result == .alertSecondButtonReturn {self?.reset()}
        }
    }
    func applicationShouldHandleReopen(_ sender:NSApplication,hasVisibleWindows flag:Bool)->Bool {
        show()
        return true
    }

    func loading(_ text:String, error:Bool = false) {
        cover.isHidden = false
        ready = false
        status.stringValue = text
        retry.isHidden = !error
        spinner.isHidden = error
        if error { spinner.stopAnimation(nil) } else { spinner.startAnimation(nil) }
    }
    @objc func reset() {
        if stopping || restarting { return }
        if let process = child {
            restarting = true
            loading(personal ? "Reopening Splash…" : "Starting fresh…")
            closeSession(process)
        } else {launch()}
    }
    func launch(resources: URL = Bundle.main.resourceURL!,
                workspace: URL = URL.applicationSupportDirectory.appending(path:"Splash/Personal",directoryHint:.isDirectory)) {
        attempt += 1
        let token = attempt
        failure = nil
        buffer = ""
        endpoint = nil
        loading(personal ? "Opening your workspace…" : "Opening your sample day…")
        let process = Process(), input = Pipe(), output = Pipe()
        process.executableURL = resources.appendingPathComponent("runtime/bin/python3.13")
        if personal {
            process.arguments = ["-IBu",resources.appendingPathComponent("launcher/personal.py").path,workspace.path]
        } else {
            process.arguments = ["-IBu",resources.appendingPathComponent("experiments/session.py").path]
        }
        process.currentDirectoryURL = resources
        process.environment = ["PATH":"/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin",
                               "HOME":NSHomeDirectory(),"LANG":"en_US.UTF-8","PYTHONDONTWRITEBYTECODE":"1"]
        // Allow only explicit fallback choices. Keep the app environment isolated.
        let fallbacks = ["SPLASH_VAD":"legacy","SPLASH_ASR_BITS":"16","SPLASH_POCKET":"off"]
        for (key,value) in fallbacks where ProcessInfo.processInfo.environment[key] == value {
            process.environment?[key] = value
        }
        process.standardInput = input
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        life = input
        feed = output
        child = process
        output.fileHandleForReading.readabilityHandler = { [weak self] file in
            let data = file.availableData
            if data.isEmpty {file.readabilityHandler = nil; return}
            DispatchQueue.main.async {self?.read(String(decoding:data,as:UTF8.self),token)}
        }
        process.terminationHandler = { [weak self] server in
            DispatchQueue.main.async {self?.ended(server)}
        }
        do {try process.run()} catch {ended(process); return}
        DispatchQueue.main.asyncAfter(deadline:.now()+180) { [weak self] in
            guard let me=self, me.attempt==token, !me.ready, me.child === process else {return}
            me.failure = "This is taking longer than expected. Check Ollama and try again."
            me.closeSession(process)
        }
    }
    func read(_ part:String,_ token:Int) {
        if token != attempt || stopping || restarting || child == nil {return}
        buffer += part
        while let index=buffer.firstIndex(of:"\n") {
            let line=String(buffer[..<index])
            buffer.removeSubrange(...index)
            switch line {
            case "models": loading("Starting the local model…")
            case "opening": loading("Opening your workspace…")
            case "in-use": failure="Your workspace is already open. Close the other copy of Splash and try again."
            case "profile-error": failure="Splash couldn’t open your local files. Check your disk space and permissions."
            case "settings-error": failure="Splash couldn’t read the model settings on this Mac."
            case "preparing": loading("Preparing your day…")
            case "model-error": failure="Check that Spark and the Knowledge model are installed in Ollama."
            case "ollama-error": failure="Start Ollama on this Mac, then try again."
            default:
                let fields=line.split(separator:" ")
                if fields.count == (personal ? 3 : 2), fields[0]=="ready", let port=UInt16(fields[1]),port>0,endpoint==nil,
                   let url=URL(string:"http://127.0.0.1:\(port)/today") {
                    openPage(url,token:personal ? String(fields[2]) : nil)
                }
            }
        }
    }
    func closeSession(_ process: Process) {
        page?.stopLoading()
        page?.removeFromSuperview()
        page=nil
        endpoint=nil
        try? life?.fileHandleForWriting.close()
        life=nil
        DispatchQueue.main.asyncAfter(deadline:.now()+20) {
            if process.isRunning {process.terminate()}
        }
    }
    func ended(_ server:Process) {
        guard child === server else { return }
        child=nil
        feed?.fileHandleForReading.readabilityHandler = nil
        feed=nil
        life=nil
        page?.removeFromSuperview()
        page=nil
        if stopping {NSApp.reply(toApplicationShouldTerminate:true)}
        else if restarting {restarting=false;launch()}
        else {loading(failure ?? "Splash couldn’t open the workspace. Check Ollama and try again.",error:true)}
    }
    func applicationShouldTerminate(_ sender:NSApplication)->NSApplication.TerminateReply {
        guard let process=child else {return .terminateNow}
        stopping=true
        loading(personal ? "Closing Splash…" : "Closing this session…")
        closeSession(process)
        return .terminateLater
    }

    // The server receives a fresh port at every launch. Keep only UI choices in
    // UserDefaults. WebKit storage, cookies and all chat content stay out of it.
    private let choices = [
        "splash-theme": ["dark","light","system"],
        "splash-panel": ["open","closed"],
        "splash-chats-yesterday": ["open","closed"],
        "splash-chats-this-week": ["open","closed"],
        "splash-chats-last-week": ["open","closed"],
        "splash-chats-earlier": ["open","closed"]
    ]
    func prepareDesktop(_ config:WKWebViewConfiguration, _ url:URL) {
        var settings = [String:String]()
        for (key, options) in choices {
            if let value = UserDefaults.standard.string(forKey:key), options.contains(value) {
                settings[key] = value
            }
        }
        let json = try! JSONSerialization.data(withJSONObject:settings)
        let script = """
            if (location.origin === 'http://127.0.0.1:\(url.port!)') {
                window.splashDesktop = true
                // Keep the native shortcut hidden until the ordinary workspace mounts.
                const workspace = new MutationObserver(() => {
                    if (!document.querySelector('button[aria-label="Chats"],button[aria-label="Settings"]')) return
                    workspace.disconnect()
                    window.webkit.messageHandlers.splashWorkspace.postMessage("ready")
                })
                workspace.observe(document, {childList:true, subtree:true})
                const saved = \(String(decoding:json,as:UTF8.self))
                for (const [key, value] of Object.entries(saved)) {
                    if (value === 'system') localStorage.removeItem(key)
                    else localStorage.setItem(key, value)
                }
            }
            """
        let controller = config.userContentController
        controller.addUserScript(WKUserScript(source:script,injectionTime:.atDocumentStart,forMainFrameOnly:true))
        controller.add(self,name:"splashPreference")
        controller.add(self,name:"splashWorkspace")
    }
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard personal, message.webView === page, message.frameInfo.isMainFrame,
              sameOrigin(message.frameInfo.request.url) else {return}
        if message.name == "splashWorkspace", message.body as? String == "ready" {
            settingsItem.isHidden = false
            return
        }
        guard message.name == "splashPreference", let body=message.body as? [String:String],
              let key=body["key"], let value=body["value"], choices[key]?.contains(value)==true else {return}
        UserDefaults.standard.set(value,forKey:key)
    }

    func openPage(_ url: URL, token:String?) {
        endpoint=url
        let config=WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        if personal {prepareDesktop(config,url)}
        config.preferences.isElementFullscreenEnabled = true
        config.mediaTypesRequiringUserActionForPlayback = []
        let host=window.contentView!
        let view=WKWebView(frame:host.bounds,configuration:config)
        view.navigationDelegate=self
        view.uiDelegate=self
        view.autoresizingMask=[.width,.height]
        view.allowsBackForwardNavigationGestures=false
        host.addSubview(view,positioned:.below,relativeTo:cover)
        page=view
        let request=URLRequest(url:url)
        if let secret=token {
            let header=["Set-Cookie":"splash_window=\(secret); Path=/; HttpOnly; SameSite=Strict"]
            guard let cookie=HTTPCookie.cookies(withResponseHeaderFields:header,for:url).first else {
                loading("Splash couldn’t connect to your workspace.",error:true)
                return
            }
            config.websiteDataStore.httpCookieStore.setCookie(cookie) { [weak self, weak view] in
                guard let view=view, self?.page === view else {return}
                view.load(request)
            }
        } else {view.load(request)}
    }
    func sameOrigin(_ url:URL?) -> Bool {
        guard let url=url,let base=endpoint else {return false}
        return url.scheme == base.scheme && url.host == base.host && url.port == base.port
    }
    func webView(_ view:WKWebView, didStartProvisionalNavigation navigation:WKNavigation!) {
        if personal, view === page {settingsItem.isHidden = true}
    }
    func webView(_ view:WKWebView, didFinish navigation:WKNavigation!) {
        guard view === page, sameOrigin(view.url) else {return}
        ready=true
        cover.isHidden=true
        spinner.stopAnimation(nil)
        window.makeFirstResponder(view)
    }
    func webViewWebContentProcessDidTerminate(_ view:WKWebView) {
        if view === page {view.reload()}
    }
    func webView(_ view:WKWebView,didFailProvisionalNavigation navigation:WKNavigation!,withError error:Error) {
        if view === page && (error as NSError).code != NSURLErrorCancelled {
            loading("The connection to Splash was interrupted.",error:true)
        }
    }
    func webView(_ view:WKWebView,decidePolicyFor action:WKNavigationAction,decisionHandler:@escaping (WKNavigationActionPolicy)->Void) {
        guard view === page,let url=action.request.url else {decisionHandler(.cancel);return}
        if sameOrigin(url) || (url.scheme=="blob" && sameOrigin(URL(string:String(url.absoluteString.dropFirst(5))))) {
            decisionHandler(action.shouldPerformDownload ? .download : .allow)
        } else {
            decisionHandler(.cancel)
            if action.navigationType == .linkActivated && ["http","https"].contains(url.scheme ?? "") {
                NSWorkspace.shared.open(url)
            }
        }
    }
    func webView(_ view:WKWebView,decidePolicyFor response:WKNavigationResponse,decisionHandler:@escaping (WKNavigationResponsePolicy)->Void) {
        decisionHandler(response.canShowMIMEType ? .allow : .download)
    }
    func webView(_ webView:WKWebView,navigationAction:WKNavigationAction,didBecome download:WKDownload) {
        track(download)
    }
    func webView(_ webView:WKWebView,navigationResponse:WKNavigationResponse,didBecome download:WKDownload) {
        track(download)
    }
    func track(_ download: WKDownload) {
        activeDownloads[ObjectIdentifier(download)] = download
        download.delegate=self
    }
    func download(_ download:WKDownload,decideDestinationUsing response:URLResponse,suggestedFilename:String,
                  completionHandler:@escaping (URL?)->Void) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = (suggestedFilename as NSString).lastPathComponent
        panel.beginSheetModal(for:window) { result in completionHandler(result == .OK ? panel.url : nil) }
    }
    func downloadDidFinish(_ download:WKDownload) {activeDownloads.removeValue(forKey:ObjectIdentifier(download))}
    func download(_ download:WKDownload,didFailWithError error:Error,resumeData:Data?) {downloadDidFinish(download)}
    func webView(_ view:WKWebView,runOpenPanelWith parameters:WKOpenPanelParameters,initiatedByFrame frame:WKFrameInfo,completionHandler:@escaping ([URL]?)->Void) {
        guard sameOrigin(frame.request.url) else {completionHandler(nil);return}
        let panel=NSOpenPanel()
        panel.canChooseDirectories=false
        panel.allowsMultipleSelection=parameters.allowsMultipleSelection
        panel.beginSheetModal(for:window) { result in completionHandler(result == .OK ? panel.urls : nil) }
    }
    func webView(_ view:WKWebView,requestMediaCapturePermissionFor origin:WKSecurityOrigin,
                 initiatedByFrame frame:WKFrameInfo,type:WKMediaCaptureType,decisionHandler:@escaping(WKPermissionDecision)->Void) {
        let local = frame.isMainFrame && origin.host=="127.0.0.1" && origin.protocol=="http" && origin.port==endpoint?.port
        decisionHandler(local && type == .microphone ? .prompt : .deny)
    }
}

#if SPLASH_ONBOARDING_CHECK
runOnboardingCheck()
#else
let app=NSApplication.shared
let delegate=Splash()
app.setActivationPolicy(.regular)
app.delegate=delegate
app.run()
#endif
