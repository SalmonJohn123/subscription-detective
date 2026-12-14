import XCTest
import EventKit
@testable import SubscriptionDetective

/// Opt-in integration test for a dedicated empty simulator. It creates and
/// removes only its own test calendar. Ordinary test runs never request access.
final class CalendarPersistenceTests: XCTestCase {
    @MainActor func testRealEventKitCreateUpdateDeduplicateAndRemove() async throws {
        guard ProcessInfo.processInfo.environment["SD_CALENDAR_QA"] == "1",
              ProcessInfo.processInfo.environment["SIMULATOR_DEVICE_NAME"]?.hasPrefix("Detective Calendar QA") == true else {
            throw XCTSkip("Run CalendarIntegration on a dedicated Detective Calendar QA simulator.")
        }
        XCTAssertEqual(EKEventStore.authorizationStatus(for: .event), .fullAccess,
                       "Pregrant Calendar access only on this isolated QA simulator.")
        guard EKEventStore.authorizationStatus(for: .event) == .fullAccess else { return }
        let suite = "CalendarPersistence-" + UUID().uuidString
        let defaults = UserDefaults(suiteName: suite)!
        let service = AppleCalendarSync(defaults: defaults)
        let observer = EKEventStore()
        service.activate(server: URL(string: "https://calendar-qa.invalid")!, account: Account(id: Int.random(in: 1...1_000_000), username: "QA-" + UUID().uuidString.prefix(6)))
        defer {
            observer.reset()
            if let id = service.configuration.calendarID, let calendar = observer.calendar(withIdentifier: id) {
                try? observer.removeCalendar(calendar, commit: true)
            }
            defaults.removePersistentDomain(forName: suite)
        }
        let today = Dates.calendar.startOfDay(for: Date())
        let day = Dates.calendar.date(byAdding: .day, value: 10, to: today)!
        let nextDay = Dates.calendar.date(byAdding: .day, value: 1, to: day)!
        func payment(on date: Date, cost: Decimal = 10) -> Payment {
            Payment(date: Dates.key(date), subscriptionId: 42, name: "QA Streaming", amount: Money(cost))
        }
        try await service.requestPermission() // Already granted in the empty QA device.
        try service.synchronize(payments: [payment(on: day)], allowCreate: true, reminderDays: 3)
        let calendarID = try XCTUnwrap(service.configuration.calendarID)
        func readEvents() throws -> [EKEvent] {
            observer.reset()
            let cal = try XCTUnwrap(observer.calendar(withIdentifier: calendarID))
            return observer.events(matching: observer.predicateForEvents(withStart: today.addingTimeInterval(-172800), end: today.addingTimeInterval(370 * 86400), calendars: [cal]))
        }
        let first = try readEvents()
        XCTAssertEqual(first.count, 1)
        let initial = try XCTUnwrap(first.first)
        XCTAssertTrue(initial.isAllDay)
        XCTAssertEqual(Dates.key(initial.startDate), Dates.key(day))
        XCTAssertEqual(service.snapshot(initial).end, nextDay)
        let initialPlan = try RenewalSyncPlan.make(payments: [payment(on: day)], existing: [service.snapshot(initial)], scope: service.scope!, today: today, reminderDays: 3)
        XCTAssertTrue(initialPlan.writes.isEmpty, "Persisted events must compare identically on repeat sync.")
        let firstID = initial.calendarItemIdentifier
        try service.synchronize(payments: [payment(on: day)], allowCreate: false, reminderDays: 3)
        let repeated = try readEvents()
        XCTAssertEqual(repeated.count, 1); XCTAssertEqual(repeated.first?.calendarItemIdentifier, firstID)
        try service.synchronize(payments: [payment(on: day, cost: 20)], allowCreate: false, reminderDays: 7)
        let updated = try readEvents()
        XCTAssertEqual(updated.first?.calendarItemIdentifier, firstID)
        XCTAssertEqual(updated.first?.title, "QA Streaming renews ($20.00)")
        XCTAssertEqual(updated.first?.alarms?.count, 1)
        try service.synchronize(payments: [payment(on: nextDay, cost: 20)], allowCreate: false, reminderDays: 0)
        let moved = try readEvents()
        XCTAssertEqual(moved.count, 1)
        XCTAssertEqual(moved.first.map { Dates.key($0.startDate) }, Dates.key(nextDay))
        XCTAssertTrue(moved.first?.alarms?.isEmpty ?? true)

        // Foreign/manual entries and history inside our calendar must survive.
        let cal = try XCTUnwrap(observer.calendar(withIdentifier: calendarID))
        let manual = EKEvent(eventStore: observer); manual.calendar = cal; manual.title = "QA manual entry"
        manual.startDate = day; manual.endDate = day.addingTimeInterval(3600)
        try observer.save(manual, span: .thisEvent, commit: true)
        let history = EKEvent(eventStore: observer); history.calendar = cal; history.title = "QA history"
        history.startDate = today.addingTimeInterval(-86400); history.endDate = today.addingTimeInterval(-82800)
        history.url = CalendarOwnership.marker(scope: service.scope!, key: "42-history")
        try observer.save(history, span: .thisEvent, commit: true)
        try service.synchronize(payments: [], allowCreate: false, reminderDays: 3)
        XCTAssertEqual(Set(try readEvents().compactMap(\.title)), Set(["QA manual entry", "QA history"]))
        try service.synchronize(payments: [payment(on: day)], allowCreate: false, reminderDays: 3)
        XCTAssertEqual(try readEvents().count, 3)
        try service.removeFutureEvents()
        XCTAssertEqual(Set(try readEvents().compactMap(\.title)), Set(["QA manual entry", "QA history"]))
        XCTAssertFalse(service.configuration.enabled)
    }
}
