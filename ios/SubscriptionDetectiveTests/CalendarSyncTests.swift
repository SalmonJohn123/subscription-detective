import XCTest
import EventKit
@testable import SubscriptionDetective

final class CalendarSyncTests: XCTestCase {
    private let scope = "account-one"
    private var calendar: Calendar {
        var c = Calendar(identifier: .gregorian); c.timeZone = TimeZone(identifier: "America/Los_Angeles")!; return c
    }
    private func date(_ key: String) -> Date { let f = Dates.formatter("yyyy-MM-dd"); f.timeZone = calendar.timeZone; return f.date(from: key)! }
    private func payment(_ day: String = "2026-12-15", cost: Decimal = Decimal(string: "15.49")!, id: Int = 1) -> Payment {
        Payment(date: day, subscriptionId: id, name: "Netflix", amount: Money(cost))
    }
    private func plan(_ payments: [Payment], existing: [ExistingRenewalEvent] = [], today: String = "2026-12-07", reminder: Int = 3) throws -> RenewalSyncPlan {
        try RenewalSyncPlan.make(payments: payments, existing: existing, scope: scope, today: date(today), reminderDays: reminder, calendar: calendar)
    }
    private func existing(_ value: RenewalEventValue, id: String = "event-1", scope: String? = nil) -> ExistingRenewalEvent {
        ExistingRenewalEvent(identifier: id, marker: CalendarOwnership.marker(scope: scope ?? self.scope, key: value.key), title: value.title, start: value.start, end: value.end, isAllDay: true, alarms: value.alarm.map { [$0] } ?? [])
    }
    func testRepeatedSyncDoesNotCreateOrModifyDuplicates() throws {
        let first = try plan([payment(), payment()])
        XCTAssertEqual(first.count, 1); XCTAssertEqual(first.writes.count, 1)
        let repeatPlan = try plan([payment()], existing: [existing(first.writes[0].value)])
        XCTAssertTrue(repeatPlan.writes.isEmpty); XCTAssertTrue(repeatPlan.removals.isEmpty)
    }
    func testPriceChangeUpdatesSameEventIdentifier() throws {
        let value = try plan([payment()]).writes[0].value
        let updated = try plan([payment(cost: Decimal(string: "19.99")!)], existing: [existing(value)])
        XCTAssertEqual(updated.writes.count, 1)
        XCTAssertEqual(updated.writes[0].existingIdentifier, "event-1")
        XCTAssertEqual(updated.writes[0].value.title, "Netflix renews ($19.99)")
        XCTAssertTrue(updated.removals.isEmpty)
    }
    func testDateChangeReplacesFutureEventAndKeepsHistoryAndForeignEvents() throws {
        let old = try plan([payment()]).writes[0].value
        let history = RenewalEventValue(key: "1-2026-11-15", title: "Old", start: date("2026-11-15"), end: date("2026-11-16"), alarm: nil)
        let changes = try plan([payment("2026-12-20")], existing: [existing(old), existing(history, id: "history"), existing(old, id: "foreign", scope: "another-account")])
        XCTAssertEqual(changes.removals, ["event-1"])
        XCTAssertEqual(changes.writes[0].value.start, date("2026-12-20"))
        XCTAssertNil(changes.writes[0].existingIdentifier)
    }
    func testDeletedSubscriptionRemovesOnlyOwnedFutureEvents() throws {
        let value = try plan([payment()]).writes[0].value
        let manual = ExistingRenewalEvent(identifier: "manual", marker: nil, title: "Doctor", start: value.start, end: value.end, isAllDay: true, alarms: [])
        let changes = try plan([], existing: [existing(value), existing(value, id: "foreign", scope: "other"), manual])
        XCTAssertEqual(changes.removals, ["event-1"]); XCTAssertTrue(changes.writes.isEmpty)
    }
    func testExistingDuplicatesAreCollapsedWithinOwnershipBoundary() throws {
        let value = try plan([payment()]).writes[0].value
        let changes = try plan([payment()], existing: [existing(value, id: "a"), existing(value, id: "b"), existing(value, id: "c", scope: "other")])
        XCTAssertEqual(changes.removals, ["b"]); XCTAssertTrue(changes.writes.isEmpty)
    }
    func testAllDayEndAndReminderRespectDaylightSavingTime() throws {
        let value = try plan([payment("2026-03-08")], today: "2026-03-01", reminder: 1).writes[0].value
        XCTAssertEqual(value.end.timeIntervalSince(value.start), 23 * 3600)
        XCTAssertEqual(calendar.component(.hour, from: value.alarm!), 9)
        XCTAssertEqual(calendar.component(.day, from: value.alarm!), 7)
    }
    func testReminderChangeUpdatesAndCanRemoveAlarm() throws {
        let value = try plan([payment()]).writes[0].value
        let changes = try plan([payment()], existing: [existing(value)], reminder: 0)
        XCTAssertEqual(changes.writes[0].existingIdentifier, "event-1")
        XCTAssertNil(changes.writes[0].value.alarm)
    }
    func testInvalidServerDateAbortsPlanning() {
        XCTAssertThrowsError(try plan([payment("not-a-date")]))
        XCTAssertThrowsError(try plan([payment("2026-02-30")]))
    }
    func testPastAndBeyondHorizonPaymentsAreNotWritten() throws {
        let changes = try plan([payment("2026-12-06"), payment("2028-01-01")])
        XCTAssertTrue(changes.writes.isEmpty)
    }
    func testOwnershipDependsOnBothServerAndAccount() {
        let a = CalendarOwnership.scope(server: URL(string: "https://a.example")!, userID: 1)
        XCTAssertEqual(a, CalendarOwnership.scope(server: URL(string: "https://a.example/")!, userID: 1))
        XCTAssertNotEqual(a, CalendarOwnership.scope(server: URL(string: "https://b.example")!, userID: 1))
        XCTAssertNotEqual(a, CalendarOwnership.scope(server: URL(string: "https://a.example")!, userID: 2))
        XCTAssertNil(CalendarOwnership.key(from: URL(string: "https://renewal/\(a)/1"), scope: a))
        XCTAssertEqual(CalendarOwnership.key(from: CalendarOwnership.marker(scope: a, key: "1-2026-12-15"), scope: a), "1-2026-12-15")
    }
    @MainActor func testEventKitFieldsArePreparedWithoutRequestingPermission() throws {
        let value = try plan([payment()]).writes[0].value
        let service = AppleCalendarSync()
        let eventStore = EKEventStore()
        let event = EKEvent(eventStore: eventStore)
        service.apply(value, to: event, scope: scope)
        XCTAssertEqual(event.title, "Netflix renews ($15.49)")
        XCTAssertTrue(event.isAllDay)
        XCTAssertEqual(event.startDate, value.start); XCTAssertEqual(event.endDate, value.end.addingTimeInterval(-1))
        XCTAssertNil(event.timeZone)
        service.apply(value, to: event, scope: scope)
        XCTAssertEqual(event.endDate, value.end.addingTimeInterval(-1))
        let repeatPlan = try plan([payment()], existing: [service.snapshot(event)])
        XCTAssertTrue(repeatPlan.writes.isEmpty)
        XCTAssertEqual(event.alarms?.first?.absoluteDate, value.alarm)
        XCTAssertEqual(CalendarOwnership.key(from: event.url, scope: scope), value.key)
    }
    @MainActor func testSyncPreferenceDoesNotLeakAcrossAccounts() throws {
        let suite = "CalendarSyncTests-" + UUID().uuidString
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        let server = URL(string: "https://a.example")!
        let accountScope = CalendarOwnership.scope(server: server, userID: 1)
        var saved = AppleCalendarSync.Configuration(); saved.enabled = true; saved.calendarID = "calendar-one"
        defaults.set(try JSONEncoder().encode(saved), forKey: "appleCalendarSync.\(accountScope)")
        let service = AppleCalendarSync(defaults: defaults)
        service.activate(server: server, account: Account(id: 1, username: "alice"))
        XCTAssertTrue(service.configuration.enabled)
        service.deactivate()
        service.activate(server: server, account: Account(id: 2, username: "bob"))
        XCTAssertFalse(service.configuration.enabled); XCTAssertNil(service.configuration.calendarID)
        service.activate(server: server, account: Account(id: 1, username: "alice"))
        service.pause()
        let stored = try JSONDecoder().decode(AppleCalendarSync.Configuration.self, from: defaults.data(forKey: "appleCalendarSync.\(accountScope)")!)
        XCTAssertFalse(stored.enabled); XCTAssertEqual(stored.calendarID, "calendar-one")
    }
}
