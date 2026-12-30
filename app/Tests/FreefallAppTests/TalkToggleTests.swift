import Foundation
import FreefallClient
import FreefallCore
import Testing
@testable import FreefallApp

private final class ToggleFakeMic: MicrophoneStreaming {
    var onChunk: ((Data) -> Void)?
    var onLevel: ((Double) -> Void)?
    var deviceID: UInt32?
    private(set) var starts = 0
    private(set) var stops = 0

    func start() throws { starts += 1 }
    func stop() { stops += 1 }
}

@MainActor
private func toggleState(_ mic: ToggleFakeMic) -> AppState {
    KeychainStore.service = "ai.freefall.talk-toggle-tests"
    let suite = "ai.freefall.app.talk-toggle-tests"
    let store = UserDefaults(suiteName: suite)!
    store.removePersistentDomain(forName: suite)
    let s = AppState(store: store, mic: mic)
    s.keyIsSaved = { _ in false }
    s.chatgptSignIn = .chatgpt
    s.agentAccounts = [.codex: .signedIn, .claude: .missing]
    s.speechModel = ""
    s.provider = "OpenAI"
    s.model = "gpt-6-luna"
    s.captureMode = .screen
    s.voiceOn = true
    s.muteAudioWhileListening = false  // never touch host audio in offline tests
    s.consent = Disclosure.Consent(accepted: Set(s.recipients(includeLive: true)))
    s.startAudioWatch = { _ in { } }
    s.readPermissions = { .init(screenRecording: true, accessibility: true, microphone: .allowed) }
    s.recordReadiness = { _ in }
    s.session = ClientSession(config: SessionConfig())
    s.status = .connected
    return s
}

@Suite(.serialized)
@MainActor
struct TalkToggleTests {
    @Test func toggleModeStartsOnFirstPressIgnoresReleaseAndStopsOnSecondPress() {
        let mic = ToggleFakeMic()
        let s = toggleState(mic)
        s.talkToggleMode = true

        s.talkKeyDown()
        #expect(s.listening)
        #expect(mic.starts == 1)

        // Releasing the key in toggle mode keeps listening
        s.talkKeyUp()
        #expect(s.listening)
        #expect(mic.stops == 0)

        // Second press stops and submits
        s.talkKeyDown()
        #expect(!s.listening)
        #expect(mic.stops == 1)
    }

    @Test func holdModeStopsOnKeyRelease() {
        let mic = ToggleFakeMic()
        let s = toggleState(mic)
        s.talkToggleMode = false

        s.talkKeyDown()
        #expect(s.listening)

        s.talkKeyUp()
        #expect(!s.listening)
        #expect(mic.stops == 1)
    }

    @Test func silencePauseClampsToValidRange() {
        let mic = ToggleFakeMic()
        let s = toggleState(mic)
        #expect(s.talkSilenceSeconds == 3.5)
        s.talkSilenceSeconds = 0.2
        #expect(s.talkSilenceSeconds == 1.5)
        s.talkSilenceSeconds = 20.0
        #expect(s.talkSilenceSeconds == 8.0)
    }
}
