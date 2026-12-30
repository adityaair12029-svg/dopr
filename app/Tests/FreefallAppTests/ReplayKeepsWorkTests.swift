import Foundation
import Testing
@testable import FreefallApp
@testable import FreefallClient
@testable import FreefallCore

/// History's "Replay in Dry-run" changes the mode, and a mode change closes
/// the session: with a task running or queued, that stopped them (public #3244).
@MainActor
@Suite(.serialized) struct ReplayKeepsWorkTests {
    func makeState(_ mode: InputMode, _ suite: String) -> AppState {
        KeychainStore.service = "ai.freefall.replay-keeps-work-tests"
        let store = UserDefaults(suiteName: suite)!
        store.removePersistentDomain(forName: suite)
        let s = AppState(store: store)
        s.keyIsSaved = { _ in false }
        s.ensureBrain = { _, _ in }  // no real brain
        s.mode = mode
        var config = SessionConfig()
        config.mode = mode
        s.session = ClientSession(config: config)
        s.status = .connected
        return s
    }

    func task(_ id: String, _ state: String) -> TaskRecord {
        TaskRecord(id: id, title: id, state: state, started: Date(), mode: "background")
    }

    @Test(arguments: ["active", "queued"])
    func replayDoesNotStopUnfinishedWork(state unfinished: String) {
        let s = makeState(.background, "ai.freefall.app.replay-tests-\(unfinished)")
        s.tasks = [task("finished", "done"), task("running", unfinished)]
        let session = s.session

        s.replayInDryRun("finished")

        #expect(s.tasks.map(\.state) == ["done", unfinished])
        #expect(s.mode == .background)
        #expect(s.session === session)
    }

    @Test func replayStillSwitchesToDryRunWhenIdle() {
        let s = makeState(.background, "ai.freefall.app.replay-tests-idle")
        s.tasks = [task("finished", "done")]

        #expect(!s.replayWouldStopWork)
        s.replayInDryRun("finished")

        #expect(s.mode == .dryRun)
    }

    @Test func aDryRunSessionCanQueueAReplay() {
        let s = makeState(.dryRun, "ai.freefall.app.replay-tests-dry")
        s.tasks = [task("running", "active")]

        #expect(!s.replayWouldStopWork)
    }
}
