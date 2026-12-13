import Foundation
import EventKit
import Combine
import UIKit

@MainActor
final class AppleCalendarSync: ObservableObject {
    struct Configuration: Codable {
        var calendarID: String?
        var enabled = false
        var reminderDays = 3
        var lastSynced: Date?
        var sourceName: String?
    }
    @Published private(set) var configuration = Configuration()
    @Published private(set) var scope: String?
    @Published private(set) var message: String?
    @Published private(set) var error: String?
    private var username = ""
    private let events = EKEventStore()
    private let defaults: UserDefaults
    init(defaults: UserDefaults = .standard) { self.defaults = defaults }
    var connected: Bool { configuration.calendarID != nil }
    var permissionGranted: Bool { EKEventStore.authorizationStatus(for: .event) == .fullAccess }
    private var storageKey: String? { scope.map { "appleCalendarSync.\($0)" } }

    func activate(server: URL, account: Account) {
        let newScope = CalendarOwnership.scope(server: server, userID: account.id)
        guard newScope != scope else { return }
        scope = newScope; username = account.username; message = nil; error = nil
        configuration = storageKey.flatMap { defaults.data(forKey: $0) }.flatMap { try? JSONDecoder().decode(Configuration.self, from: $0) } ?? Configuration()
    }
    func deactivate() { scope = nil; username = ""; configuration = Configuration(); message = nil; error = nil }
    func persist() {
        guard let key = storageKey, let bytes = try? JSONEncoder().encode(configuration) else { return }
        defaults.set(bytes, forKey: key)
    }
    func recordError(_ failure: Error) { error = failure.localizedDescription; message = nil }
    func requestPermission() async throws {
        if permissionGranted { return }
        guard try await events.requestFullAccessToEvents() else {
            throw APIError(status: 0, message: "Calendar access wasn't granted. Allow Full Access for Subscription in iPhone Settings to create and update your renewal events.")
        }
        events.reset()
    }
    func pause() {
        configuration.enabled = false; persist(); error = nil
        message = "Sync paused. Existing calendar events remain."
    }
    func syncIfEnabled(payments: [Payment]) {
        guard configuration.enabled else { return }
        do { try synchronize(payments: payments, allowCreate: false, reminderDays: configuration.reminderDays) }
        catch { recordError(error) }
    }
    func synchronize(payments: [Payment], allowCreate: Bool, reminderDays: Int) throws {
        guard let scope else { return }
        guard permissionGranted else { throw APIError(status: 0, message: "Calendar permission is off. Open sync settings to reconnect.") }
        guard [0, 1, 3, 7].contains(reminderDays) else { throw APIError(status: 0, message: "Choose a supported reminder time.") }
        // Validate the complete server snapshot before creating or modifying anything.
        _ = try RenewalSyncPlan.make(payments: payments, existing: [], scope: scope, today: Date(), reminderDays: reminderDays)
        let calendar = try managedCalendar(allowCreate: allowCreate)
        let existing = ownedCalendarEvents(calendar)
        let plan = try RenewalSyncPlan.make(payments: payments, existing: existing.map(snapshot), scope: scope, today: Date(), reminderDays: reminderDays)
        let byID = Dictionary(existing.map { ($0.calendarItemIdentifier, $0) }, uniquingKeysWith: { first, _ in first })
        do {
            for id in plan.removals { if let event = byID[id] { try events.remove(event, span: .thisEvent, commit: false) } }
            for write in plan.writes {
                let event = write.existingIdentifier.flatMap { byID[$0] } ?? EKEvent(eventStore: events)
                event.calendar = calendar
                apply(write.value, to: event, scope: scope)
                try events.save(event, span: .thisEvent, commit: false)
            }
            if !plan.writes.isEmpty || !plan.removals.isEmpty { try events.commit() }
        } catch {
            // Don't retain uncommitted mutations or mark a failed batch as synced.
            events.reset()
            throw error
        }
        configuration.enabled = true
        configuration.reminderDays = reminderDays
        configuration.lastSynced = Date()
        configuration.sourceName = calendar.source.title
        persist(); error = nil
        message = "\(plan.count) renewals synced to Apple Calendar."
    }
    private func managedCalendar(allowCreate: Bool) throws -> EKCalendar {
        if let id = configuration.calendarID, let calendar = events.calendar(withIdentifier: id) {
            guard calendar.allowsContentModifications else { throw APIError(status: 0, message: "Your renewal calendar is read-only. Make it writable in Calendar and try again.") }
            return calendar
        }
        guard allowCreate else { throw APIError(status: 0, message: "Your renewal calendar was removed. Reconnect to create a new one.") }
        // Respect the user's default Calendar account. A local source is a fallback
        // only when no writable default calendar exists. Never select a calendar by title.
        let defaultCalendar = events.defaultCalendarForNewEvents
        let source = defaultCalendar?.allowsContentModifications == true ? defaultCalendar?.source : events.sources.first { $0.sourceType == .local }
        guard let source else { throw APIError(status: 0, message: "No writable Calendar account is available. Set up iCloud Calendar or a local calendar in Apple Calendar, then try again.") }
        let calendar = EKCalendar(for: .event, eventStore: events)
        calendar.title = "Subscription Detective · \(username)"
        calendar.source = source
        calendar.cgColor = UIColor(red: 0.09, green: 0.19, blue: 0.16, alpha: 1).cgColor
        try events.saveCalendar(calendar, commit: true)
        configuration.calendarID = calendar.calendarIdentifier
        configuration.sourceName = source.title
        // Persist the calendar ID immediately. A later event failure must reuse it,
        // not create another calendar on the next attempt.
        persist()
        return calendar
    }
    private func ownedCalendarEvents(_ calendar: EKCalendar) -> [EKEvent] {
        let start = Dates.calendar.startOfDay(for: Date())
        // EventKit's maximum query range is four years. Our own horizon is 366
        // days; this wider range also catches future entries moved by the user.
        let end = Dates.calendar.date(byAdding: .year, value: 4, to: start)!
        let predicate = events.predicateForEvents(withStart: start, end: end, calendars: [calendar])
        return events.events(matching: predicate)
    }
    func snapshot(_ event: EKEvent) -> ExistingRenewalEvent {
        let rawEnd: Date = event.endDate
        // EventKit exposes all-day ends as 23:59:59; the planner uses an
        // exclusive next-midnight boundary. Preserve already-exclusive ends.
        let dayEnd = Dates.calendar.dateInterval(of: .day, for: rawEnd)?.end
        let end = event.isAllDay && dayEnd.map({ (0...1).contains($0.timeIntervalSince(rawEnd)) }) == true ? dayEnd! : rawEnd
        return ExistingRenewalEvent(identifier: event.calendarItemIdentifier, marker: event.url,
            title: event.title ?? "", start: event.startDate, end: end,
            isAllDay: event.isAllDay, alarms: (event.alarms ?? []).map { $0.absoluteDate ?? event.startDate.addingTimeInterval($0.relativeOffset) })
    }
    /// Only called after the user confirms removal in our settings sheet.
    func removeFutureEvents() throws {
        guard let scope, let id = configuration.calendarID else { return }
        guard permissionGranted else { throw APIError(status: 0, message: "Allow Calendar access before removing synced events.") }
        guard let calendar = events.calendar(withIdentifier: id) else {
            configuration = Configuration(); persist(); return
        }
        let managed = ownedCalendarEvents(calendar).filter {
            $0.startDate >= Dates.calendar.startOfDay(for: Date()) && CalendarOwnership.key(from: $0.url, scope: scope) != nil
        }
        do {
            for event in managed { try events.remove(event, span: .thisEvent, commit: false) }
            if !managed.isEmpty { try events.commit() }
        } catch { events.reset(); throw error }
        configuration.enabled = false; configuration.lastSynced = nil; persist()
        error = nil; message = "Future synced events removed. Past events and other entries were kept."
    }
    func apply(_ value: RenewalEventValue, to event: EKEvent, scope: String) {
        event.title = value.title
        // Set times before allDay. Assigning a timezone after allDay turns it
        // back into a timed event; assigning an exclusive end while already
        // all-day can extend it by another day.
        event.isAllDay = false
        event.timeZone = nil
        event.startDate = value.start
        event.endDate = value.end
        event.isAllDay = true
        event.url = CalendarOwnership.marker(scope: scope, key: value.key)
        event.notes = "Managed by Subscription Detective. Edit this subscription in the app; changes here may be replaced during the next sync."
        event.alarms = value.alarm.map { [EKAlarm(absoluteDate: $0)] } ?? []
        if event.calendar?.supportedEventAvailabilities.contains(.free) == true { event.availability = .free }
    }
}
