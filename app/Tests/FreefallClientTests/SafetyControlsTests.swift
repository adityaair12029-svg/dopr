import Foundation
import FreefallCore
import Testing
@testable import FreefallClient

@Suite(.serialized)
struct SafetyControlsTests {
    private func driveConfig(autoConfirm: Bool? = nil) -> SessionConfig {
        var cfg = SessionConfig()
        cfg.mode = .drive
        cfg.autoConfirm = autoConfirm
        return cfg
    }

    @Test func autoConfirmApprovesWithoutShowingPill() {
        let overlay = OverlayController()
        let s = ClientSession(config: driveConfig(autoConfirm: true), overlay: overlay)
        s.confirm(ConfirmRequest(confirmID: "c_1", cmdID: "cmd_1", summary: "Click Send", countdown: 10))
        #expect(overlay.model.confirm == nil)
    }

    @Test func singleEscapeClearsActiveOverlayImmediately() {
        let overlay = OverlayController()
        let s = ClientSession(config: driveConfig(), overlay: overlay)
        overlay.model.set(state: .listening)
        overlay.model.say("Hello")
        s.escapePressed()
        #expect(overlay.model.state == .idle)
        #expect(overlay.model.bubble == nil)
    }

    @Test func talkGraceSuppressesTakeoverWhileSpeaking() {
        let s = ClientSession(config: driveConfig(), overlay: OverlayController())
        s.beginTalk()
        #expect(!s.acceptsTakeover)
        s.endAudio()
        #expect(!s.acceptsTakeover)
    }
}
