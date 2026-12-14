import Foundation

struct Money: Codable, Hashable {
    let value: Decimal
    init(_ value: Decimal) { self.value = value }
    init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()
        if let string = try? container.decode(String.self), let decimal = Decimal(string: string, locale: Locale(identifier: "en_US_POSIX")) {
            value = decimal
        } else { value = try container.decode(Decimal.self) }
    }
    func encode(to encoder: Encoder) throws {
        var container = encoder.singleValueContainer()
        try container.encode(NSDecimalNumber(decimal: value).stringValue)
    }
    var double: Double { NSDecimalNumber(decimal: value).doubleValue }
    var formatted: String { value.formatted(.currency(code: "USD").locale(Locale(identifier: "en_US"))) }
    var raw: String { NSDecimalNumber(decimal: value).stringValue }
    static let zero = Money(0)
}
struct Account: Decodable { let id: Int; let username: String }
struct Subscription: Decodable, Identifiable {
    let id: Int; let name: String; let cost: Money; let billingCycle: String
    let category: String; let nextPayment: String; let notes: String?
    let monthlyCost: Money; let annualCost: Money
    var trialEnds: String? = nil         // a free trial: the day it ends and the first charge
}
extension Subscription {
    /// Days until the free trial ends and the first charge (0 = today), or nil if it is not a
    /// trial any more. Same rule as the server: on trial up to and including the end day.
    func trialDaysLeft(today: Date = Date()) -> Int? {
        guard let trialEnds else { return nil }
        let calendar = Calendar.current
        let days = calendar.dateComponents([.day], from: calendar.startOfDay(for: today),
                                           to: calendar.startOfDay(for: Dates.parse(trialEnds))).day ?? 0
        return days >= 0 ? days : nil
    }
    static func trialCountdown(_ days: Int) -> String {
        days == 0 ? "Trial ends today" : days == 1 ? "Trial ends tomorrow" : "Trial ends in \(days) days"
    }
}
struct Payment: Decodable, Identifiable {
    let date: String; let subscriptionId: Int; let name: String; let amount: Money
    var id: String { "\(subscriptionId)-\(date)" }
}
struct Summary: Decodable {
    let count: Int; let totalMonthly: Money; let totalAnnual: Money
    let byCategory: [String: Money]; let upcoming: [Payment]
}
struct BudgetStatus: Decodable {
    let budget: Money; let spent: Money; let remaining: Money; let percent: Int; let level: String
}
struct Budget: Decodable { let monthlyBudget: Money?; let status: BudgetStatus? }
struct CashMonth: Decodable, Identifiable {
    let month: String; let amount: Money
    var id: String { month }
}
struct CalendarDay: Decodable, Identifiable {
    let date: String; let total: Money; let payments: [Payment]
    var id: String { date }
}
struct RenewalCalendar: Decodable { let month: String; let total: Money; let days: [CalendarDay] }
struct Notice: Decodable, Identifiable {
    let id: Int; let kind: String; let subscriptionId: Int; let name: String
    let dueDate: String; let daysLeft: Int; let amount: Money; let unread: Bool; let emailed: Bool
}
struct Notices: Decodable { let unread: Int; let notifications: [Notice] }
struct ReminderSettings: Codable {
    var email: String?; var remindEmail: Bool; var remindDays: Int; var remindBig: Bool
}
struct ImportRow: Decodable, Identifiable {
    let line: Int; let status: String; let name: String; let category: String; let errors: [String: String]
    var id: Int { line }
}
struct ImportReport: Decodable {
    let applied: Bool; let counts: [String: Int]; let ignoredColumns: [String]; let rows: [ImportRow]
}
struct EmailEvidence: Decodable {
    let date: String; let sender: String; let subject: String
    var messageId: String? = nil
    var link: URL? = nil            // Gmail on the web, when the scan knows the account
    var mailAppLink: URL? = nil     // message:// link for Apple Mail
}
struct ScanSuggestion: Decodable, Identifiable {
    let name: String; let status: String; let cost: Money?; let currency: String
    let billingCycle: String; let cycleGuessed: Bool; let nextPayment: String
    let nextPaymentEstimated: Bool; let category: String; let kind: String
    let confidence: String; let note: String; let emails: [EmailEvidence]
    var id: String { name + nextPayment + kind }
}
struct GoogleStatus: Decodable { let ready: Bool; let redirectUri: String }
struct GoogleStart: Decodable { let authUrl: URL; let callbackScheme: String }
struct AiRejected: Decodable { let date: String; let sender: String; let subject: String; let kind: String; let reason: String }
struct AiCheck: Decodable { let model: String; let checked: Int; let skipped: String; let rejected: [AiRejected] }
struct ScanResult: Decodable {
    let emailsChecked: Int; let since: String; let suggestions: [ScanSuggestion]
    var aiCheck: AiCheck? = nil          // null when the server's AI check is off
}
/// GET /api/scan/status: the background Gmail scan
struct ScanStatus: Decodable {
    let state: String                    // none, running, done or failed
    var stage = ""; var done = 0; var total = 0; var seconds = 0
    var error = ""; var result: ScanResult?
    private enum CodingKeys: String, CodingKey { case state, stage, done, total, seconds, error, result }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        state = try c.decode(String.self, forKey: .state)
        stage = try c.decodeIfPresent(String.self, forKey: .stage) ?? ""
        done = try c.decodeIfPresent(Int.self, forKey: .done) ?? 0
        total = try c.decodeIfPresent(Int.self, forKey: .total) ?? 0
        seconds = try c.decodeIfPresent(Int.self, forKey: .seconds) ?? 0
        error = try c.decodeIfPresent(String.self, forKey: .error) ?? ""
        result = try c.decodeIfPresent(ScanResult.self, forKey: .result)
    }
}
struct CancelDestination: Decodable { let url: URL; let official: Bool }
struct CategoryCandidate: Decodable, Hashable { let service: String; let category: String }
struct CategorySuggestion: Decodable {
    let suggested: String?
    var source: String? = nil           // "yours" (picked before), "known" (built-in list) or "online" (Wikidata)
    var description: String? = nil      // what Wikidata says the service is
    var candidates: [CategoryCandidate]? = nil   // "Amazon": several services, no single answer
}
struct Upload { let name: String; let data: Data }

// Date-only values deliberately avoid UTC conversion, which can shift renewal dates.
enum Dates {
    static var calendar: Calendar { Calendar(identifier: .gregorian) }
    static func formatter(_ format: String) -> DateFormatter {
        let f = DateFormatter(); f.calendar = calendar; f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = format; return f
    }
    static func parse(_ string: String) -> Date { formatter("yyyy-MM-dd").date(from: string) ?? Date() }
    static func key(_ date: Date) -> String { formatter("yyyy-MM-dd").string(from: date) }
    static func month(_ date: Date) -> String { formatter("yyyy-MM").string(from: date) }
    static func label(_ string: String) -> String { formatter("MMM d, yyyy").string(from: parse(string)) }
    static func short(_ string: String) -> String { formatter("MMM d").string(from: parse(string)) }
}
