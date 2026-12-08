import Foundation

enum UsageSource: String, CaseIterable, Sendable {
    case app = "App"
    case cli = "CLI"
}

struct SessionKey: Hashable, Sendable {
    let source: UsageSource
    let sessionID: String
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
    let sessionID: String
    let stepIndex: Int?
    let toolCalls: [String]

    init(
        time: Date,
        model: String?,
        source: UsageSource,
        tokens: TokenCounts,
        sessionID: String = "",
        stepIndex: Int? = nil,
        toolCalls: [String] = []
    ) {
        self.time = time
        self.model = model
        self.source = source
        self.tokens = tokens
        self.sessionID = sessionID
        self.stepIndex = stepIndex
        self.toolCalls = toolCalls
    }
}

struct UsageUserInput: Equatable, Sendable {
    let time: Date
    let source: UsageSource
    let sessionID: String
}

struct ParsedTranscript: Equatable, Sendable {
    let responses: [UsageResponse]
    let userInputs: [UsageUserInput]
}

enum TranscriptParser {
    private struct ToolCallItem: Decodable {
        let name: String?
    }

    private enum ParsedLine: Decodable {
        case response(time: Date, model: String?, tokens: TokenCounts, stepIndex: Int?, toolCalls: [String])
        case userInput(time: Date)

        private enum CodingKeys: String, CodingKey {
            case type, model
            case time = "created_at"
            case input = "input_tokens"
            case output = "output_tokens"
            case cache = "cache_read_tokens"
            case stepIndex = "step_index"
            case toolCalls = "tool_calls"
        }

        init(from decoder: Decoder) throws {
            let fields = try decoder.container(keyedBy: CodingKeys.self)
            let type = try fields.decode(String.self, forKey: .type)

            switch type {
            case "PLANNER_RESPONSE":
                let input = try fields.decodeIfPresent(Int64.self, forKey: .input)
                let output = try fields.decodeIfPresent(Int64.self, forKey: .output)
                let cache = try fields.decodeIfPresent(Int64.self, forKey: .cache)
                guard input != nil || output != nil || cache != nil,
                      (input ?? 0) >= 0, (output ?? 0) >= 0, (cache ?? 0) >= 0 else {
                    throw SkippedRecord.irrelevant
                }
                let time = try Self.parseTimestamp(from: fields)
                let model = try fields.decodeIfPresent(String.self, forKey: .model)
                let stepIndex = try? fields.decodeIfPresent(Int.self, forKey: .stepIndex)
                let toolCalls: [String]
                if let decodedTools = try? fields.decodeIfPresent([ToolCallItem].self, forKey: .toolCalls) {
                    toolCalls = decodedTools.compactMap { item in
                        guard let name = item.name?.trimmingCharacters(in: .whitespacesAndNewlines),
                              !name.isEmpty else {
                            return nil
                        }
                        return name
                    }
                } else {
                    toolCalls = []
                }
                let tokens = TokenCounts(
                    input: Decimal(input ?? 0),
                    output: Decimal(output ?? 0),
                    cache: Decimal(cache ?? 0)
                )
                self = .response(
                    time: time,
                    model: model,
                    tokens: tokens,
                    stepIndex: stepIndex,
                    toolCalls: toolCalls
                )

            case "USER_INPUT":
                let time = try Self.parseTimestamp(from: fields)
                self = .userInput(time: time)

            default:
                throw SkippedRecord.irrelevant
            }
        }

        private static let fractionalISO8601 = Date.ISO8601FormatStyle(includingFractionalSeconds: true)
        private static let standardISO8601 = Date.ISO8601FormatStyle()

        private static func parseTimestamp(from fields: KeyedDecodingContainer<CodingKeys>) throws -> Date {
            let timestamp = try fields.decode(String.self, forKey: .time)
            if timestamp.contains(".") {
                return try (try? fractionalISO8601.parse(timestamp)) ?? standardISO8601.parse(timestamp)
            }
            return try (try? standardISO8601.parse(timestamp)) ?? fractionalISO8601.parse(timestamp)
        }
    }

    private enum SkippedRecord: Error {
        case irrelevant
    }

    private static let plannerResponseMarker = Data("PLANNER_RESPONSE".utf8)
    private static let userInputMarker = Data("USER_INPUT".utf8)

    static func parse(_ data: Data, source: UsageSource, sessionID: String = "") -> [UsageResponse] {
        parseTranscript(data, source: source, sessionID: sessionID).responses
    }

    static func parseTranscript(_ data: Data, source: UsageSource, sessionID: String = "") -> ParsedTranscript {
        parseTranscriptWithConsumedBytes(data, source: source, sessionID: sessionID).parsed
    }

    static func parseTranscriptWithConsumedBytes(
        _ data: Data,
        source: UsageSource,
        sessionID: String = ""
    ) -> (parsed: ParsedTranscript, consumedBytes: Int) {
        let decoder = JSONDecoder()
        var responses: [UsageResponse] = []
        var userInputs: [UsageUserInput] = []
        var start = data.startIndex

        // Only consume complete newline-terminated lines so half-written streaming lines wait for the next poll.
        while let newline = data[start...].firstIndex(of: 0x0A) {
            if newline > start {
                let lineData = data[start..<newline]
                // Skip full JSON decoding for large non-usage entries such as TOOL_RESULT or THOUGHT.
                if (lineData.range(of: plannerResponseMarker) != nil || lineData.range(of: userInputMarker) != nil),
                   let line = try? decoder.decode(ParsedLine.self, from: lineData) {
                    switch line {
                    case let .response(time, model, tokens, stepIndex, toolCalls):
                        responses.append(
                            UsageResponse(
                                time: time,
                                model: model,
                                source: source,
                                tokens: tokens,
                                sessionID: sessionID,
                                stepIndex: stepIndex,
                                toolCalls: toolCalls
                            )
                        )
                    case let .userInput(time):
                        userInputs.append(UsageUserInput(time: time, source: source, sessionID: sessionID))
                    }
                }
            }
            start = data.index(after: newline)
        }
        return (
            ParsedTranscript(responses: responses, userInputs: userInputs),
            start - data.startIndex
        )
    }
}
