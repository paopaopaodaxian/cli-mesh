import AppKit
import WebKit

// All native destinations are constructed here. Page scripts cannot supply programs or URLs.
struct Routes {
    let port: Int
    var base: URL { URL(string: "http://127.0.0.1:\(port)")! }
    var page: URL { URL(string: "/hud?native=1", relativeTo: base)!.absoluteURL }

    func web(_ session: String?, canvas: String? = nil, node: String? = nil) -> URL {
        var url = URLComponents(url: base, resolvingAgainstBaseURL: false)!
        url.path = "/"
        let safe = CharacterSet(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
        var fields: [String] = []
        for (name, value) in [("session", session), ("canvas", canvas), ("node", node)] {
            guard let id = value, !id.isEmpty, id.utf8.count <= 1024,
                  let encoded = id.addingPercentEncoding(withAllowedCharacters: safe) else { break }
            fields.append(name + "=" + encoded)
        }
        if !fields.isEmpty { url.percentEncodedQuery = fields.joined(separator: "&") }
        return url.url!
    }

    // Only Codex has a verified route to an existing conversation on this Mac.
    func thread(_ controller: String?, _ thread: String?, session: String?) -> URL? {
        guard controller?.lowercased() == "codex", let raw = thread,
              let id = UUID(uuidString: raw)?.uuidString.lowercased(),
              raw.lowercased() == id else { return nil }
        guard session?.lowercased() == "codex_" + id.prefix(12) else { return nil }
        return URL(string: "codex://threads/" + id)
    }
}

final class Surface: WKWebView {
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
}

final class Overlay: NSPanel {
    // No app activation, key-window change, keyboard hooks or Accessibility permissions.
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
    var pressed: CGPoint?
    var started = false
    var dragging = false
    var onDrag: ((CGPoint) -> Void)?

    override func sendEvent(_ event: NSEvent) {
        switch event.type {
        case .leftMouseDown:
            pressed = convertPoint(toScreen: event.locationInWindow)
            started = false
            dragging = false
        case .leftMouseDragged, .leftMouseUp:
            let point = convertPoint(toScreen: event.locationInWindow)
            if started, let origin = pressed, hypot(point.x-origin.x, point.y-origin.y) > 5 {
                dragging = true
            }
            if dragging { onDrag?(point) }
            if event.type == .leftMouseUp {
                pressed = nil
                started = false
                dragging = false
            }
        default:
            break
        }
        super.sendEvent(event)
    }
}

final class HUD: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKScriptMessageHandler {
    let routes: Routes
    let testing: Bool
    let frames = CommandLine.arguments.contains("--frame-test")
    private var window: Overlay!
    private var web: Surface!
    private var regions: [CGRect] = []
    private var left = false
    private var monitor: Timer?
    private var loaded = false
    private var retries = 0
    private var probePhase = 0
    private var terminating = false

