import Foundation

enum UsageSource: String, CaseIterable, Sendable {
    case app = "App"
    case cli = "CLI"
}

struct TokenCounts: Equatable, Sendable {
    var input: Decimal = 0
    var output: Decimal = 0
    var cache: Decimal = 0

    var total: Decimal { input + output + cache }

    var cacheShare: Decimal? {
        let inputWithCache = input + cache
        return inputWithCache > 0 ? cache / inputWithCache : nil
    }

    static func += (lhs: inout Self, rhs: Self) {
        lhs.input += rhs.input
        lhs.output += rhs.output
        lhs.cache += rhs.cache
    }
}

struct UsageResponse: Equatable, Sendable {
    let time: Date
    let model: String?
    let source: UsageSource
    let tokens: TokenCounts
}

enum TranscriptParser {
    private struct Record: Decodable {
        let time: Date
        let model: String?
        let tokens: TokenCounts

        private enum CodingKeys: String, CodingKey {
            case type, model
            case time = "created_at"
            case input = "input_tokens"
            case output = "output_tokens"
            case cache = "cache_read_tokens"
        }

        init(from decoder: Decoder) throws {
            let fields = try decoder.container(keyedBy: CodingKeys.self)
            guard try fields.decode(String.self, forKey: .type) == "PLANNER_RESPONSE" else {
                throw SkippedRecord.irrelevant
            }
            let input = try fields.decodeIfPresent(Int64.self, forKey: .input)
            let output = try fields.decodeIfPresent(Int64.self, forKey: .output)
            let cache = try fields.decodeIfPresent(Int64.self, forKey: .cache)
            guard input != nil || output != nil || cache != nil,
                  (input ?? 0) >= 0, (output ?? 0) >= 0, (cache ?? 0) >= 0 else {
                throw SkippedRecord.irrelevant
            }
            let timestamp = try fields.decode(String.self, forKey: .time)
            let fractional = Date.ISO8601FormatStyle(includingFractionalSeconds: true)
            time = try (try? fractional.parse(timestamp)) ?? Date.ISO8601FormatStyle().parse(timestamp)
            model = try fields.decodeIfPresent(String.self, forKey: .model)
            tokens = TokenCounts(
                input: Decimal(input ?? 0),
                output: Decimal(output ?? 0),
                cache: Decimal(cache ?? 0)
            )
        }
    }

    private enum SkippedRecord: Error {
        case irrelevant
    }

    static func parse(_ data: Data, source: UsageSource) -> [UsageResponse] {
        let decoder = JSONDecoder()
        var responses: [UsageResponse] = []
        var start = data.startIndex

        // A writer may have appended a valid JSON object without committing its newline yet.
        while let newline = data[start...].firstIndex(of: 0x0A) {
            if newline > start, let record = try? decoder.decode(Record.self, from: data[start..<newline]) {
                responses.append(
                    UsageResponse(time: record.time, model: record.model, source: source, tokens: record.tokens)
                )
            }
            start = data.index(after: newline)
        }
        return responses
    }
}
