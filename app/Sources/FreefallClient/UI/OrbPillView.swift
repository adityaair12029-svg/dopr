import AppKit
import SwiftUI

/// 7-lobed scalloped blue liquid-glass orb that reacts to voice energy,
/// thinking swirl, active driving steps, and inline writing replies.
public struct ScallopedOrbView: View {
    public let state: BuddyState
    public let micLevel: Double
    public let time: Double
    public let isWriting: Bool

    public init(state: BuddyState, micLevel: Double, time: Double, isWriting: Bool = false) {
        self.state = state
        self.micLevel = micLevel
        self.time = time
        self.isWriting = isWriting
    }

    public var body: some View {
        let reduce = Theme.Motion.reduce
        Canvas { ctx, size in
            let cx = size.width / 2
            let cy = size.height / 2 + 2

            // Smooth voice + state energy.
            // Never multiply absolute `t` (CACurrentMediaTime) by a varying speed —
            // that causes huge phase jumps whenever `micLevel` changes.
            let t = reduce ? 0 : time
            let voice = max(0, min(1, micLevel))
            let energy: Double
            let scale: Double
            let lobeDepth: Double
            let tilt: Double
            let rot = t * 0.20
            let warp = t * 0.82

            if isWriting {
                energy = 0.20 + 0.06 * sin(t * 2.0)
                scale = 0.96 + 0.015 * sin(t * 1.6)
                lobeDepth = 0.108
                tilt = -0.05 + 0.04 * sin(t * 1.2)
            } else {
                switch state {
                case .listening:
                    // Calm living breath when quiet, smoothly swells & brightens with speech RMS
                    let breath = 0.12 + 0.06 * sin(t * 2.2)
                    energy = min(1.0, max(breath, pow(voice, 0.82) * 0.95))
                    scale = 0.97 + energy * 0.13
                    lobeDepth = 0.110 + energy * 0.026
                    tilt = sin(t * 1.6) * (0.04 + energy * 0.10)
                case .thinking:
                    energy = 0.34 + 0.14 * sin(t * 2.4)
                    scale = 1.01 + 0.03 * sin(t * 2.2)
                    lobeDepth = 0.120 + 0.010 * sin(t * 2.6)
                    tilt = 0.16 * sin(t * 1.6)
                case .working:
                    energy = 0.32 + 0.12 * sin(t * 3.0)
                    scale = 1.02 + 0.02 * sin(t * 3.2)
                    lobeDepth = 0.116
                    tilt = 0.14 + 0.06 * sin(t * 2.4)
                default:
                    energy = 0.10
                    scale = 0.94
                    lobeDepth = 0.106
                    tilt = 0
                }
            }

            let baseR = 24.5 * scale
            let scallop = Self.scallopPath(cx: cx, cy: cy, baseR: baseR, rot: rot, warp: warp,
                                           energy: energy, lobeDepth: lobeDepth)

            // 1. Soft ambient blue bloom behind the orb
            let auraCenter = CGPoint(x: cx, y: cy + 3)
            let aura = Gradient(stops: [
                .init(color: Color(red: 0.27, green: 0.68, blue: 1.0, opacity: 0.34 + energy * 0.22), location: 0),
                .init(color: Color(red: 0.16, green: 0.44, blue: 0.96, opacity: 0.14 + energy * 0.10), location: 0.55),
                .init(color: Color(red: 0.16, green: 0.44, blue: 0.96, opacity: 0), location: 1),
            ])
            ctx.fill(Path(CGRect(origin: .zero, size: size)),
                     with: .radialGradient(aura, center: auraCenter, startRadius: baseR * 0.25, endRadius: baseR * 1.48))

            // 2. Soft shadow under the scalloped cloud
            ctx.drawLayer { layer in
                layer.addFilter(.shadow(color: Color(red: 0.07, green: 0.24, blue: 0.65, opacity: 0.28),
                                        radius: 10, x: 0, y: 4))
                layer.fill(scallop, with: .color(Color(red: 0.19, green: 0.48, blue: 0.98, opacity: 0.38)))
            }

            // 3. Clipped interior with warping blue gradient pools
            ctx.drawLayer { clipped in
                clipped.clip(to: scallop)

                // Base rich cobalt-to-sky gradient
                let baseGrad = Gradient(stops: [
                    .init(color: Color(red: 0.14, green: 0.35, blue: 0.91), location: 0),
                    .init(color: Color(red: 0.22, green: 0.55, blue: 1.0), location: 0.48),
                    .init(color: Color(red: 0.40, green: 0.82, blue: 1.0), location: 1),
                ])
                clipped.fill(
                    Path(CGRect(origin: .zero, size: size)),
                    with: .linearGradient(baseGrad,
                                          startPoint: CGPoint(x: cx - baseR, y: cy + baseR * 0.9),
                                          endPoint: CGPoint(x: cx + baseR * 0.85, y: cy - baseR * 0.95))
                )

                // Spot A: Luminous cyan-sky highlight (drifts organically)
                let ax = cx + cos(warp * 0.85 - 0.6) * baseR * (0.34 + energy * 0.14)
                let ay = cy + sin(warp * 0.72 - 1.1) * baseR * (0.34 + energy * 0.12) - baseR * 0.12
                let spotA = Gradient(stops: [
                    .init(color: Color(red: 0.61, green: 0.94, blue: 1.0, opacity: 0.88 + energy * 0.10), location: 0),
                    .init(color: Color(red: 0.35, green: 0.83, blue: 1.0, opacity: 0.58 + energy * 0.15), location: 0.42),
                    .init(color: Color(red: 0.27, green: 0.73, blue: 1.0, opacity: 0), location: 1),
                ])
                clipped.fill(Path(CGRect(origin: .zero, size: size)),
                             with: .radialGradient(spotA, center: CGPoint(x: ax, y: ay),
                                                   startRadius: 0, endRadius: baseR * (0.86 + energy * 0.18)))

                // Spot B: Deep cobalt/royal pool (counter-orbits for rich 3D depth)
                let bx = cx + cos(-warp * 0.65 + 2.3) * baseR * 0.36
                let by = cy + sin(-warp * 0.58 + 1.7) * baseR * 0.34 + baseR * 0.18
                let spotB = Gradient(stops: [
                    .init(color: Color(red: 0.09, green: 0.28, blue: 0.88, opacity: 0.82), location: 0),
                    .init(color: Color(red: 0.13, green: 0.36, blue: 0.93, opacity: 0.44), location: 0.5),
                    .init(color: Color(red: 0.13, green: 0.36, blue: 0.93, opacity: 0), location: 1),
                ])
                clipped.fill(Path(CGRect(origin: .zero, size: size)),
                             with: .radialGradient(spotB, center: CGPoint(x: bx, y: by),
                                                   startRadius: 0, endRadius: baseR * 0.82))

                // Spot C: Icy-white caustic shimmer reacting to speech
                let sx = cx + cos(warp * 1.15 + 3.4) * baseR * (0.42 + energy * 0.10)
                let sy = cy + sin(warp * 0.95 + 2.8) * baseR * 0.38 - baseR * 0.15
                let spotC = Gradient(stops: [
                    .init(color: Color(red: 0.87, green: 0.97, blue: 1.0, opacity: 0.55 + energy * 0.30), location: 0),
                    .init(color: Color(red: 0.51, green: 0.87, blue: 1.0, opacity: 0.24 + energy * 0.18), location: 0.55),
                    .init(color: Color(red: 0.51, green: 0.87, blue: 1.0, opacity: 0), location: 1),
                ])
                clipped.fill(Path(CGRect(origin: .zero, size: size)),
                             with: .radialGradient(spotC, center: CGPoint(x: sx, y: sy),
                                                   startRadius: 0, endRadius: baseR * (0.62 + energy * 0.22)))

                // Spot D: Cerulean midtone wave
                let dx = cx + sin(warp * 0.92 + 0.5) * baseR * 0.38
                let dy = cy + cos(warp * 0.80 + 1.2) * baseR * 0.38
                let spotD = Gradient(stops: [
                    .init(color: Color(red: 0.24, green: 0.66, blue: 1.0, opacity: 0.52), location: 0),
                    .init(color: Color(red: 0.24, green: 0.66, blue: 1.0, opacity: 0), location: 1),
                ])
                clipped.fill(Path(CGRect(origin: .zero, size: size)),
                             with: .radialGradient(spotD, center: CGPoint(x: dx, y: dy),
                                                   startRadius: 0, endRadius: baseR * 0.72))

                // 4. Inner pillowy frosted rim
                clipped.drawLayer { rim in
                    rim.addFilter(.blur(radius: 3.8))
                    rim.stroke(scallop, with: .color(Color(red: 0.90, green: 0.97, blue: 1.0, opacity: 0.48 + energy * 0.16)),
                               lineWidth: 6.5)
                }
                clipped.drawLayer { spec in
                    spec.addFilter(.blur(radius: 1.0))
                    spec.translateBy(x: 0, y: 1.2)
                    spec.stroke(scallop, with: .color(Color(red: 0.97, green: 0.99, blue: 1.0, opacity: 0.65 + energy * 0.16)),
                                lineWidth: 2.2)
                }

                // 5. Center subtle rounded-triangle emblem
                let emblem = Self.emblemPath(cx: cx, cy: cy + 1, radius: baseR * 0.31, tilt: tilt)
                clipped.drawLayer { mark in
                    mark.addFilter(.blur(radius: 1.0))
                    mark.fill(emblem, with: .color(Color(red: 0.07, green: 0.24, blue: 0.66, opacity: 0.28 + energy * 0.12)))
                }
            }

            // 6. Delicate outer icy rim halo
            ctx.stroke(scallop, with: .color(Color(red: 0.92, green: 0.97, blue: 1.0, opacity: 0.58)), lineWidth: 1.15)
        }
        .frame(width: 78, height: 78)
        .allowsHitTesting(false)
        .accessibilityHidden(true)
    }

