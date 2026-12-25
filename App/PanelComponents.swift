import AppKit
import SwiftUI

// MARK: - Defaults keys

enum PanelDefaults {
    static let compactNumbers = "compactTokenNumbers"
    static let showTodayInMenuBar = "showTodayInMenuBar"
}

// MARK: - Palette

/// Graphite + indigo palette aligned with Magpie. Chosen from the window's effective appearance,
/// so the panel always follows the system light/dark setting instead of forcing one.
struct PanelPalette: Sendable {
    let isDark: Bool
    let background: Color
    let card: Color
    let line: Color
    let separator: Color
    let foreground: Color
    let secondary: Color
    let muted: Color
    let faint: Color
    let accent: Color
    let accentForeground: Color
    let accentSoft: Color
    let segmentTrack: Color
    let segmentThumb: Color
    let input: Color
    let output: Color
    let cache: Color
    let gemini: Color
    let claude: Color
    let gpt: Color
    let other: Color
    let green: Color
    let amber: Color
    let red: Color
    let hover: Color
    let windowStroke: Color
    let shadowOpacity: Double
    let thumbShadowOpacity: Double

    func memberColor(for token: String?) -> Color {
        let colors: [String: UInt32] = isDark ? [
            "indigo": 0xA9A4FF, "orange": 0xFDB77A, "sky": 0x7CC1F5, "cyan": 0x6FDCF0,
            "emerald": 0x5FD6A8, "lime": 0xBDE471, "coral": 0xF5A385, "fuchsia": 0xECA8F3,
            "amber": 0xF2B64A, "slate": 0xA3A9B5, "violet": 0xC3B2FF, "pink": 0xF6A6CF,
            "rose": 0xF7A0B4, "yellow": 0xF3D55B, "teal": 0x5AD8CA, "blue": 0x93B8FF
        ] : [
            "indigo": 0x4F46E5, "orange": 0xE5762C, "sky": 0x2E8BD8, "cyan": 0x1594B3,
            "emerald": 0x12A27A, "lime": 0x67A11F, "coral": 0xE0714E, "fuchsia": 0xBE48C7,
            "amber": 0xD4920F, "slate": 0x5B6472, "violet": 0x7C5CE0, "pink": 0xD95A9B,
            "rose": 0xDF4F74, "yellow": 0xC39D12, "teal": 0x0F978B, "blue": 0x3A6BE0
        ]
        return Color(hex: colors[token?.lowercased() ?? "indigo"] ?? colors["indigo"]!)
    }

    func tint(for family: ModelFamily) -> Color {
        switch family {
        case .gemini: gemini
        case .claude: claude
        case .gpt: gpt
        case .other: other
        }
    }

    static let dark = PanelPalette(
        isDark: true,
        background: Color(hex: 0x1A1A1E),
        card: Color(hex: 0x232327),
        line: Color(hex: 0x333339),
        separator: Color(hex: 0x2C2C32),
        foreground: Color(hex: 0xEDEDF1),
        secondary: Color(hex: 0xB9B9C1),
        muted: Color(hex: 0x9C9CA6),
        faint: Color(hex: 0x80808A),
        accent: Color(hex: 0xA5B4FC),
        accentForeground: Color(hex: 0x16161B),
        accentSoft: Color(hex: 0x2B2C47),
        segmentTrack: Color.white.opacity(0.045),
        segmentThumb: Color.white.opacity(0.14),
        input: Color(hex: 0xA5B4FC),
        output: Color(hex: 0x6EE7B7),
        cache: Color(hex: 0x4A4B70),
        gemini: Color(hex: 0x7DD3FC),
        claude: Color(hex: 0xF4A688),
        gpt: Color(hex: 0x6EE7B7),
        other: Color(hex: 0x94A3B8),
        green: Color(hex: 0x6FD99B),
        amber: Color(hex: 0xF2B544),
        red: Color(hex: 0xF28B82),
        hover: Color.white.opacity(0.04),
        windowStroke: Color.white.opacity(0.12),
        shadowOpacity: 0.5,
        thumbShadowOpacity: 0.3
    )

