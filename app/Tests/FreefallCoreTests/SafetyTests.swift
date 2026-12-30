import Foundation
import Testing
@testable import FreefallCore

@Suite struct SafetyTests {
    @Test func sessionClockPlacesHostTimesOnItsOwnClock() throws {
        // ScreenCaptureKit's displayTime is in host ticks; the brain compares
        // it with a command's `at`, which is this clock.
        let start = DispatchTime.now().uptimeNanoseconds
        let clock = SessionClock(startNanos: start)
        #expect(clock.at(uptimeNanos: start + 1_500_000_000) == 1.5)
        #expect(clock.at(uptimeNanos: start - 1) == nil)
        let before = clock.now()
        let captured = try #require(clock.at(hostTicks: mach_absolute_time()))
        let after = clock.now()
        #expect(captured >= before - 0.001 && captured <= after + 0.001)
    }

    @Test func escapeTwiceWithinOneSecond() {
        var k = KillSwitch()
        let first = k.onEscape(at: 1.0)
        let second = k.onEscape(at: 1.8)
        #expect(!first)
        #expect(second)
        #expect(k.stopped)
        var k2 = KillSwitch()
        let a = k2.onEscape(at: 1.0)
        let b = k2.onEscape(at: 2.5)
        #expect(!a && !b)
        #expect(!k2.stopped)
    }

    /// Feed a sequence of inputs, return the decisions.
    func run(_ a: inout InputArbiter, _ events: [(ObservedInput, Bool)]) -> [InputArbiter.Decision] {
        events.map { a.observe($0.0, agentBusy: $0.1) }
    }

    @Test func arbiterIgnoresOwnTaggedEvents() {
        var a = InputArbiter()
        let d = run(&a, [(ObservedInput(kind: .mouseDown, userData: Freefall.eventTag, time: 1), true)])
        #expect(d == [.ignore])
        #expect(a.lastUserInput == nil)
    }

    @Test func arbiterInterruptsOnUserInputOnlyWhenBusy() {
        var a = InputArbiter()
        let d = run(&a, [
            (ObservedInput(kind: .keyDown, keyCode: 0, time: 1), false),
            (ObservedInput(kind: .keyDown, keyCode: 0, time: 2), true),
            (ObservedInput(kind: .mouseDown, time: 3), true),
            (ObservedInput(kind: .scroll, time: 4), true),
            (ObservedInput(kind: .keyUp, keyCode: 0, time: 5), true),
        ])
        #expect(d == [.ignore, .interrupt, .interrupt, .interrupt, .ignore])
        #expect(a.idleFor(now: 6) == 1)
    }

    // Karabiner-Elements posts untagged flagsChanged events that repeat the
    // current modifier state when the frontmost app changes (#371).
    @Test func flagsChangedWithoutAStateChangeDoesNotInterrupt() {
        let shift: UInt64 = 0x20000
        var a = InputArbiter()
        let d = run(&a, [
            (ObservedInput(kind: .flagsChanged, time: 1, flags: 0), true),
            (ObservedInput(kind: .flagsChanged, time: 1.1, flags: 0), true),
            (ObservedInput(kind: .flagsChanged, time: 2, flags: shift), false),
            (ObservedInput(kind: .flagsChanged, time: 3, flags: shift), true),
        ])
        #expect(d == [.ignore, .ignore, .ignore, .ignore])
        #expect(a.idleFor(now: 3) == 1)
        // A real key still takes over after the noise.
        #expect(a.observe(ObservedInput(kind: .keyDown, keyCode: 0, time: 4), agentBusy: true) == .interrupt)
    }

    @Test func realModifierPressOrReleaseStillTakesOver() {
        let shift: UInt64 = 0x20000, command: UInt64 = 0x100000
        var a = InputArbiter()
        let d = run(&a, [
            (ObservedInput(kind: .flagsChanged, time: 1, flags: shift), true),          // press shift
            (ObservedInput(kind: .flagsChanged, time: 2, flags: shift | command), true), // add command while holding shift
            (ObservedInput(kind: .flagsChanged, time: 3, flags: shift), true),          // release command
            (ObservedInput(kind: .flagsChanged, time: 4, flags: 0), true),              // release shift
        ])
        #expect(d == [.interrupt, .interrupt, .interrupt, .interrupt])
    }

    @Test func modifierHeldBeforeTheRunThenReleasedTakesOver() {
        let option: UInt64 = 0x80000
        var a = InputArbiter()
        #expect(a.observe(ObservedInput(kind: .flagsChanged, time: 1, flags: option), agentBusy: false) == .ignore)
        // A remapper repeating the held state mid-run is not a takeover.
        #expect(a.observe(ObservedInput(kind: .flagsChanged, time: 2, flags: option), agentBusy: true) == .ignore)
        // Letting go of the key is.
        #expect(a.observe(ObservedInput(kind: .flagsChanged, time: 3, flags: 0), agentBusy: true) == .interrupt)
    }

