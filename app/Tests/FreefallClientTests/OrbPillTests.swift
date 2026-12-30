import AppKit
import Foundation
import FreefallCore
import SwiftUI
import Testing
@testable import FreefallClient

@Suite(.serialized)
@MainActor
struct OrbPillTests {
    @Test func orbCapsuleShowsForListeningAndInlineRepliesWithCompanionOff() {
        let m = BuddyModel()
        m.visible = false
        #expect(!m.showsOrbCapsule)

        m.set(state: .listening)
        #expect(m.showsOrbCapsule)
        #expect(m.wantsFastSteps)

        m.set(state: .idle, text: "")
        #expect(!m.showsOrbCapsule)

        m.say("Saved **Q4 Invoice.pdf** to your Desktop.")
        #expect(m.showsOrbCapsule)
        #expect(m.wantsFastSteps)
    }

    @Test func pausedStateKeepsSixtyHzAnimationForSmoothOrb() {
        let m = BuddyModel()
        m.visible = false
        m.set(state: .paused, text: "Paused")
        #expect(m.wantsFastSteps)
    }

    @Test func orbPillRendersAllStatesWithoutCrashing() {
        let states: [(String, BuddyState, String, BuddyModel.Bubble?, Double)] = [
            ("listening", .listening, "Listening", nil, 0.62),
            ("thinking", .thinking, "Thinking", nil, 0.0),
            ("driving", .working, "Opening Mail search", nil, 0.0),
            ("writing", .idle, "", BuddyModel.Bubble(
                text: "Saved **Q4 Invoice.pdf** to your Desktop.\n\n- Kept the Mail thread open\n- Ready to send whenever you are",
                style: .say,
                start: 0
            ), 0.0),
        ]

        let outDir = ProcessInfo.processInfo.environment["ORB_PILL_SHOTS_DIR"]
        if let outDir {
            try? FileManager.default.createDirectory(atPath: outDir, withIntermediateDirectories: true)
        }

        for (name, state, text, bubble, mic) in states {
            for scheme in [ColorScheme.light, ColorScheme.dark] {
                let stage = ZStack {
                    LinearGradient(
                        colors: scheme == .light
                            ? [Color(red: 0.36, green: 0.60, blue: 0.77), Color(red: 0.80, green: 0.83, blue: 0.85)]
                            : [Color(red: 0.05, green: 0.09, blue: 0.16), Color(red: 0.08, green: 0.14, blue: 0.24)],
                        startPoint: .top,
                        endPoint: .bottom
                    )
                    OrbPillView(state: state, text: text, bubble: bubble, micLevel: mic, time: 1.4, onStop: {})
                        .padding(28)
                }
                .frame(width: 420, height: bubble == nil ? 175 : 235)
                .environment(\.colorScheme, scheme)

                let renderer = ImageRenderer(content: stage)
                renderer.scale = 2.0
                let image = renderer.nsImage
                #expect(image != nil)

                if let outDir, let tiff = image?.tiffRepresentation,
                   let rep = NSBitmapImageRep(data: tiff),
                   let png = rep.representation(using: .png, properties: [:]) {
                    let suffix = scheme == .light ? "light" : "dark"
                    let url = URL(fileURLWithPath: outDir).appendingPathComponent("orb-pill-\(name)-\(suffix).png")
                    try? png.write(to: url)
                }
            }
        }
    }
}