    static let light = PanelPalette(
        isDark: false,
        background: Color(hex: 0xF4F4F6),
        card: Color(hex: 0xFFFFFF),
        line: Color(hex: 0xE3E3E8),
        separator: Color(hex: 0xECECF0),
        foreground: Color(hex: 0x1C1C21),
        secondary: Color(hex: 0x4B4B53),
        muted: Color(hex: 0x74747C),
        faint: Color(hex: 0x8E8E97),
        accent: Color(hex: 0x4F46E5),
        accentForeground: Color(hex: 0xFFFFFF),
        accentSoft: Color(hex: 0xEEEDFD),
        segmentTrack: Color(hex: 0xE6E6EB),
        segmentThumb: Color(hex: 0xFFFFFF),
        input: Color(hex: 0x4F46E5),
        output: Color(hex: 0x10B981),
        cache: Color(hex: 0xCDD0F6),
        gemini: Color(hex: 0x0284C7),
        claude: Color(hex: 0xD97757),
        gpt: Color(hex: 0x10A37F),
        other: Color(hex: 0x64748B),
        green: Color(hex: 0x189A58),
        amber: Color(hex: 0xB45309),
        red: Color(hex: 0xD64545),
        hover: Color.black.opacity(0.035),
        windowStroke: Color.black.opacity(0.12),
        shadowOpacity: 0.2,
        thumbShadowOpacity: 0.14
    )
}

extension Color {
    init(hex: UInt32, opacity: Double = 1) {
        self.init(
            .sRGB,
            red: Double((hex >> 16) & 0xFF) / 255,
            green: Double((hex >> 8) & 0xFF) / 255,
            blue: Double(hex & 0xFF) / 255,
            opacity: opacity
        )
    }
}

extension EnvironmentValues {
    @Entry var palette: PanelPalette = .dark
}

// MARK: - Motion

enum Motion {
    /// Exponential ease-out shared by every transition in the panel (Magpie uses the same curve).
    static func ease(_ duration: Double) -> Animation {
        .timingCurve(0.22, 1, 0.36, 1, duration: duration)
    }

    static let countUp = Animation.timingCurve(0.16, 1, 0.3, 1, duration: 0.9)
}

// MARK: - Formatting

extension Decimal {
    var asDouble: Double { NSDecimalNumber(decimal: self).doubleValue }
}

func formatTokens(_ value: Decimal, compact: Bool) -> String {
    compact ? TokenFormatter.compact(value) : TokenFormatter.exact(value)
}

func exactTokensText(_ value: Decimal) -> String {
    "\(TokenFormatter.exact(value)) tokens"
}

func formatPercent(_ value: Double) -> String {
    value.formatted(.percent.precision(.fractionLength(1)).locale(Locale(identifier: "zh_CN")))
}


func formatResetCountdown(_ seconds: TimeInterval) -> String {
    let remaining = max(0, Int(seconds))
    if remaining >= 86_400 {
        return "\(remaining / 86_400) 天 \((remaining % 86_400) / 3_600) 小时"
    }
    if remaining >= 3_600 {
        return "\(remaining / 3_600) 小时 \((remaining % 3_600) / 60) 分"
    }
    if remaining >= 60 {
        return "\(remaining / 60) 分钟"
    }
    return "即将重置"
}

// MARK: - Segmented control

/// Replaces the native segmented picker, whose labels became unreadable under a forced appearance.
struct PanelSegmented<Value: Hashable>: View {
    let items: [(value: Value, title: String)]
    @Binding var selection: Value
    var compact = false

    @Namespace private var namespace
    @Environment(\.palette) private var palette