    @Test func ownTaggedModifierEventsDoNotMoveTheKnownState() {
        let command: UInt64 = 0x100000
        var a = InputArbiter()
        #expect(a.observe(ObservedInput(kind: .flagsChanged, userData: Freefall.eventTag, time: 1, flags: command), agentBusy: true) == .ignore)
        #expect(a.lastFlags == 0)
        // An untagged event that repeats the state before ours is still no change.
        #expect(a.observe(ObservedInput(kind: .flagsChanged, time: 2, flags: 0), agentBusy: true) == .ignore)
        // The user pressing command is a change.
        #expect(a.observe(ObservedInput(kind: .flagsChanged, time: 3, flags: command), agentBusy: true) == .interrupt)
    }

    @Test func flagsChangedWithoutKnownStateStillInterrupts() {
        var a = InputArbiter()
        #expect(a.observe(ObservedInput(kind: .flagsChanged, time: 1), agentBusy: true) == .interrupt)
    }

    @Test func smallMouseJitterDoesNotInterrupt() {
        var a = InputArbiter()
        let d = run(&a, [
            (ObservedInput(kind: .mouseMove, time: 1.0), true),
            (ObservedInput(kind: .mouseMove, time: 1.5), true),
            (ObservedInput(kind: .mouseMove, time: 1.55), true),
            (ObservedInput(kind: .mouseMove, time: 1.6), true),
        ])
        #expect(d == [.ignore, .ignore, .ignore, .interrupt])
    }

    @Test func escapeTwiceKillsEvenWhenIdle() {
        var a = InputArbiter()
        let esc = Keys.escapeKeyCode
        let d = run(&a, [
            (ObservedInput(kind: .keyDown, keyCode: esc, time: 1.0), false),
            (ObservedInput(kind: .keyDown, keyCode: esc, time: 1.4), false),
        ])
        #expect(d == [.ignore, .killAll])
    }

    @Test func staleTargets() {
        var h = FrameHistory(staleMs: 1500)
        h.record(seq: 1, ts: 0.0, changedRect: nil)
        h.record(seq: 2, ts: 1.0, changedRect: [0, 0, 100, 100])
        // young command: never stale
        #expect(!h.isStale(seq: 1, now: 1.0))
        // old, and the screen changed since: stale
        #expect(h.isStale(seq: 1, now: 2.0))
        // old, but the change is far from the target: still fresh
        #expect(!h.isStale(seq: 1, now: 2.0, point: (900, 700)))
        #expect(h.isStale(seq: 1, now: 2.0, point: (120, 120)))
        // newest frame, nothing changed since
        #expect(!h.isStale(seq: 2, now: 9.0))
        // unknown seq or none: keep
        #expect(!h.isStale(seq: 99, now: 9.0))
        #expect(!h.isStale(seq: nil, now: 9.0))
    }

    @Test func changesAlignedWithTheTargetKeepTheBoundingBoxGuard() {
        for rects in [
            [[620, 0, 40, 40], [620, 760, 40, 40]],  // column
            [[0, 352, 40, 40], [1240, 448, 40, 40]],  // row, including radius boundary
            [[0, 0, 40, 40], [1240, 760, 40, 40], [950, 400, 40, 40]],
            [[0, 0, 20, 20], [1200]],  // malformed detail
            [],  // incomplete detail for a nonempty change
        ] {
            var h = FrameHistory()
            h.record(seq: 1, ts: 0, changedRect: nil)
            h.record(seq: 2, ts: 1, changedRect: [0, 0, 1280, 800], changedRects: rects)
            #expect(h.isStale(seq: 1, now: 2, point: (640, 400)))
        }
    }

    @Test func farApartChangesDoNotMakeTheSpaceBetweenThemStale() {
        // Only the target, its row or its column makes it stale (#3212).
        var h = FrameHistory(staleMs: 1500)
        h.record(seq: 1, ts: 0.0, changedRect: nil)
        h.record(seq: 2, ts: 1.0, changedRect: [0, 0, 1280, 800], changedRects: [[0, 0, 40, 40], [1240, 760, 40, 40]])
        #expect(!h.isStale(seq: 1, now: 2.0, point: (640, 400)))
        #expect(h.isStale(seq: 1, now: 2.0, point: (60, 60)))
        #expect(h.isStale(seq: 1, now: 2.0, point: (1220, 740)))
        #expect(h.isStale(seq: 1, now: 2.0))
    }

