import Foundation
import CryptoKit

/// The account AND server form the ownership boundary. Calendar events never
/// contain credentials or the API origin, and accounts cannot overwrite each other.
enum CalendarOwnership {
    static func scope(server: URL, userID: Int) -> String {
        let origin = server.absoluteString.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        return SHA256.hash(data: Data("\(origin)|\(userID)".utf8)).prefix(12).map { String(format: "%02x", $0) }.joined()
    }
    static func marker(scope: String, key: String) -> URL {
        URL(string: "subscription-detective://renewal/\(scope)/\(key)")!
    }
    static func key(from url: URL?, scope: String) -> String? {
        guard let url, url.scheme == "subscription-detective", url.host == "renewal" else { return nil }
        let parts = url.pathComponents.filter { $0 != "/" }
        guard parts.count == 2, parts[0] == scope else { return nil }
        return parts[1]
    }
}
struct RenewalEventValue: Equatable {
    let key: String
    let title: String
    let start: Date
    let end: Date
    let alarm: Date?
}
struct ExistingRenewalEvent {
    let identifier: String
    let marker: URL?
    let title: String
    let start: Date
    let end: Date
    let isAllDay: Bool
    let alarms: [Date]
}
struct RenewalWrite {
    let existingIdentifier: String?
    let value: RenewalEventValue
}
struct RenewalSyncPlan {
    let writes: [RenewalWrite]
    let removals: [String]
    let count: Int

    static func make(payments: [Payment], existing: [ExistingRenewalEvent], scope: String,
                     today: Date, reminderDays: Int, calendar: Calendar = Dates.calendar) throws -> Self {
        let start = calendar.startOfDay(for: today)
        let end = calendar.date(byAdding: .day, value: 367, to: start)!
        let formatter = Dates.formatter("yyyy-MM-dd")
        formatter.timeZone = calendar.timeZone
        var desired: [String: RenewalEventValue] = [:]
        for payment in payments {
            guard let day = formatter.date(from: payment.date), formatter.string(from: day) == payment.date else {
                throw APIError(status: 0, message: "A renewal date is invalid. Nothing was synced; refresh and try again.")
            }
            guard day >= start, day < end else { continue }
            let alarmDay = calendar.date(byAdding: .day, value: -reminderDays, to: day)!
            let alarm = reminderDays == 0 ? nil : calendar.date(bySettingHour: 9, minute: 0, second: 0, of: alarmDay)
            desired[payment.id] = RenewalEventValue(key: payment.id,
                title: "\(payment.name) renews (\(payment.amount.formatted))", start: day,
                end: calendar.date(byAdding: .day, value: 1, to: day)!, alarm: alarm)
        }
        var matched: [String: ExistingRenewalEvent] = [:]
        var removals: [String] = []
        // Keep history and foreign/manual entries untouched, even if someone
        // adds them to the dedicated calendar. Collapse only our own duplicates.
        for event in existing.sorted(by: { $0.identifier < $1.identifier }) {
            guard event.start >= start,
                  let key = CalendarOwnership.key(from: event.marker, scope: scope) else { continue }
            guard desired[key] != nil, matched[key] == nil else { removals.append(event.identifier); continue }
            matched[key] = event
        }
        var writes: [RenewalWrite] = []
        for key in desired.keys.sorted() {
            let value = desired[key]!
            let old = matched[key]
            if let old, old.title == value.title, old.start == value.start, old.end == value.end,
               old.isAllDay, old.alarms == (value.alarm.map({ [$0] }) ?? []) { continue }
            writes.append(RenewalWrite(existingIdentifier: old?.identifier, value: value))
        }
        return Self(writes: writes, removals: removals, count: desired.count)
    }
}