    var body: some View {
        HStack(spacing: 0) {
            ForEach(items, id: \.value) { item in
                let selected = item.value == selection
                Button {
                    guard !selected else { return }
                    withAnimation(Motion.ease(0.32)) { selection = item.value }
                } label: {
                    Text(item.title)
                        .font(.system(size: compact ? 12 : 12.5, weight: .medium))
                        .lineLimit(1)
                        .minimumScaleFactor(0.85)
                        .foregroundStyle(selected ? palette.foreground : palette.muted)
                        .padding(.horizontal, compact ? 10 : 6)
                        .frame(maxWidth: compact ? nil : .infinity)
                        .frame(height: compact ? 22 : 26)
                        .background {
                            if selected {
                                RoundedRectangle(cornerRadius: 6, style: .continuous)
                                    .fill(palette.segmentThumb)
                                    .shadow(color: .black.opacity(palette.thumbShadowOpacity), radius: 1, y: 1)
                                    .matchedGeometryEffect(id: "thumb", in: namespace)
                            }
                        }
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(selected ? .isSelected : [])
            }
        }
        .padding(2)
        .background(palette.segmentTrack, in: RoundedRectangle(cornerRadius: 8, style: .continuous))
    }
}

// MARK: - Numbers

/// Counts up from zero while `progress` animates, then rolls digits on later value changes.
struct CountingText: View, Animatable {
    var value: Decimal
    var progress: Double
    var compact: Bool

    nonisolated var animatableData: Double {
        get { progress }
        set { progress = newValue }
    }

    var body: some View {
        let settled = progress >= 0.999
        let shown = settled ? value : Decimal(value.asDouble * max(0, progress))
        Text(formatTokens(shown, compact: compact))
            .contentTransition(settled ? .numericText(value: value.asDouble) : .identity)
    }
}

// MARK: - Bars

struct CompositionBar: View {
    let tokens: TokenCounts
    var progress: Double = 1
    var height: CGFloat = 6

    @Environment(\.palette) private var palette

    var body: some View {
        GeometryReader { geometry in
            let total = tokens.total.asDouble
            let gap: CGFloat = 2
            let available = max(0, geometry.size.width - gap * 2)
            if total > 0 {
                let input = max(3, available * tokens.input.asDouble / total)
                let output = max(3, available * tokens.output.asDouble / total)
                let cache = max(0, available - input - output)
                HStack(spacing: gap) {
                    segment(palette.input, width: input * progress)
                    segment(palette.output, width: output * progress)
                    segment(palette.cache, width: cache * progress)
                    Spacer(minLength: 0)
                }
            } else {
                Capsule().fill(palette.separator)
            }
        }
        .frame(height: height)
        .clipShape(Capsule())
        .accessibilityHidden(true)
    }

    private func segment(_ color: Color, width: CGFloat) -> some View {
        RoundedRectangle(cornerRadius: height / 4, style: .continuous)
            .fill(color)
            .frame(width: max(0, width))
    }
}

struct ShareBar: View {
    let share: Double
    let tint: Color
    var progress: Double = 1

    @Environment(\.palette) private var palette

    var body: some View {
        GeometryReader { geometry in
            ZStack(alignment: .leading) {
                Capsule().fill(palette.separator)
                Capsule()
                    .fill(tint.opacity(0.75))
                    .frame(width: geometry.size.width * min(max(share, 0), 1) * progress)
            }
        }
        .frame(height: 2)
        .accessibilityHidden(true)
    }
}

// MARK: - Small pieces

struct IconTile: View {
    let symbol: String
    let tint: Color

    var body: some View {
        Image(systemName: symbol)
            .font(.system(size: 11.5, weight: .semibold))
            .foregroundStyle(tint)
            .frame(width: 24, height: 24)
            .background(tint.opacity(0.15), in: RoundedRectangle(cornerRadius: 6, style: .continuous))
    }
}

struct TagLabel: View {
    let text: String
    var tinted = false

    @Environment(\.palette) private var palette

    var body: some View {
        Text(text)
            .font(.system(size: 10.5, weight: tinted ? .semibold : .regular))
            .foregroundStyle(tinted ? palette.accent : palette.muted)
            .padding(.horizontal, 5)
            .padding(.vertical, 1)
            .background(tinted ? palette.accentSoft : palette.segmentTrack, in: RoundedRectangle(cornerRadius: 4, style: .continuous))
            .fixedSize()
    }
}

struct PanelSeparator: View {
    @Environment(\.palette) private var palette

