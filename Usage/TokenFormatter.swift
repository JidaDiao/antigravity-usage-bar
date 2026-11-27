import Foundation

enum TokenFormatter {
    private struct Tier {
        let divisor: Decimal
        let suffix: String
    }

    private static let tiers: [Tier] = [
        Tier(divisor: Decimal(1_000), suffix: "K"),
        Tier(divisor: Decimal(1_000_000), suffix: "M"),
        Tier(divisor: Decimal(1_000_000_000), suffix: "B"),
        Tier(divisor: Decimal(1_000_000_000_000), suffix: "T"),
    ]

    private static let usLocale = Locale(identifier: "en_US")

    static func exact(_ value: Decimal) -> String {
        value.formatted(.number.grouping(.automatic).precision(.fractionLength(0)).locale(usLocale))
    }

    static func exact(_ value: Int) -> String {
        value.formatted(.number.grouping(.automatic).locale(usLocale))
    }

    static func compact(_ value: Decimal) -> String {
        formatCompact(value, fixedScale: nil)
    }

    static func compactAxis(_ value: Double) -> String {
        guard value.isFinite else { return "0" }
        let decimalValue = Decimal(value)
        guard decimalValue.isFinite else { return "0" }
        return formatCompact(decimalValue, fixedScale: 1)
    }

    private static func formatCompact(_ value: Decimal, fixedScale: Int?) -> String {
        guard value.isFinite else { return "0" }
        let negative = value < 0
        let magnitude = negative ? -value : value
        let sign = negative ? "-" : ""

        if magnitude < Decimal(1_000) {
            let roundedInteger = roundHalfUp(magnitude, scale: 0)
            if roundedInteger < Decimal(1_000) {
                let text = roundedInteger.formatted(
                    .number
                        .grouping(.never)
                        .precision(.fractionLength(0))
                        .locale(usLocale)
                )
                return sign + text
            }
            // Values like 999.6 round up to 1,000 and should promote cleanly to 1K.
            return formatTiered(roundedInteger, sign: sign, fixedScale: fixedScale)
        }

        return formatTiered(magnitude, sign: sign, fixedScale: fixedScale)
    }

    private static func formatTiered(_ magnitude: Decimal, sign: String, fixedScale: Int?) -> String {
        var tierIndex = 0
        while tierIndex + 1 < tiers.count, magnitude >= tiers[tierIndex + 1].divisor {
            tierIndex += 1
        }

        while true {
            let tier = tiers[tierIndex]
            let scaled = magnitude / tier.divisor
            let fractionDigits = fixedScale ?? (scaled < Decimal(100) ? 2 : 1)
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

    private static func roundHalfUp(_ value: Decimal, scale: Int) -> Decimal {
        var input = value
        var output = Decimal()
        NSDecimalRound(&output, &input, scale, .plain)
        return output
    }
}