    /// A click planned on frame 1, then one frame in which `areas` changed.
    /// `box` is the box around them unless given.
    func stale(_ point: (x: Int, y: Int), _ areas: [[Int]], box: [Int]? = nil) -> Bool {
        let x = areas.map { $0[0] }.min()!, y = areas.map { $0[1] }.min()!
        let around = [x, y, areas.map { $0[0] + $0[2] }.max()! - x, areas.map { $0[1] + $0[3] }.max()! - y]
        var h = FrameHistory()
        h.record(seq: 1, ts: 0, changedRect: nil)
        h.record(seq: 2, ts: 1, changedRect: box ?? around, changedRects: areas)
        return h.isStale(seq: 1, now: 9, point: point)
    }

    static let farClock = [1180, 700, 40, 12]

    /// The cases from the review of #2890. Main refuses all of them.
    @Test func changesBesideTheTargetOrItsRowAndColumnMakeItStale() {
        #expect(stale((100, 100), [[115, 115, 10, 10]]))
        #expect(stale((100, 100), [[115, 115, 9, 9]]))
        #expect(stale((100, 100), [[140, 140, 5, 5]]))
        #expect(stale((100, 100), [[140, 140, 5, 5], Self.farClock]))
        let corners = [[0, 0, 40, 40], [1240, 760, 40, 40]]
        #expect(!stale((640, 400), corners))
        for change in [[940, 413, 160, 12], [940, 416, 160, 12], [940, 376, 160, 12], [652, 100, 12, 20]] {
            #expect(stale((640, 400), corners + [change]), "\(change)")
        }
    }

    @Test func areasThatDoNotFillTheBoxLeaveTheDecisionToTheBox() {
        #expect(stale((640, 400), [[0, 0, 40, 40], [1240, 0, 40, 40]], box: [0, 0, 1280, 800]))
        #expect(stale((640, 400), [[600, 360, 5, 5]], box: [600, 360, 80, 80]))
    }

    /// Known limit, as on main. Frame pixels from the report in #3212: Gmail's
    /// dark theme blinks a 5x7 light 16 px left of and 15 px above Compose.
    @Test func aBlinkingLightBesideTheTargetStillMakesItStale() {
        #expect(stale((126, 95), [[105, 73, 5, 7]]))
        #expect(stale((126, 95), [[105, 73, 5, 7], Self.farClock]))
    }

    /// The Gmail case from the review: the avatar and the Inbox count
    /// change, and the click is on Compose or on the message body. The review
    /// gave no coordinates; these are examples.
    @Test func theAvatarAndTheInboxCountDoNotMakeOtherTargetsStale() {
        let avatar = [1230, 40, 30, 30], count = [200, 430, 20, 12]
        #expect(!stale((126, 95), [avatar, count]))
        #expect(!stale((1170, 410), [avatar, count]))
        #expect(stale((1240, 410), [avatar, count]))  // under the avatar
        #expect(stale((1170, 436), [avatar, count]))  // level with the count
    }

    @Test func aChangedControlOrAScrolledRowMakesTheTargetStale() {
        #expect(stale((300, 400), [[292, 392, 16, 16], Self.farClock]))  // the checkbox itself
        #expect(stale((300, 400), [[330, 394, 200, 12], Self.farClock]))  // its label, after the list moved
        #expect(stale((300, 400), [[200, 380, 600, 40], Self.farClock]))  // the whole row
    }

    /// Known limit: cards reflow, the switch at the bottom right looks the
    /// same, and only the title and text at the top left changed.
    @Test func aLabelFarFromItsControlIsNotCheckedForTheClick() {
        let cards = [[416, 316, 70, 14], [416, 340, 180, 12], [416, 516, 70, 14], [840, 316, 70, 14]]
        #expect(!stale((770, 436), cards))
        #expect(stale((770, 346), cards))  // a switch level with its label
    }

    @Test func withoutSeparateRectsTheBoundingBoxStillDecides() {
        var h = FrameHistory(staleMs: 1500)
        h.record(seq: 1, ts: 0.0, changedRect: nil)
        h.record(seq: 2, ts: 1.0, changedRect: [0, 0, 1280, 800])
        #expect(h.isStale(seq: 1, now: 2.0, point: (640, 400)))
    }

    @Test func heartbeatsNeverMakeACommandStale() {
        var h = FrameHistory(staleMs: 1500)
        h.record(seq: 1, ts: 0.0, changedRect: [0, 0, 872, 576])
        h.record(seq: 2, ts: 1.0, changedRect: [])  // heartbeat: same picture
        h.record(seq: 3, ts: 2.0, changedRect: [])
        #expect(!h.isStale(seq: 1, now: 3.0, point: (100, 100)))
        h.record(seq: 4, ts: 2.5, changedRect: nil)  // unknown region still counts
        #expect(h.isStale(seq: 1, now: 3.0, point: (100, 100)))
    }
}