    var body: some View {
        Rectangle().fill(palette.separator).frame(height: 1)
    }
}

extension View {
    func panelCard(_ palette: PanelPalette, radius: CGFloat = 10) -> some View {
        background(palette.card, in: RoundedRectangle(cornerRadius: radius, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: radius, style: .continuous)
                    .strokeBorder(palette.line, lineWidth: 0.5)
            )
    }

    /// Staggered fade-up used once when the panel opens.
    func entrance(index: Int, appeared: Bool, baseDelay: Double = 0.24) -> some View {
        modifier(EntranceModifier(index: index, appeared: appeared, baseDelay: baseDelay))
    }
}

private struct EntranceModifier: ViewModifier {
    let index: Int
    let appeared: Bool
    let baseDelay: Double

    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    func body(content: Content) -> some View {
        content
            .opacity(appeared ? 1 : 0)
            .offset(y: appeared || reduceMotion ? 0 : 5)
            .animation(
                appeared ? Motion.ease(0.44).delay(reduceMotion ? 0 : baseDelay + Double(min(index, 10)) * 0.032) : nil,
                value: appeared
            )
    }
}

struct HoverHighlight: ViewModifier {
    var cornerRadius: CGFloat = 0

    @State private var hovering = false
    @Environment(\.palette) private var palette

    func body(content: Content) -> some View {
        content
            .background(
                hovering ? palette.hover : .clear,
                in: RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
            )
            .onHover { hovering = $0 }
    }
}

struct PanelIconButtonStyle: ButtonStyle {
    var size: CGFloat = 28

    func makeBody(configuration: Configuration) -> some View {
        IconButtonBody(configuration: configuration, size: size)
    }

    private struct IconButtonBody: View {
        let configuration: ButtonStyleConfiguration
        let size: CGFloat

        @State private var hovering = false
        @Environment(\.palette) private var palette

        var body: some View {
            configuration.label
                .foregroundStyle(hovering ? palette.foreground : palette.muted)
                .frame(width: size, height: size)
                .background(hovering ? palette.hover : .clear, in: RoundedRectangle(cornerRadius: 7, style: .continuous))
                .scaleEffect(configuration.isPressed ? 0.92 : 1)
                .contentShape(Rectangle())
                .onHover { hovering = $0 }
                .animation(.easeOut(duration: 0.12), value: hovering)
        }
    }
}

struct PanelTextButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        TextButtonBody(configuration: configuration)
    }

    private struct TextButtonBody: View {
        let configuration: ButtonStyleConfiguration

        @State private var hovering = false
        @Environment(\.palette) private var palette

        var body: some View {
            configuration.label
                .font(.system(size: 12))
                .foregroundStyle(hovering ? palette.foreground : palette.muted)
                .padding(.horizontal, 8)
                .padding(.vertical, 5)
                .background(hovering ? palette.hover : .clear, in: RoundedRectangle(cornerRadius: 6, style: .continuous))
                .opacity(configuration.isPressed ? 0.7 : 1)
                .contentShape(Rectangle())
                .onHover { hovering = $0 }
        }
    }
}

struct PanelLinkButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        LinkBody(configuration: configuration)
    }

    private struct LinkBody: View {
        let configuration: ButtonStyleConfiguration

        @State private var hovering = false
        @Environment(\.palette) private var palette

        var body: some View {
            configuration.label
                .font(.system(size: 12))
                .foregroundStyle(palette.accent)
                .underline(hovering)
                .opacity(configuration.isPressed ? 0.7 : 1)
                .padding(.vertical, 4)
                .contentShape(Rectangle())
                .onHover { hovering = $0 }
        }
    }
}

struct PanelAccentButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        AccentButtonBody(configuration: configuration)
    }

    private struct AccentButtonBody: View {
        let configuration: ButtonStyleConfiguration

        @State private var hovering = false
        @Environment(\.palette) private var palette

        var body: some View {
            configuration.label
                .font(.system(size: 11.5, weight: .semibold))
                .foregroundStyle(palette.accentForeground)
                .padding(.horizontal, 10)
                .frame(height: 24)
                .background(
                    palette.accent.opacity(hovering ? 0.9 : 1),
                    in: RoundedRectangle(cornerRadius: 6, style: .continuous)
                )
                .scaleEffect(configuration.isPressed ? 0.96 : 1)
                .opacity(configuration.isPressed ? 0.85 : 1)
                .contentShape(Rectangle())
                .onHover { hovering = $0 }
                .animation(.easeOut(duration: 0.12), value: hovering)
        }
    }
}