    private static func scallopPath(cx: CGFloat, cy: CGFloat, baseR: CGFloat, rot: Double, warp: Double,
                                    energy: Double, lobeDepth: Double) -> Path {
        let steps = 128
        var path = Path()
        for i in 0...steps {
            let a = (Double(i) / Double(steps)) * .pi * 2
            let primary = cos(7 * (a - rot))
            let h3 = cos(3 * a + warp * 1.9) * (0.018 + energy * 0.048)
            let h5 = sin(5 * a - warp * 2.6) * (0.010 + energy * 0.032)
            let h2 = cos(2 * a + warp * 1.1) * (0.008 + energy * 0.018)
            let r = baseR * CGFloat(1 + lobeDepth * primary + h3 + h5 + h2)
            let pt = CGPoint(x: cx + CGFloat(cos(a)) * r, y: cy + CGFloat(sin(a)) * r)
            if i == 0 { path.move(to: pt) } else { path.addLine(to: pt) }
        }
        path.closeSubpath()
        return path
    }

    private static func emblemPath(cx: CGFloat, cy: CGFloat, radius: CGFloat, tilt: Double) -> Path {
        let raw: [CGPoint] = [
            CGPoint(x: -radius * 0.72, y: -radius * 0.62),
            CGPoint(x: radius * 0.92, y: -radius * 0.05),
            CGPoint(x: -radius * 0.25, y: radius * 0.88),
        ]
        let c = CGFloat(cos(tilt)), s = CGFloat(sin(tilt))
        let pts = raw.map { p in
            CGPoint(x: cx + p.x * c - p.y * s, y: cy + p.x * s + p.y * c)
        }
        let corner: CGFloat = 0.34
        var path = Path()
        for i in 0..<3 {
            let p0 = pts[(i + 2) % 3]
            let p1 = pts[i]
            let p2 = pts[(i + 1) % 3]
            let a = CGPoint(x: p1.x + (p0.x - p1.x) * corner, y: p1.y + (p0.y - p1.y) * corner)
            let b = CGPoint(x: p1.x + (p2.x - p1.x) * corner, y: p1.y + (p2.y - p1.y) * corner)
            if i == 0 { path.move(to: a) } else { path.addLine(to: a) }
            path.addQuadCurve(to: b, control: p1)
        }
        path.closeSubpath()
        return path
    }
}

