import Foundation

enum TokenFormatter {
    private struct Tier {
        let divisor: Decimal
        let doubleDivisor: Double
        let suffix: String
    }

    private static let tiers: [Tier] = [
        Tier(divisor: Decimal(1_000), doubleDivisor: 1_000, suffix: "K"),
        Tier(divisor: Decimal(1_000_000), doubleDivisor: 1_000_000, suffix: "M"),
        Tier(divisor: Decimal(1_000_000_000), doubleDivisor: 1_000_000_000, suffix: "B"),
        Tier(divisor: Decimal(1_000_000_000_000), doubleDivisor: 1_000_000_000_000, suffix: "T"),
    ]

    private static let usLocale = Locale(identifier: "en_US")

    static func exact(_ value: Decimal) -> String {
        value.formatted(.number.grouping(.automatic).precision(.fractionLength(0)).locale(usLocale))
    }

    static func exact(_ value: Int) -> String {
        value.formatted(.number.grouping(.automatic).locale(usLocale))
    }

    static func compact(_ value: Decimal) -> String {
        let negative = value < 0
        let magnitude = negative ? -value : value
        let sign = negative ? "-" : ""

        guard magnitude >= Decimal(1_000) else {
            return sign + exact(magnitude)
        }

        var tierIndex = 0
        while tierIndex + 1 < tiers.count, magnitude >= tiers[tierIndex + 1].divisor {
            tierIndex += 1
        }

        while true {
            let tier = tiers[tierIndex]
            let scaled = magnitude / tier.divisor
            let fractionDigits = scaled < Decimal(100) ? 2 : 1
            let rounded = roundHalfUp(scaled, scale: fractionDigits)

            if rounded >= Decimal(1_000), tierIndex + 1 < tiers.count {
                tierIndex += 1
                continue
            }

            let formatted = rounded.formatted(
                .number
                    .grouping(rounded >= Decimal(1_000) ? .automatic : .never)
                    .precision(.fractionLength(0...fractionDigits))
                    .locale(usLocale)
            )
            return "\(sign)\(formatted)\(tier.suffix)"
        }
    }

    static func compactAxis(_ value: Double) -> String {
        guard value.isFinite else { return "0" }
        let negative = value < 0
        let magnitude = abs(value)
        let sign = negative ? "-" : ""

        guard magnitude >= 1_000 else {
            return sign + Int(magnitude.rounded()).formatted(.number.grouping(.never).locale(usLocale))
        }

        var tierIndex = 0
        while tierIndex + 1 < tiers.count, magnitude >= tiers[tierIndex + 1].doubleDivisor {
            tierIndex += 1
        }

        while true {
            let tier = tiers[tierIndex]
            let scaled = magnitude / tier.doubleDivisor
            let rounded = (scaled * 10).rounded() / 10

            if rounded >= 1_000, tierIndex + 1 < tiers.count {
                tierIndex += 1
                continue
            }

            let formatted = rounded.formatted(
                .number
                    .grouping(rounded >= 1_000 ? .automatic : .never)
                    .precision(.fractionLength(0...1))
                    .locale(usLocale)
            )
            return "\(sign)\(formatted)\(tier.suffix)"
        }
    }

    private static func roundHalfUp(_ value: Decimal, scale: Int) -> Decimal {
        var input = value
        var output = Decimal()
        NSDecimalRound(&output, &input, scale, .plain)
        return output
    }
}
