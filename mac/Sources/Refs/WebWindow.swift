import AppKit
import WebKit

/// The screens that are not native yet (triage queues, batch import, the
/// sidebar page, settings, the first-run screens) are the engine's own web
/// page, shown in a window of this app. One window, reused; closing it
/// reloads the library, since those screens change it.
final class WebWindowController: NSWindowController, NSWindowDelegate, WKUIDelegate, WKNavigationDelegate {
    private static var shared: WebWindowController?
    private let web: WKWebView

    static func show(view: String) {
        let controller = shared ?? WebWindowController()
        shared = controller
        // By its loopback address: plain HTTP to a name (refs.localhost) is refused inside an app.
        var parts = URLComponents(url: Engine.shared.base, resolvingAgainstBaseURL: false)!
        parts.path = "/"
        parts.fragment = "v=\(view)"
        controller.web.load(URLRequest(url: parts.url!))
        controller.window?.title = "refs — \(view) (web)"
        controller.window?.makeKeyAndOrderFront(nil)
    }

    /// What the page shows, for the script runner: its address and how much text it has drawn.
    static func describe() async -> String {
        guard let web = shared?.web else { return "no web window" }
        let text = (try? await web.evaluateJavaScript("document.title + ' | ' + location.hash + ' | ' + document.body.innerText.length + ' chars | ' + (document.querySelector('#list')?.innerText ?? '').slice(0, 80).replace(/\\n/g, ' / ')")) as? String
        return "\(web.url?.absoluteString ?? "-") | \(text ?? "no answer")"
    }

    private init() {
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1240, height: 800),
                              styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.backgroundColor = Theme.bg
        web = WKWebView(frame: window.contentView!.bounds, configuration: WKWebViewConfiguration())
        super.init(window: window)
        window.delegate = self
        web.autoresizingMask = [.width, .height]
        web.uiDelegate = self
        web.navigationDelegate = self
        web.setValue(false, forKey: "drawsBackground")       // no white flash before the page paints
        window.contentView?.addSubview(web)
        window.setFrameAutosaveName("web")
        window.center()
    }
    required init?(coder: NSCoder) { fatalError() }

    func windowWillClose(_ notification: Notification) {
        web.loadHTMLString("", baseURL: nil)                  // let go of the page (and its polling)
        Library.shared.dropCollectionCache()
        Library.shared.loadSidebar()
        Library.shared.loadLibraryRoot()
        Library.shared.search(keep: Library.shared.current?.id)
    }

    // Links that leave refs (a paper's page, the proxy, obsidian://) open where they belong.
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url else { decisionHandler(.cancel); return }
        let own = url.host == Engine.shared.pageBase.host || url.host == Engine.shared.base.host || url.scheme == "about"
        if own { decisionHandler(.allow) } else { NSWorkspace.shared.open(url); decisionHandler(.cancel) }
    }

    // window.open: a PDF opens in the viewer; anything else (the bookmarklet
    // page, a publisher's page) in the browser.
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration, for action: WKNavigationAction,
                 windowFeatures: WKWindowFeatures) -> WKWebView? {
        guard let url = action.request.url else { return nil }
        if url.path == "/file", let path = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems?.first(where: { $0.name == "path" })?.value {
            PDFWindowController.open(path: path, title: (path as NSString).lastPathComponent)
        } else {
            NSWorkspace.shared.open(url)
        }
        return nil
    }

    // The page's alert, confirm and prompt.
    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.runModal()
        completionHandler()
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let parts = message.components(separatedBy: "\n\n")
        completionHandler(Library.shared.confirm(parts[0], parts.dropFirst().joined(separator: "\n\n")))
    }

    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping (String?) -> Void) {
        let alert = NSAlert()
        alert.messageText = prompt
        let input = NSTextField(frame: NSRect(x: 0, y: 0, width: 320, height: 24))
        input.stringValue = defaultText ?? ""
        alert.accessoryView = input
        alert.addButton(withTitle: "OK")
        alert.addButton(withTitle: "Cancel")
        alert.window.initialFirstResponder = input
        completionHandler(alert.runModal() == .alertFirstButtonReturn ? input.stringValue : nil)
    }

    // A file input (a .bib for batch import).
    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = parameters.allowsDirectories
        completionHandler(panel.runModal() == .OK ? panel.urls : nil)
    }
}
