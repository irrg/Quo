import AppKit
import XCTest
@testable import Search

@MainActor
final class LittleWindowFrameTests: XCTestCase {
    override class func setUp() {
        setenv("SEARCH_PROBE", "little-window-frame-\(getpid())", 1)
        super.setUp()
    }

    override func setUp() async throws {
        _ = NSApplication.shared
        NSApp.setActivationPolicy(.prohibited)
    }

    private func preview(for browser: Browser) throws -> (LittleWindow, NSWindow) {
        LittleWindow.show(try XCTUnwrap(URL(string: "about:blank")), for: browser, front: false)
        let little = try XCTUnwrap(LittleWindow.all.last)
        let window = try XCTUnwrap(NSApp.window(withWindowNumber: little.windowNumber))
        return (little, window)
    }

    func testClosedPreviewCannotReturnWhenDisplaysChange() throws {
        let browser = Browser(record: WindowRecord())
        let (little, window) = try preview(for: browser)
        // Retain the native window across close, then simulate a late
        // order-in. Keep it transparent even if the regression returns.
        XCTAssertNotNil(little.tab.built)
        window.contentView?.layoutSubtreeIfNeeded()
        window.alphaValue = 0
        window.ignoresMouseEvents = true
        defer { window.orderOut(nil) }
        XCTAssertFalse(window.isRestorable)
        little.close()
        XCTAssertNil(LittleWindow.owning(window))
        XCTAssertNil(little.tab.built)
        little.front()
        XCTAssertNotEqual(LittleWindow.fronted, little.tab.id)
        NotificationCenter.default.post(name: NSApplication.didChangeScreenParametersNotification, object: NSApp)
        window.contentView?.layoutSubtreeIfNeeded()
        window.orderFront(nil)
        XCTAssertFalse(window.isVisible)
        XCTAssertNil(window.contentView)
        XCTAssertNil(little.tab.built)
    }

    func testBackgroundPlaceholdersStayOutOfTheSwitcherAcrossWakeAndCloseWithTheirOpener() throws {
        let browser = Browser(record: WindowRecord())
        let (little, _) = try preview(for: browser)
        defer { little.close() }
        let before = LittleWindow.stacked
        var children: [Tab] = []
        for text in ["", "about:blank", "about:blank#waiting"] {
            let child = Tab()
            browser.prepare(child)
            if !text.isEmpty { child.setAddressOptimistically(try XCTUnwrap(NSURL(string: text)) as URL) }
            XCTAssertNotNil(little.openChild(child, for: browser, clicked: false))
            children.append(child)
        }
        let workspace = NSWorkspace.shared.notificationCenter
        workspace.post(name: NSWorkspace.willSleepNotification, object: NSWorkspace.shared)
        NotificationCenter.default.post(name: NSApplication.didChangeScreenParametersNotification, object: NSApp)
        workspace.post(name: NSWorkspace.didWakeNotification, object: NSWorkspace.shared)
        XCTAssertEqual(LittleWindow.stacked, before)
        XCTAssertTrue(children.allSatisfy { $0.built != nil })
        little.close()
        XCTAssertTrue(children.allSatisfy { $0.built == nil })
        XCTAssertEqual(LittleWindow.stacked, before.filter { $0 != little.tab.id })
    }

    private final class HiddenBrowserWindow: NSWindow {
        override func makeKeyAndOrderFront(_ sender: Any?) {}
    }

    func testKeptPreviewCannotReclaimItsPageOrTransferItTwice() throws {
        let browser = Browser(record: WindowRecord())
        let host = HiddenBrowserWindow(contentRect: .zero, styleMask: .borderless, backing: .buffered, defer: false)
        host.isReleasedWhenClosed = false
        browser.window = host
        Browsers.becameKey(browser)
        defer { Browsers.discard(browser) }
        let (little, window) = try preview(for: browser)
        let page = little.tab.web
        window.contentView?.layoutSubtreeIfNeeded()
        little.keep()
        let stage = StageView(frame: host.frame)
        host.contentView = stage
        stage.show(page)
        // A second request or a late layout must leave the page in the row.
        little.keep()
        window.contentView?.layoutSubtreeIfNeeded()
        XCTAssertNil(window.contentView)
        XCTAssertNil(LittleWindow.owning(window))
        XCTAssertEqual(browser.tabs.filter { $0 === little.tab }.count, 1)
        XCTAssertTrue(browser.active?.built === page)
        XCTAssertTrue(page.window === host)
    }

    func testPreviewRemembersItsSizeAndPositionAfterClosing() throws {
        let saved = Store.settings.object(forKey: LittleWindow.frameKey)
        defer { Store.settings.set(saved, forKey: LittleWindow.frameKey) }
        Store.settings.removeObject(forKey: LittleWindow.frameKey)
        let browser = Browser(record: WindowRecord())
        let (first, window) = try preview(for: browser)
        let screen = try XCTUnwrap(NSScreen.main).visibleFrame
        let wanted = NSRect(x: screen.minX + 40, y: screen.minY + 50, width: 620, height: 460)
        window.setFrame(wanted, display: false)
        first.close()

        let (second, reopened) = try preview(for: browser)
        defer { second.close() }
        XCTAssertEqual(reopened.frame, wanted)
    }

    func testPreviewRestoresSavedFrameAndRejectsAnUnavailableScreen() throws {
        let saved = Store.settings.object(forKey: LittleWindow.frameKey)
        defer { Store.settings.set(saved, forKey: LittleWindow.frameKey) }
        let browser = Browser(record: WindowRecord())
        let screen = try XCTUnwrap(NSScreen.main).visibleFrame
        let wanted = NSRect(x: screen.minX + 60, y: screen.minY + 70, width: 650, height: 480)
        Store.settings.set(NSStringFromRect(wanted), forKey: LittleWindow.frameKey)
        let (first, restored) = try preview(for: browser)
        XCTAssertEqual(restored.frame, wanted)
        first.close()

        for frame in [NSRect(x: -30000, y: -30000, width: 650, height: 480),
                      NSRect(x: 60, y: 70, width: 10, height: 10)] {
            Store.settings.set(NSStringFromRect(frame), forKey: LittleWindow.frameKey)
            let (little, window) = try preview(for: browser)
            XCTAssertEqual(window.frame.size, LittleWindow.firstSize)
            XCTAssertTrue(screen.intersects(window.frame))
            little.close()
        }
    }

    func testPreviewSavesResizeBeforeItCloses() throws {
        let saved = Store.settings.object(forKey: LittleWindow.frameKey)
        defer { Store.settings.set(saved, forKey: LittleWindow.frameKey) }
        let browser = Browser(record: WindowRecord())
        let (little, window) = try preview(for: browser)
        defer { little.close() }
        let screen = try XCTUnwrap(NSScreen.main).visibleFrame
        let wanted = NSRect(x: screen.minX + 80, y: screen.minY + 90, width: 700, height: 500)
        window.setFrame(wanted, display: false)
        little.windowDidEndLiveResize(Notification(name: NSWindow.didEndLiveResizeNotification, object: window))
        XCTAssertEqual(Store.settings.string(forKey: LittleWindow.frameKey), NSStringFromRect(wanted))
        let (second, reopened) = try preview(for: browser)
        defer { second.close() }
        XCTAssertEqual(reopened.frame, wanted)
    }
}