/// Unified floating companion widget: scalloped blue orb overlapping a frosted
/// liquid-glass pill that shows Listening, Thinking (with blue shimmer), live
/// actions, and inline streaming replies — all in one place.
public struct OrbPillView: View {
    public let state: BuddyState
    public let text: String
    public let bubble: BuddyModel.Bubble?
    public let micLevel: Double
    public let time: Double
    public var minWidth: CGFloat?
    public var onStop: () -> Void

    @Environment(\.colorScheme) private var colorScheme

    public init(state: BuddyState, text: String, bubble: BuddyModel.Bubble? = nil, micLevel: Double = 0,
                time: Double = 0, minWidth: CGFloat? = nil, onStop: @escaping () -> Void) {
        self.state = state
        self.text = text
        self.bubble = bubble
        self.micLevel = micLevel
        self.time = time
        self.minWidth = minWidth
        self.onStop = onStop
    }

    private var isWriting: Bool {
        guard let b = bubble else { return false }
        return b.style == .say && !b.text.isEmpty
    }

    private var isActing: Bool {
        !isWriting && state == .working
    }

    private var primaryLine: String {
        if let b = bubble, b.style == .transcript, !b.text.isEmpty, state == .listening {
            return b.text
        }
        if !text.isEmpty { return text }
        return state.word
    }