// MARK: - Trend chart

struct TrendBars: View {
    let chart: UsageChart
    @Binding var scrubIndex: Int?
    let openedAt: Date

    @State private var grow: CGFloat = 0
    @State private var stagger: Double = 0
    @Environment(\.palette) private var palette
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private let axisWidth: CGFloat = 34
    private let plotHeight: CGFloat = 92

    var body: some View {
        let buckets = chart.buckets
        let peak = buckets.map(\.subtotal.tokens.total.asDouble).max() ?? 0
        let top = Self.niceMax(peak * 1.06)

        VStack(spacing: 4) {
            GeometryReader { geometry in
                let plotWidth = max(1, geometry.size.width - axisWidth)
                ZStack(alignment: .topLeading) {
                    gridLine(y: 0, label: TokenFormatter.compactAxis(top), plotWidth: plotWidth)
                    gridLine(y: plotHeight / 2, label: TokenFormatter.compactAxis(top / 2), plotWidth: plotWidth)
                    HStack(alignment: .bottom, spacing: Self.gap(for: buckets.count)) {
                        ForEach(Array(buckets.enumerated()), id: \.element.id) { index, bucket in
                            bar(bucket, index: index, top: top)
                        }
                    }
                    .frame(width: plotWidth, height: plotHeight, alignment: .bottom)
                }
                .contentShape(Rectangle())
                .onContinuousHover { phase in
                    switch phase {
                    case .active(let location):
                        guard !buckets.isEmpty, location.x >= 0, location.x <= plotWidth else {
                            setScrub(nil)
                            return
                        }
                        let index = min(buckets.count - 1, max(0, Int(location.x / plotWidth * CGFloat(buckets.count))))
                        setScrub(buckets[index].isFuture ? nil : index)
                    case .ended:
                        setScrub(nil)
                    }
                }
            }
            .frame(height: plotHeight)

            axis(buckets)
        }
        .onAppear(perform: startGrow)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Token 用量走势")
    }

