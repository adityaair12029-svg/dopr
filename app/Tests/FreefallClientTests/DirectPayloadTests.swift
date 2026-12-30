import Foundation
import Testing
@testable import FreefallClient
import FreefallCore

@Suite struct DirectPayloadTests {
    private final class Probe: Encodable {
        var paths: [[String]] = []

        func encode(to encoder: Encoder) throws {
            paths.append(encoder.codingPath.map(\.stringValue))
            try InputTextAppend(text: "one / 二", replay: true).encode(to: encoder)
        }
    }

    @Test func sendEncodesThePayloadOnceInsideData() throws {
        var config = SessionConfig()
        config.mode = .dryRun
        config.captureEnabled = false
        config.inputTap = false
        config.ownerToken = nil
        let session = ClientSession(config: config)
        var sent: [Envelope] = []
        session.connection.sentTap = { sent.append($0) }
        let probe = Probe()

        // Without connect(), the synchronous tap observes the event without a socket.
        session.send(EventType.inputTextAppend, probe)

        #expect(session.connection.task == nil)
        #expect(session.connection.sentEvents == 1)
        #expect(sent.count == 1)
        let event = try #require(sent.first)
        #expect(event.type == EventType.inputTextAppend)
        #expect(event.data == ["text": "one / 二", "replay": true])
        #expect(probe.paths == [["data"]])
    }
}