    private var cornerRadius: CGFloat { isWriting ? 18 : 20 }

    public var body: some View {
        let isDark = colorScheme == .dark
        let shape = RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)

        VStack(spacing: -16) {
            ScallopedOrbView(state: state, micLevel: micLevel, time: time, isWriting: isWriting)
                .zIndex(2)

            HStack(alignment: isWriting ? .top : .center, spacing: 10) {
                VStack(alignment: .leading, spacing: 3) {
                    if isWriting || isActing {
                        HStack(spacing: 5) {
                            Circle()
                                .fill(Color(red: 0.17, green: 0.51, blue: 1.0))
                                .frame(width: 4.5, height: 4.5)
                                .shadow(color: Color(red: 0.17, green: 0.51, blue: 1.0, opacity: 0.75), radius: 3)
                                .opacity(0.55 + 0.45 * sin(time * 4.5))
                            Text(isWriting ? "Freefall" : "Driving")
                                .font(.system(size: 10.5, weight: .medium))
                                .lineLimit(1)
                                .fixedSize(horizontal: true, vertical: false)
                                .foregroundStyle(isDark ? Color.white.opacity(0.58) : Color(red: 0.08, green: 0.11, blue: 0.16, opacity: 0.56))
                        }
                    }

                    if isWriting, let b = bubble {
                        let elapsed = max(0, time - b.start)
                        // Dreamy smooth fade + blur-to-sharp + gentle float-in over 0.65 s
                        let rawP = Theme.Motion.reduce ? 1.0 : min(1.0, elapsed / 0.65)
                        let ease = 1.0 - pow(1.0 - rawP, 3.0)
                        RichReplyView(markdown: b.text, isDark: isDark)
                            .frame(maxWidth: 264, alignment: .leading)
                            .fixedSize(horizontal: false, vertical: true)
                            .opacity(ease)
                            .blur(radius: CGFloat((1.0 - ease) * 8.0))
                            .offset(y: CGFloat((1.0 - ease) * 5.0))
                    } else {
                        statusText(isDark: isDark)
                    }
                }

                Button(action: onStop) {
                    ZStack {
                        Circle()
                            .fill(isDark ? Color.white.opacity(0.92) : Color(red: 0.055, green: 0.07, blue: 0.095))
                            .frame(width: 24, height: 24)
                            .shadow(color: .black.opacity(0.20), radius: 2.5, y: 1)
                        RoundedRectangle(cornerRadius: 2.2, style: .continuous)
                            .fill(isDark ? Color(red: 0.055, green: 0.07, blue: 0.095) : Color.white)
                            .frame(width: 8, height: 8)
                    }
                    .frame(width: 26, height: 26)
                    .contentShape(Circle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel(isWriting ? "Dismiss Freefall" : "Stop Freefall")
                .background(GeometryReader { g in
                    Color.clear.preference(key: StopFrameKey.self, value: g.frame(in: .named("overlay")))
                })
            }
            .padding(.leading, 15)
            .padding(.trailing, 7)
            .padding(.vertical, isWriting ? 10 : 6)
            .frame(minHeight: 38)
            .background {
                ZStack {
                    shape.fill(.ultraThinMaterial)
                    shape.fill(
                        LinearGradient(
                            colors: isDark
                                ? [Color(red: 0.14, green: 0.18, blue: 0.26, opacity: 0.72),
                                   Color(red: 0.09, green: 0.12, blue: 0.18, opacity: 0.68)]
                                : [Color(red: 0.91, green: 0.94, blue: 0.97, opacity: 0.72),
                                   Color(red: 0.85, green: 0.89, blue: 0.93, opacity: 0.64)],
                            startPoint: .top,
                            endPoint: .bottom
                        )
                    )
                    // Soft top-center blue light bleed from the orb onto the glass edge
                    RadialGradient(
                        colors: [Color(red: 0.30, green: 0.73, blue: 1.0, opacity: 0.34), .clear],
                        center: .top,
                        startRadius: 2,
                        endRadius: 52
                    )
                    .clipShape(shape)
                }
            }
            .overlay(
                shape.strokeBorder(
                    LinearGradient(
                        colors: isDark
                            ? [Color.white.opacity(0.28), Color(red: 0.45, green: 0.72, blue: 1.0, opacity: 0.16)]
                            : [Color.white.opacity(0.82), Color.white.opacity(0.42)],
                        startPoint: .top,
                        endPoint: .bottom
                    ),
                    lineWidth: 1
                )
            )
            .shadow(color: Color(red: 0.06, green: 0.11, blue: 0.20, opacity: isDark ? 0.52 : 0.20),
                    radius: 14, x: 0, y: 6)
            .shadow(color: Color(red: 0.06, green: 0.11, blue: 0.20, opacity: 0.08),
                    radius: 2.5, x: 0, y: 1)
            .zIndex(1)
        }
        .fixedSize()
        .opacity(isWriting ? (bubble?.opacity(at: time) ?? 1) : 1)
        .animation(.smooth(duration: 0.34), value: isWriting)
        .animation(.smooth(duration: 0.24), value: state)
        .accessibilityElement(children: .contain)
    }

    @ViewBuilder
    private func statusText(isDark: Bool) -> some View {
        let baseColor = isDark
            ? Color(red: 0.90, green: 0.94, blue: 0.98)
            : Color(red: 0.082, green: 0.110, blue: 0.157)
        let label = Text(primaryLine)
            .font(.system(size: 14.5, weight: .semibold))
            .tracking(-0.2)
            .lineLimit(1)
            .truncationMode(.tail)
            .fixedSize(horizontal: true, vertical: false)

        if state == .thinking && !Theme.Motion.reduce {
            // High-contrast base text with a luminous blue shimmer sweep.
            // Overlay on `label` so SwiftUI always keeps `label`'s full width.
            let phase = (time / 1.9).truncatingRemainder(dividingBy: 1.0)
            let p = CGFloat(phase) * 1.6 - 0.3
            label
                .foregroundStyle(baseColor)
                .overlay(
                    LinearGradient(
                        stops: [
                            .init(color: .clear, location: max(0, p - 0.24)),
                            .init(color: isDark ? Color(red: 0.38, green: 0.65, blue: 0.98) : Color(red: 0.11, green: 0.42, blue: 0.95),
                                  location: max(0, min(1, p - 0.06))),
                            .init(color: isDark ? Color(red: 0.60, green: 0.90, blue: 1.0) : Color(red: 0.30, green: 0.72, blue: 1.0),
                                  location: max(0, min(1, p))),
                            .init(color: isDark ? Color(red: 0.38, green: 0.65, blue: 0.98) : Color(red: 0.11, green: 0.42, blue: 0.95),
                                  location: max(0, min(1, p + 0.06))),
                            .init(color: .clear, location: min(1, p + 0.24)),
                        ],
                        startPoint: .leading,
                        endPoint: .trailing
                    )
                    .mask(label)
                )
        } else {
            label
                .foregroundStyle(state == .error ? Theme.Palette.cutaway : baseColor)
                .contentTransition(.interpolate)
        }
    }
}

/// Renders Markdown rich text (bold, italic, inline code, headings, bullet
/// lists, paragraphs) cleanly inside the frosted glass companion pill.
private struct RichReplyView: View {
    let markdown: String
    let isDark: Bool