    private func bar(_ bucket: UsageChartBucket, index: Int, top: Double) -> some View {
        let value = bucket.subtotal.tokens.total.asDouble
        let target = top > 0 ? max(3, CGFloat(value / top) * plotHeight) : 3
        let height: CGFloat = bucket.isFuture ? 1.5 : (value <= 0 ? 2 : target * grow)
        let opacity: Double
        if bucket.isFuture {
            opacity = 1
        } else if let scrubIndex {
            opacity = scrubIndex == index ? 1 : 0.22
        } else if value <= 0 {
            opacity = 0.28
        } else {
            opacity = bucket.isCurrent ? 1 : 0.62
        }

        return UnevenRoundedRectangle(
            topLeadingRadius: bucket.isFuture ? 0.75 : 3,
            bottomLeadingRadius: bucket.isFuture ? 0.75 : 1,
            bottomTrailingRadius: bucket.isFuture ? 0.75 : 1,
            topTrailingRadius: bucket.isFuture ? 0.75 : 3,
            style: .continuous
        )
        .fill(bucket.isFuture ? palette.line : palette.accent)
        .opacity(opacity)
        .frame(maxWidth: 26)
        .frame(height: height)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottom)
        .animation(Motion.ease(0.56).delay(stagger > 0 ? 0.12 + Double(index) * stagger : 0), value: height)
        .animation(.easeOut(duration: 0.18), value: scrubIndex)
    }

    private func gridLine(y: CGFloat, label: String, plotWidth: CGFloat) -> some View {
        ZStack(alignment: .topLeading) {
            Path { path in
                path.move(to: CGPoint(x: 0, y: y))
                path.addLine(to: CGPoint(x: plotWidth, y: y))
            }
            .stroke(palette.line, style: StrokeStyle(lineWidth: 1, dash: [3, 3]))

            Text(label)
                .font(.system(size: 10))
                .monospacedDigit()
                .foregroundStyle(palette.faint)
                .frame(width: axisWidth - 4, alignment: .trailing)
                .position(x: plotWidth + 4 + (axisWidth - 4) / 2, y: y)
        }
    }

    private func axis(_ buckets: [UsageChartBucket]) -> some View {
        GeometryReader { geometry in
            let plotWidth = max(1, geometry.size.width - axisWidth)
            let count = buckets.count
            ForEach(Self.ticks(count: count), id: \.self) { index in
                Text(ChartLabels.axis(buckets[index], unit: chart.unit))
                    .font(.system(size: 10))
                    .monospacedDigit()
                    .foregroundStyle(index == scrubIndex ? palette.foreground : palette.faint)
                    .fixedSize()
                    .position(x: (CGFloat(index) + 0.5) / CGFloat(max(count, 1)) * plotWidth, y: 7)
            }
        }
        .frame(height: 14)
    }

    private func setScrub(_ index: Int?) {
        guard index != scrubIndex else { return }
        withAnimation(.snappy(duration: 0.25)) { scrubIndex = index }
    }

    private func startGrow() {
        if reduceMotion {
            stagger = 0
            grow = 1
            return
        }
        let intro = Date().timeIntervalSince(openedAt) < 0.5
        stagger = intro ? 0.022 : 0.009
        grow = 1
        Task {
            try? await Task.sleep(for: .seconds(1.3))
            stagger = 0
        }
    }

    static func niceMax(_ peak: Double) -> Double {
        guard peak > 0, peak.isFinite else { return 1 }
        let exponent = pow(10, floor(log10(peak)))
        let mantissa = peak / exponent
        let step = [1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].first { mantissa <= $0 } ?? 10
        return step * exponent
    }

    static func gap(for count: Int) -> CGFloat {
        count > 20 ? 2 : count > 10 ? 5 : 10
    }

    static func ticks(count: Int) -> [Int] {
        guard count > 0 else { return [] }
        if count <= 8 { return Array(0..<count) }
        let raw = [0, count / 4, count / 2, count * 3 / 4, count - 1]
        return Array(Set(raw)).sorted()
    }
}

enum ChartLabels {
    private static let calendar = UsageCalendar.shanghai
    private static let weekdays = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"]

    static func axis(_ bucket: UsageChartBucket, unit: UsageChartUnit) -> String {
        let parts = calendar.dateComponents([.month, .day, .hour], from: bucket.start)
        switch unit {
        case .hour: return "\(parts.hour ?? 0)时"
        case .day, .week: return "\(parts.month ?? 1)/\(parts.day ?? 1)"
        }
    }

    static func detail(_ bucket: UsageChartBucket, unit: UsageChartUnit, showDateForHour: Bool = false) -> String {
        let parts = calendar.dateComponents([.month, .day, .hour, .weekday], from: bucket.start)
        switch unit {
        case .hour:
            let hour = parts.hour ?? 0
            let time = String(format: "%02d:00–%02d:00", hour, (hour + 1) % 24)
            return showDateForHour ? "\(parts.month ?? 1)/\(parts.day ?? 1) \(time)" : time
        case .day:
            let weekday = weekdays[max(0, min(6, (parts.weekday ?? 1) - 1))]
            return "\(parts.month ?? 1)/\(parts.day ?? 1) \(weekday)"
        case .week:
            let last = calendar.date(byAdding: .day, value: -1, to: bucket.end) ?? bucket.end
            let end = calendar.dateComponents([.month, .day], from: last)
            return "\(parts.month ?? 1)/\(parts.day ?? 1)–\(end.month ?? 1)/\(end.day ?? 1)"
        }
    }

    static func unitLabel(_ unit: UsageChartUnit) -> String {
        switch unit {
        case .hour: "每小时"
        case .day: "每日"
        case .week: "每周"
        }
    }
}
