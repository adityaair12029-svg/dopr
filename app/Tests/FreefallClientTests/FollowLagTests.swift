import CoreGraphics
import Foundation
import Testing

@testable import FreefallClient

@MainActor
struct FollowLagTests {
    static func run(_ path: (Double) -> Double, seconds: Double) -> [(t: Double, x: Double)] {
        let m = BuddyModel()
        let base = BuddyModel.now + 10
        for i in 0..<120 { m.advance(pointer: .zero, now: base + Double(i) / 60) }  // at rest
        let rest = Double(m.pose.tip.x)
        return (0..<Int(seconds * 60)).map { i in
            let t = Double(i) / 60
            m.advance(pointer: CGPoint(x: path(t), y: 0), now: base + 2 + t)
            return (t, Double(m.pose.tip.x) - rest)
        }
    }

    @Test func staysCloseToAMovingPointer() {
        let v = 1200.0
        let last = Self.run({ v * $0 }, seconds: 1.5).last!
        let ms = (v * last.t - last.x) / v * 1000
        print("MEASURE \(Int(ms.rounded())) ms behind at \(Int(v)) pt/s")
        #expect(ms < 60)
    }

    @Test func settlesSoonAfterThePointerStops() {
        // 800 pt in 450 ms, minimum jerk
        let reach = { (t: Double) -> Double in
            let u = min(1, t / 0.45)
            return 800 * (10 * pow(u, 3) - 15 * pow(u, 4) + 6 * pow(u, 5))
        }
        let r = Self.run(reach, seconds: 2)
        let gap = r.map { abs(reach($0.t) - $0.x) }.max()!
        let settled = (r.last { abs(reach($0.t) - $0.x) > 4 }!.t - 0.45) * 1000
        print("MEASURE peak gap \(Int(gap)) pt, within 4 pt \(Int(settled)) ms after the stop, overshoot \(Int(r.map(\.x).max()! - 800)) pt")
        #expect(settled < 120)
    }
}