    private var textColor: Color {
        isDark ? Color(red: 0.94, green: 0.96, blue: 0.99) : Color(red: 0.08, green: 0.11, blue: 0.16)
    }

    private var accentColor: Color {
        isDark ? Color(red: 0.45, green: 0.78, blue: 1.0) : Color(red: 0.13, green: 0.45, blue: 0.94)
    }

    private enum Block {
        case heading(String)
        case bullet(String)
        case paragraph(String)
    }

    private var blocks: [Block] {
        // Unescape literal "\n" sequences if any model emitted them literally
        let normalized = markdown.replacingOccurrences(of: "\\n", with: "\n")
        var out: [Block] = []
        var para: [String] = []

        func flushPara() {
            if !para.isEmpty {
                out.append(.paragraph(para.joined(separator: " ")))
                para.removeAll()
            }
        }

        for rawLine in normalized.components(separatedBy: .newlines) {
            let line = rawLine.trimmingCharacters(in: .whitespaces)
            if line.isEmpty {
                flushPara()
            } else if line.hasPrefix("### ") {
                flushPara()
                out.append(.heading(String(line.dropFirst(4))))
            } else if line.hasPrefix("## ") {
                flushPara()
                out.append(.heading(String(line.dropFirst(3))))
            } else if line.hasPrefix("# ") {
                flushPara()
                out.append(.heading(String(line.dropFirst(2))))
            } else if line.hasPrefix("- ") || line.hasPrefix("* ") || line.hasPrefix("• ") {
                flushPara()
                out.append(.bullet(String(line.dropFirst(2))))
            } else {
                para.append(line)
            }
        }
        flushPara()
        return out
    }

    private func inlineMarkdown(_ text: String) -> Text {
        let opts = AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace)
        if let attr = try? AttributedString(markdown: text, options: opts) {
            return Text(attr)
        }
        return Text(text)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            ForEach(Array(blocks.enumerated()), id: \.offset) { _, block in
                switch block {
                case .heading(let h):
                    inlineMarkdown(h)
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(textColor)
                        .padding(.top, 2)
                case .bullet(let item):
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        Circle()
                            .fill(accentColor)
                            .frame(width: 4, height: 4)
                            .offset(y: -1)
                        inlineMarkdown(item)
                            .font(.system(size: 12.5, weight: .regular))
                            .foregroundStyle(textColor)
                            .lineSpacing(2)
                    }
                case .paragraph(let p):
                    inlineMarkdown(p)
                        .font(.system(size: 13, weight: .regular))
                        .foregroundStyle(textColor)
                        .lineSpacing(2)
                }
            }
        }
        .multilineTextAlignment(.leading)
    }
}
