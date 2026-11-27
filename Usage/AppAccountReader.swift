import Darwin
import Foundation

struct AppAccountIdentity: Decodable, Hashable, Sendable {
    let name: String
    let email: String

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        let name = try container.decode(String.self, forKey: .name)
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let email = try container.decode(String.self, forKey: .email)
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let parts = email.split(separator: "@", omittingEmptySubsequences: false)
        guard !name.isEmpty, parts.count == 2, parts.allSatisfy({ !$0.isEmpty }),
              email.rangeOfCharacter(from: .whitespacesAndNewlines.union(.controlCharacters)) == nil else {
            throw DecodingError.dataCorruptedError(forKey: .email, in: container, debugDescription: "Invalid account identity")
        }
        self.name = name
        self.email = email
    }

    private enum CodingKeys: String, CodingKey {
        case name, email
    }
}

actor AppAccountReader {
    private struct Endpoint: Decodable, Sendable {
        let pid: Int32
        let httpPort: Int
        let csrfToken: String

        var request: URLRequest? {
            guard pid > 1, kill(pid, 0) == 0, (1...65535).contains(httpPort),
                  !csrfToken.isEmpty, csrfToken.utf8.allSatisfy({ (0x20...0x7E).contains($0) }),
                  let url = URL(string: "http://127.0.0.1:\(httpPort)/exa.language_server_pb.LanguageServerService/GetUserStatus") else {
                return nil
            }
            var request = URLRequest(url: url)
            request.httpMethod = "POST"
            request.httpBody = Data("{}".utf8)
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.setValue("1", forHTTPHeaderField: "Connect-Protocol-Version")
            request.setValue(csrfToken, forHTTPHeaderField: "x-codeium-csrf-token")
            return request
        }
    }

    private struct StatusResponse: Decodable {
        let userStatus: AppAccountIdentity
    }

    private final class LocalSessionDelegate: NSObject, URLSessionTaskDelegate {
        func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                        newRequest request: URLRequest, completionHandler: @escaping @Sendable (URLRequest?) -> Void) {
            // Never forward the daemon's temporary request token to another endpoint.
            completionHandler(nil)
        }
    }

    private let directory: URL
    private let session: URLSession
    private let ownsSession: Bool

    init(
        geminiRoot: URL = FileManager.default.homeDirectoryForCurrentUser.appending(path: ".gemini"),
        session: URLSession? = nil
    ) {
        directory = geminiRoot.appending(path: "antigravity/daemon", directoryHint: .isDirectory)
        if let session {
            self.session = session
            ownsSession = false
        } else {
            let configuration = URLSessionConfiguration.ephemeral
            configuration.connectionProxyDictionary = [
                "HTTPEnable": 0, "HTTPSEnable": 0, "SOCKSEnable": 0,
                "ProxyAutoConfigEnable": 0, "ProxyAutoDiscoveryEnable": 0,
            ]
            configuration.httpShouldSetCookies = false
            configuration.timeoutIntervalForRequest = 2
            configuration.timeoutIntervalForResource = 3
            self.session = URLSession(configuration: configuration, delegate: LocalSessionDelegate(), delegateQueue: nil)
            ownsSession = true
        }
    }

    deinit {
        if ownsSession {
            session.invalidateAndCancel()
        }
    }

    func currentAccounts() async -> [AppAccountIdentity] {
        guard FileSystemProbe.isDirectory(directory.deletingLastPathComponent()),
              FileSystemProbe.isDirectory(directory) else {
            return []
        }
        let paths = (try? FileManager.default.contentsOfDirectory(at: directory, includingPropertiesForKeys: nil)) ?? []
        let requests = paths.filter {
            $0.lastPathComponent.wholeMatch(of: /(?:hub|ls)_[a-f0-9-]+\.json/) != nil
        }.compactMap { readEndpoint(at: $0)?.request }

        return await withTaskGroup(of: AppAccountIdentity?.self) { group in
            for request in requests {
                group.addTask { [session] in await Self.readAccount(request, session: session) }
            }
            var accounts: [AppAccountIdentity] = []
            for await account in group {
                if let account { accounts.append(account) }
            }
            var seen: Set<String> = []
            return accounts.sorted { ($0.name, $0.email) < ($1.name, $1.email) }
                .filter { seen.insert($0.email.lowercased()).inserted }
        }
    }

    private func readEndpoint(at url: URL) -> Endpoint? {
        let descriptor = url.withUnsafeFileSystemRepresentation { path in
            path.map { open($0, O_RDONLY | O_NOFOLLOW | O_NONBLOCK) } ?? -1
        }
        guard descriptor >= 0 else { return nil }
        let file = FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)
        defer { try? file.close() }
        var info = stat()
        guard fstat(descriptor, &info) == 0, info.st_mode & S_IFMT == S_IFREG,
              info.st_uid == geteuid(), info.st_mode & 0o022 == 0,
              let data = try? file.read(upToCount: 65_537), data.count <= 65_536 else { return nil }
        return try? JSONDecoder().decode(Endpoint.self, from: data)
    }

    private static func readAccount(_ request: URLRequest, session: URLSession) async -> AppAccountIdentity? {
        do {
            let (bytes, response) = try await session.bytes(for: request)
            let limit = 1_048_576
            guard (response as? HTTPURLResponse)?.statusCode == 200, response.expectedContentLength <= limit else {
                return nil
            }
            var data = Data()
            if response.expectedContentLength > 0 {
                data.reserveCapacity(Int(response.expectedContentLength))
            }
            for try await byte in bytes {
                guard data.count < limit else { return nil }
                data.append(byte)
            }
            return try JSONDecoder().decode(StatusResponse.self, from: data).userStatus
        } catch {
            return nil
        }
    }
}