    init(_ routes: Routes, testing: Bool) {
        self.routes = routes
        self.testing = testing
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        guard let screen = NSScreen.main ?? NSScreen.screens.first else {
            return fail("找不到可用的屏幕")
        }
        if frames && !NSScreen.screens.contains(where: { screen in
            guard let id = screen.deviceDescription[.init("NSScreenNumber")] as? CGDirectDisplayID else { return false }
            return CGDisplayIsActive(id) != 0 && CGDisplayIsAsleep(id) == 0
        }) { return fail("显示器休眠，无法验证可见动画帧") }
        let visible = screen.visibleFrame
        window = Overlay(contentRect: NSRect(origin: .zero, size: visible.size),
                         styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.isOpaque = false
        window.backgroundColor = .clear
        window.hasShadow = false
        window.isFloatingPanel = true
        window.level = .floating
        window.hidesOnDeactivate = false
        window.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
        window.acceptsMouseMovedEvents = true
        window.ignoresMouseEvents = true
        window.animationBehavior = .none
        window.onDrag = { [weak self] point in self?.drag(to: point) }
        place(on: screen)

        let config = WKWebViewConfiguration()
        if testing { config.websiteDataStore = .nonPersistent() }
        config.preferences.javaScriptCanOpenWindowsAutomatically = false
        config.userContentController.add(self, name: "mesh")
        // Dragging must not also trigger the home button's click on release.
        let dragGuard = """
        (() => {
          let moved = false;
          window.addEventListener('pointerdown', () => { moved = false }, true);
          window.addEventListener('click', event => {
            if (moved && event.detail) { event.preventDefault(); event.stopImmediatePropagation() }
            moved = false;
          }, true);
          window.__meshDragMoved = () => { moved = true };
        })()
        """
        config.userContentController.addUserScript(WKUserScript(source: dragGuard, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        web = Surface(frame: window.contentView!.bounds, configuration: config)
        web.autoresizingMask = [.width, .height]
        web.navigationDelegate = self
        web.setValue(false, forKey: "drawsBackground")
        if #available(macOS 12.0, *) { web.underPageBackgroundColor = .clear }
        window.contentView = web
        NSWorkspace.shared.notificationCenter.addObserver(self, selector: #selector(woke),
                                                         name: NSWorkspace.didWakeNotification, object: nil)
        NSWorkspace.shared.notificationCenter.addObserver(self, selector: #selector(woke),
                                                         name: NSWorkspace.screensDidWakeNotification, object: nil)
        if !testing {
            // Do not intercept mouse input over the transparent part of the (much wider) web view.
            // NSEvent.mouseLocation reads only the cursor position, even on another app's desktop.
            let timer = Timer(timeInterval: 1.0 / 60.0, repeats: true) { [weak self] _ in self?.updatePointer() }
            monitor = timer
            RunLoop.main.add(timer, forMode: .common)
        }
        load()
        DispatchQueue.main.asyncAfter(deadline: .now() + (testing ? 15 : 25)) { [weak self] in
            guard let self = self else { return }
            if self.testing || self.regions.isEmpty { self.fail("HUD 未在规定时间内提交可点击区域") }
        }
    }

    func applicationDidChangeScreenParameters(_ notification: Notification) {
        guard let window = window, let screen = window.screen ?? NSScreen.main else { return }
        place(on: screen)
    }

    private func place(on screen: NSScreen) {
        let rect = screen.visibleFrame
        let width = min(rect.width, 540)
        let frame = NSRect(x: left ? rect.minX : rect.maxX-width, y: rect.minY, width: width, height: rect.height)
        if frame != window.frame { window.setFrame(frame, display: false) }
    }

    private func drag(to point: CGPoint) {
        guard let screen = NSScreen.screens.first(where: { $0.frame.contains(point) }) ?? window.screen else { return }
        left = point.x < screen.visibleFrame.midX
        place(on: screen)
        let y = Int(min(window.frame.height, max(0, window.frame.maxY - point.y)))
        web.evaluateJavaScript("window.__meshDragMoved(); window.meshDock?.(\(left),\(y))")
    }

    private func dock(_ side: Bool) {
        left = side
        if let screen = window.screen ?? NSScreen.main { place(on: screen) }
        web.evaluateJavaScript("window.meshDock?.(\(left))")
    }

    @objc private func woke() {
        guard let window = window else { return }
        if let screen = window.screen ?? NSScreen.main { place(on: screen) }
        if loaded { web.evaluateJavaScript("window.meshWake?.()") } else { load() }
    }

    private func hit(_ point: CGPoint) -> Bool {
        regions.contains { $0.contains(point) }
    }

    private func updatePointer() {
        let buttons = NSEvent.pressedMouseButtons
        if buttons != 0 { return }  // Keep the original mouse target until button-up.
        let cursor = NSEvent.mouseLocation
        let point = CGPoint(x: cursor.x - window.frame.minX, y: window.frame.maxY - cursor.y)
        applyHitTest(at: point)
    }

    private func applyHitTest(at point: CGPoint) {
        let ignore = !hit(point)
        if window.ignoresMouseEvents != ignore { window.ignoresMouseEvents = ignore }
    }

    private func setRegions(_ rows: [[String: Any]]) {
        let bounds = web.bounds
        regions = rows.prefix(256).compactMap { row in
            guard let x = row["x"] as? Double, let y = row["y"] as? Double,
                  let w = row["width"] as? Double, let h = row["height"] as? Double,
                  x.isFinite, y.isFinite, w.isFinite, h.isFinite, w > 0, h > 0 else { return nil }
            let rect = CGRect(x: x, y: y, width: w, height: h).intersection(bounds)
            return rect.isEmpty ? nil : rect
        }
        if frames && !regions.isEmpty && !window.isVisible {
            window.alphaValue = 0.02
            window.orderFrontRegardless()
        } else if !testing {
            updatePointer()
            if !regions.isEmpty && !window.isVisible { window.orderFrontRegardless() }
        }
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        let frame = message.frameInfo, origin = frame.securityOrigin
        guard message.name == "mesh", message.webView === web, frame.isMainFrame,
              origin.protocol == "http", origin.host == "127.0.0.1", origin.port == routes.port,
              web.url == routes.page, let body = message.body as? [String: Any],
              let event = body["type"] as? String else { return }
        switch event {
        case "regions":
            if let rows = body["rects"] as? [[String: Any]] { setRegions(rows) }
        case "drag":
            if window.pressed != nil { window.started = true }
        case "side":
            if let side = body["left"] as? Bool, side != left { dock(side) }
        case "open", "web":
            if !testing { openSession(body, direct: event == "open") }
        case "quit":
            if !testing { NSApp.terminate(nil) }
        default:
            break
        }
    }

    private func openSession(_ data: [String: Any], direct: Bool) {
        let workspace = NSWorkspace.shared
        let session = data["session"] as? String
        let fallback = routes.web(session, canvas: data["canvas"] as? String, node: data["node"] as? String)
        guard direct, let url = routes.thread(data["controller"] as? String, data["thread"] as? String, session: session),
              let app = workspace.urlForApplication(toOpen: url), Bundle(url: app)?.bundleIdentifier == "com.openai.codex" else {
            workspace.open(fallback)
            return
        }
        workspace.open([url], withApplicationAt: app, configuration: NSWorkspace.OpenConfiguration()) { _, error in
            if error != nil { DispatchQueue.main.async { workspace.open(fallback) } }
        }
    }

    private func load() {
        loaded = false
        web.load(URLRequest(url: routes.page, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 10))
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        decisionHandler(action.targetFrame?.isMainFrame == true && action.request.url == routes.page ? .allow : .cancel)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        loaded = true
        retries = 0
        if left { dock(left) }
        if frames {
            web.evaluateJavaScript("requestAnimationFrame(() => { window.__meshFrameSeen = true })")
        }
        if testing { probe() }
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { recover() }
    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) { recover() }
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) { recover() }

    private func recover() {
        if terminating { return }
        loaded = false
        setRegions([])
        guard retries < 3 else { return fail("无法加载本机悬浮栏") }
        retries += 1
        DispatchQueue.main.asyncAfter(deadline: .now()+1.5) { [weak self] in self?.load() }
    }

    private func fail(_ message: String) {
        guard !terminating else { return }
        terminating = true
        fputs("CLI Mesh: \(message)\n", stderr)
        if testing { exit(1) }
        NSWorkspace.shared.open(routes.base.appendingPathComponent("hud"))
        NSApp.terminate(nil)
    }

    // Hidden, isolated end-to-end check. No clicks or pointer movements are sent to other apps.
    private func probe() {
        let js = """
        (() => {
          const el=document.querySelector('\(probePhase == 3 ? ".panel" : "#home")');
          if(document.documentElement.dataset.ready!=='true'||!el) return null;
          const r=el.getBoundingClientRect();
          return [r.x+r.width/2,r.y+r.height/2,document.querySelectorAll('#rail .tree').length,
                  document.querySelectorAll('#rail .child').length,typeof window.meshDock==='function',
                  typeof window.meshWake==='function',!document.hidden && !!window.__meshFrameSeen];
        })()
        """
        web.evaluateJavaScript(js) { [weak self] result, _ in
            guard let self = self else { return }
            if let values = result as? [NSNumber], values.count == 7, !self.regions.isEmpty {
                let center = CGPoint(x: values[0].doubleValue, y: values[1].doubleValue)
                let blank = CGPoint(x: 1, y: 1)
                if self.hit(center) && (!self.frames || values[6].boolValue) {
                    guard !self.hit(blank), values[4].boolValue, values[5].boolValue, !self.window.isKeyWindow else {
                        return self.fail("空白区域、停靠函数或焦点校验失败")
                    }
                    if !self.frames {
                        self.applyHitTest(at: center)
                        guard !self.window.ignoresMouseEvents else { return self.fail("主入口点击校验失败") }
                        self.applyHitTest(at: blank)
                        guard self.window.ignoresMouseEvents else { return self.fail("空白区域点击穿透校验失败") }
                    }
                    switch self.probePhase {
                    case 0:
                        self.dock(true)
                    case 1, 2:
                        let left = self.probePhase == 1
                        guard let screen = self.window.screen, (center.x < self.web.bounds.midX) == left,
                              abs(left ? self.window.frame.minX - screen.visibleFrame.minX :
                                      self.window.frame.maxX - screen.visibleFrame.maxX) < 1 else {
                            return self.fail("左右停靠校验失败")
                        }
                        if left { self.dock(false) }
                        else { self.web.evaluateJavaScript("document.getElementById('home').click()") }
                    default:
                        self.finishProbe(values)
                        return
                    }
                    self.probePhase += 1
                }
            }
            DispatchQueue.main.asyncAfter(deadline: .now()+0.12) { [weak self] in self?.probe() }
        }
    }

    private func finishProbe(_ values: [NSNumber]) {
        let route = "00000000-0000-4000-8000-000000000000"
        let session = "codex_" + route.prefix(12)
        guard routes.thread("agy", route, session: session) == nil,
              routes.thread("codex", "invalid", session: session) == nil,
              routes.thread("codex", route, session: "other") == nil,
              routes.thread("codex", route, session: session)?.absoluteString == "codex://threads/" + route,
              routes.web("a&x=1", canvas: "c+1", node: "n/2").query ==
                "session=a%26x%3D1&canvas=c%2B1&node=n%2F2" else { return fail("路由校验失败") }
        let result = frames ? "frame=visible" : "blank=pass"
        print("HUD self-test OK: groups=\(values[2].intValue), children=\(values[3].intValue), " +
              "regions=\(regions.count), home=hit, panel=hit, dock=both, wake=ready, \(result)")
        exit(0)
    }
}

guard CommandLine.arguments.count >= 2, let port = Int(CommandLine.arguments[1]), (1...65535).contains(port) else { exit(2) }
let test = CommandLine.arguments.contains("--self-test") || CommandLine.arguments.contains("--frame-test")
let application = NSApplication.shared
let delegate = HUD(Routes(port: port), testing: test)
application.setActivationPolicy(test && !delegate.frames ? .prohibited : .accessory)
application.delegate = delegate
application.run()
