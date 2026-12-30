import AppKit
import FreefallCore
import SwiftUI
import Testing
@testable import FreefallApp

/// Public #3322: with a History search that matches nothing, Recent's
/// "See all" raised the same window with the search still on, so it showed
/// "No tasks match your search". See all now shows the whole list; the
/// footer's History button still keeps the search. The real History list and
/// command box run in off-screen windows (never ordered front). The footer's
/// History is pressed through its accessibility element; Recent sits in a
/// scroll view whose buttons an off-screen window does not expose, so the
/// test calls seeAll(), the function the See all button runs.
@MainActor
@Suite(.serialized) struct HistorySeeAllTests {
    static let today = Date()
    static let tasks = [
        TaskRecord(id: "1", title: "Open Calendar", state: "done", started: today, mode: "dryRun"),
        TaskRecord(id: "2", title: "Open Calendar", state: "done", started: today, mode: "dryRun"),
        TaskRecord(id: "3", title: "Draft notes", state: "done", started: today, mode: "dryRun"),
    ]

    func makeState(_ suite: String) throws -> (AppState, UserDefaults) {
        _ = NSApplication.shared
        let store = try #require(UserDefaults(suiteName: suite))
        store.removePersistentDomain(forName: suite)
        let state = AppState(store: store)
        state.keyIsSaved = { _ in true }
        state.chatgptSignIn = .missing
        state.status = .connected
        state.tasks = Self.tasks
        return (state, store)
    }

    /// The History list's rows (day headings and tasks) once SwiftUI has laid it out.
    func rows(in window: NSWindow) async throws -> Int {
        var count = -1
        for _ in 0..<50 {
            window.contentView?.layoutSubtreeIfNeeded()
            if let table = window.contentView.flatMap({ Self.first(NSTableView.self, in: $0) }) {
                count = table.numberOfRows
            }
            try await Task.sleep(for: .milliseconds(10))
        }
        return count
    }

    static func first<V: NSView>(_ type: V.Type, in view: NSView) -> V? {
        if let v = view as? V { return v }
        for sub in view.subviews { if let v = first(type, in: sub) { return v } }
        return nil
    }

    /// Presses the command box button with this title, as VoiceOver would.
    func press(_ title: String, in window: NSWindow) async throws {
        for _ in 0..<100 {
            // Recent sits in a scroll view measured after the first layout: the
            // box grows to its preferred size, as the app's popover does.
            if let host = window.contentViewController { window.setContentSize(host.preferredContentSize) }
            window.contentView?.layoutSubtreeIfNeeded()
            if let root = window.contentView, let button = Self.button(title, in: root) {
                let pressed: Bool? = button.accessibilityPerformPress?()
                #expect(pressed == true)
                return
            }
            try await Task.sleep(for: .milliseconds(10))
        }
        Issue.record("no \(title) button in the command box")
        throw CancellationError()
    }

    /// SwiftUI's accessibility nodes answer the NSAccessibility methods
    /// without being NSAccessibilityProtocol in Swift: asked through AnyObject.
    static func button(_ title: String, in element: AnyObject) -> AnyObject? {
        let role: NSAccessibility.Role? = element.accessibilityRole?()
        let label: String? = element.accessibilityLabel?()
        let name: String? = element.accessibilityTitle?()
        if role == .button, label == title || name == title { return element }
        let children: [Any] = element.accessibilityChildren?() ?? []
        for child in children {
            if let hit = button(title, in: child as AnyObject) { return hit }
        }
        return nil
    }

    @Test func seeAllShowsTheWholeListAndTheFooterHistoryKeepsTheSearch() async throws {
        let suite = "ai.freefall.history-see-all-tests"
        let (state, store) = try makeState(suite)
        var opened = 0
        // Accessibility on, as VoiceOver turns it on: SwiftUI builds the button elements.
        let boxView = PopoverView(state: state, openHistory: { opened += 1 }, maximumHeight: 900)
        let boxHost = NSHostingController(rootView: boxView.environment(\.accessibilityEnabled, true))
        boxHost.sizingOptions = [.preferredContentSize]
        boxHost.view.setFrameSize(boxHost.preferredContentSize)  // as PopoverView.makeController()
        let box = NSWindow(contentViewController: boxHost)
        let history = NSWindow(contentViewController: NSHostingController(
            rootView: HistoryView(state: state, query: "no such task")))
        defer {
            box.orderOut(nil)
            history.orderOut(nil)
            store.removePersistentDomain(forName: suite)
        }
        let filtered = try await rows(in: history)
        #expect(filtered == 0, "the search hides every task")

        try await press("History", in: box)
        #expect(opened == 1)
        let afterHistory = try await rows(in: history)
        #expect(afterHistory == 0, "the footer's History keeps the search")

        boxView.seeAll()
        #expect(opened == 2)
        // One day heading and three tasks, the two runs with the same title included.
        let afterSeeAll = try await rows(in: history)
        #expect(afterSeeAll == 4, "See all shows the whole list")
        #expect(!state.historyShowAll, "asked once, not again the next time History opens")
    }

    /// History not open yet: See all's request waits for it, and is used once.
    @Test func seeAllBeforeHistoryOpensShowsTheWholeListOnce() async throws {
        let suite = "ai.freefall.history-see-all-tests-2"
        let (state, store) = try makeState(suite)
        state.historyShowAll = true
        let history = NSWindow(contentViewController: NSHostingController(
            rootView: HistoryView(state: state, query: "no such task")))
        defer {
            history.orderOut(nil)
            store.removePersistentDomain(forName: suite)
        }
        let shown = try await rows(in: history)
        #expect(shown == 4, "See all shows the whole list")
        #expect(!state.historyShowAll)
    }
}
