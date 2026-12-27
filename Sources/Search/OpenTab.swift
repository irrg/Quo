import Foundation
import WebKit

// Shared by the external link handler and the global launcher.
extension Browser {
    /// Which page an address is: its history identity once tracking
    /// parameters are out, as Copy Clean Link takes them out, so the
    /// #section doesn't count. Nil for no address.
    static func pageKey(_ url: URL?) -> String? {
        guard let url else { return nil }
        let cleaned = CleanLink.clean(url)
        // Preserve Quo's trailing-slash matching for web pages, without
        // changing a slash inside the query or merging history records.
        if cleaned.hasDirectoryPath, ["http", "https"].contains(cleaned.scheme?.lowercased() ?? ""),
           var parts = URLComponents(url: cleaned, resolvingAgainstBaseURL: false) {
            var path = parts.percentEncodedPath
            while path.last == "/" { path.removeLast() }
            parts.percentEncodedPath = path
            if let bare = parts.url { return History.identity(for: bare) }
        }
        return History.identity(for: cleaned)
    }

    /// Whether `tab` is on `page` (pageKey), or asked for it and was
    /// redirected. `built`, not `web`, so looking never wakes a sleeping tab.
    static func shows(page: String?, in tab: Tab) -> Bool {
        guard let page else { return false }
        if pageKey(tab.address) == page { return true }
        guard let asked = tab.built?.backForwardList.currentItem?.initialURL, pageKey(asked) == page else { return false }
        return !stoppedToSignIn(asked, at: tab.address)
    }

    /// Whether the redirect from `asked` ended on a sign-in page: one whose
    /// address says so, or carries the page asked for to go back to. That tab
    /// doesn't have the page, and you may have signed in elsewhere since, so
    /// the link is asked for again.
    static func stoppedToSignIn(_ asked: URL, at here: URL?) -> Bool {
        guard let here, let parts = URLComponents(url: here, resolvingAgainstBaseURL: false) else { return false }
        let words = ((parts.host ?? "") + "/" + parts.path).lowercased()
            .replacingOccurrences(of: "[-_](in|on)\\b", with: "$1", options: .regularExpression)
            .split { !$0.isLetter && !$0.isNumber }.map(String.init)
        let signs: Set<String> = ["login", "logon", "signin", "signon", "sso", "auth", "oauth", "oauth2", "authorize",
                                  "authenticate", "saml", "saml2", "servicelogin"]
        if words.contains(where: signs.contains) { return true }
        // Its path alone: "/" would be in any address.
        guard asked.path.count > 1 else { return false }
        return parts.queryItems?.contains { $0.value?.contains(asked.path) == true } == true
    }

    /// Where a tab on the page of `url` goes for it: its own address with
    /// the link's #section, when the link has another one. Nil when it is
    /// there already, or the link names no section.
    static func section(_ url: URL, from here: URL?) -> URL? {
        guard let here, let wanted = URLComponents(url: url, resolvingAgainstBaseURL: false)?.percentEncodedFragment,
              !wanted.isEmpty, var parts = URLComponents(url: here, resolvingAgainstBaseURL: false),
              parts.percentEncodedFragment != wanted
        else { return nil }
        parts.percentEncodedFragment = wanted
        return parts.url
    }

    /// Prefer the visible page and never reuse a private or automated tab.
    func openTab(for url: URL) -> Tab? {
        guard !isPopup else { return nil }
        let page = Browser.pageKey(url)
        func matches(_ tab: Tab) -> Bool {
            !tab.shy && !tab.bench && !tab.agent && Browser.shows(page: page, in: tab)
        }
        if let active, matches(active) { return active }
        return tabs.first(where: matches)
    }
}

extension Tab {
    /// To the #section `url` names, when it is another of the page this
    /// tab has (Browser.section): moved in the page, as a click on one of
    /// its own links moves it, and not loaded again, which would leave the
    /// title blank. Asleep, it wakes on that section.
    func goToSection(of url: URL) {
        guard let there = Browser.section(url, from: address) else { return }
        guard let built, !asleep,
              let section = URLComponents(url: there, resolvingAgainstBaseURL: false)?.percentEncodedFragment
        else { return go(to: there) }
        // `address` is where the tab is going, maybe not there yet: the
        // section, which can hold a key, is never given to the page before,
        // nor the load under way stopped for it. Sent there instead.
        let page = there.absoluteString.prefix { $0 != "#" }
        built.callAsyncJavaScript("""
            if (location.href.split('#')[0] !== page) return false;
            location.hash = section;
            return true;
            """, arguments: ["section": "#" + section, "page": String(page)], in: nil, in: .defaultClient) { [weak self] result in
            if (try? result.get()) as? Bool == true { return }
            // Gone somewhere else meanwhile: that is left alone.
            guard let self, Browser.pageKey(address) == Browser.pageKey(there) else { return }
            go(to: there)
        }
    }
}
