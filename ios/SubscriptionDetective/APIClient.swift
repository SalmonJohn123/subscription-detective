import Foundation

struct APIError: LocalizedError {
    let status: Int
    let message: String
    var errorDescription: String? { message }
}

@MainActor
final class APIClient {
    static let defaultAddress = "http://127.0.0.1:8000"
    private(set) var baseURL: URL
    private let session: URLSession
    let decoder: JSONDecoder = {
        let decoder = JSONDecoder(); decoder.keyDecodingStrategy = .convertFromSnakeCase; return decoder
    }()
    init(address: String) {
        baseURL = (try? Self.validate(address)) ?? URL(string: Self.defaultAddress)!
        let config = URLSessionConfiguration.default
        config.requestCachePolicy = .reloadIgnoringLocalCacheData
        config.urlCache = nil
        config.timeoutIntervalForRequest = 30
        config.timeoutIntervalForResource = 180
        session = URLSession(configuration: config)
    }
    static func validate(_ address: String) throws -> URL {
        guard let parts = URLComponents(string: address.trimmingCharacters(in: .whitespacesAndNewlines)),
              let host = parts.host, parts.user == nil, parts.password == nil,
              parts.query == nil, parts.fragment == nil,
              (parts.path.isEmpty || parts.path == "/"),
              let url = parts.url else {
            throw APIError(status: 0, message: "Enter a server origin, such as https://api.example.com, without a path or credentials.")
        }
        let loopback = ["localhost", "127.0.0.1", "[::1]", "::1"].contains(host)
        guard parts.scheme == "https" || (parts.scheme == "http" && loopback) else {
            throw APIError(status: 0, message: "Use HTTPS for a remote server. HTTP is only available for local development on this Mac.")
        }
        return url
    }
    func clearCookies() {
        for cookie in HTTPCookieStorage.shared.cookies(for: baseURL) ?? [] { HTTPCookieStorage.shared.deleteCookie(cookie) }
    }
    func configure(_ address: String) throws {
        let url = try Self.validate(address)
        clearCookies(); baseURL = url
    }
    /// `timeout`: for slow requests such as mailbox scans, which can take a minute or more.
    func data(_ path: String, method: String = "GET", body: [String: Any]? = nil, upload: [Upload]? = nil, field: String = "file", timeout: TimeInterval? = nil) async throws -> Data {
        guard let url = URL(string: path, relativeTo: baseURL)?.absoluteURL,
              url.host == baseURL.host else { throw APIError(status: 0, message: "Invalid API address.") }
        var request = URLRequest(url: url); request.httpMethod = method
        if let timeout { request.timeoutInterval = timeout }
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let body {
            request.httpBody = try JSONSerialization.data(withJSONObject: body)
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        if let upload {
            let boundary = "SD-\(UUID().uuidString)"
            var bytes = Data()
            for file in upload {
                let safeName = file.name.replacingOccurrences(of: "\"", with: "_").replacingOccurrences(of: "\r", with: "").replacingOccurrences(of: "\n", with: "")
                bytes.append(Data("--\(boundary)\r\nContent-Disposition: form-data; name=\"\(field)\"; filename=\"\(safeName)\"\r\nContent-Type: application/octet-stream\r\n\r\n".utf8))
                bytes.append(file.data); bytes.append(Data("\r\n".utf8))
            }
            bytes.append(Data("--\(boundary)--\r\n".utf8))
            request.httpBody = bytes
            request.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")
        }
        let (bytes, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse else { throw APIError(status: 0, message: "The server returned an invalid response.") }
        guard (200..<300).contains(http.statusCode) else {
            let json = (try? JSONSerialization.jsonObject(with: bytes)) as? [String: Any]
            throw APIError(status: http.statusCode, message: Self.describe(json?["detail"]) ?? "The server returned HTTP \(http.statusCode). Please try again.")
        }
        return bytes
    }
    func request<T: Decodable>(_ path: String, method: String = "GET", body: [String: Any]? = nil, upload: [Upload]? = nil, field: String = "file", timeout: TimeInterval? = nil) async throws -> T {
        let bytes = try await data(path, method: method, body: body, upload: upload, field: field, timeout: timeout)
        do { return try decoder.decode(T.self, from: bytes) }
        catch { throw APIError(status: 0, message: "The server response doesn't match this app version. \(error.localizedDescription)") }
    }
    private static func describe(_ detail: Any?) -> String? {
        if let text = detail as? String { return text }
        if let dictionary = detail as? [String: Any] {
            return dictionary.sorted { $0.key < $1.key }.compactMap { key, value in
                describe(value).map { key == "errors" ? $0 : "\(key.replacingOccurrences(of: "_", with: " ")): \($0)" }
            }.joined(separator: "\n")
        }
        if let items = detail as? [[String: Any]] { return items.compactMap { $0["msg"] as? String }.joined(separator: "\n") }
        return nil
    }
}
