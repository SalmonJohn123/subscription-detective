import SwiftUI
import Combine

@MainActor
final class AppStore: ObservableObject {
    let api: APIClient
    let calendarSync = AppleCalendarSync()
    @Published var user: Account?
    @Published var restoring = true
    @Published var loading = false
    @Published var error: String?
    @Published var subscriptions: [Subscription] = []
    @Published var summary: Summary?
    @Published var budget: Budget?
    @Published var cashflow: [CashMonth] = []
    @Published var notices = Notices(unread: 0, notifications: [])
    @Published var selectedTab = 0
    private var generation = 0
    private var refreshAgain = false
    init() {
        #if DEBUG
        if ProcessInfo.processInfo.arguments.contains("-ui-testing") {
            api = APIClient(address: APIClient.defaultAddress)
            api.clearCookies()
            return
        }
        #endif
        api = APIClient(address: UserDefaults.standard.string(forKey: "serverAddress") ?? APIClient.defaultAddress)
    }
    func restore() async {
        defer { restoring = false }
        do { user = try await api.request("/api/auth/me"); await refresh() }
        catch let failure as APIError where failure.status == 401 { user = nil }
        catch { self.error = "Cannot connect to your server. \(error.localizedDescription)" }
    }
    func authenticate(username: String, password: String, register: Bool) async throws {
        let account: Account = try await api.request("/api/auth/\(register ? "register" : "login")", method: "POST", body: ["username": username, "password": password])
        user = account; generation += 1; await refresh()
    }
    func reset() {
        calendarSync.deactivate(); refreshAgain = false
        generation += 1; user = nil; subscriptions = []; summary = nil; budget = nil
        cashflow = []; notices = Notices(unread: 0, notifications: []); selectedTab = 0; error = nil; loading = false
    }
    func logout() async {
        do { _ = try await api.data("/api/auth/logout", method: "POST") }
        catch { /* Local sign-out also works while the server is unavailable. */ }
        api.clearCookies(); reset()
    }
    func configure(_ address: String) throws {
        try api.configure(address)
        UserDefaults.standard.set(api.baseURL.absoluteString, forKey: "serverAddress")
        reset()
    }
    func handle(_ failure: Error) {
        if let apiError = failure as? APIError, apiError.status == 401 { api.clearCookies(); reset() }
        error = failure.localizedDescription
    }
    func refresh() async {
        guard let user else { return }
        calendarSync.activate(server: api.baseURL, account: user)
        guard !loading else { refreshAgain = true; return }
        loading = true; let current = generation
        defer {
            if current == generation {
                loading = false
                if refreshAgain { refreshAgain = false; Task { await refresh() } }
            }
        }
        do {
            async let list: [Subscription] = api.request("/api/subscriptions")
            // Renewal arithmetic stays on the backend, including month-end anchoring.
            async let totals: Summary = api.request("/api/summary?days=366")
            async let allowance: Budget = api.request("/api/budget")
            async let forecast: [CashMonth] = api.request("/api/cashflow?months=12")
            async let reminders: Notices = api.request("/api/notifications")
            let result = try await (list, totals, allowance, forecast, reminders)
            guard current == generation else { return }
            (subscriptions, summary, budget, cashflow, notices) = result
            error = nil
            if !refreshAgain { calendarSync.syncIfEnabled(payments: result.1.upcoming) }
        } catch { if current == generation { handle(error) } }
    }
    func connectCalendar(reminderDays: Int) async {
        guard let user else { return }
        let current = generation
        calendarSync.activate(server: api.baseURL, account: user)
        do {
            try await calendarSync.requestPermission()
            guard current == generation else { return }
            // Always fetch a full, fresh snapshot before reconciling events.
            // A failed fetch must never be interpreted as an empty account.
            let fresh: Summary = try await api.request("/api/summary?days=366")
            guard current == generation else { return }
            try calendarSync.synchronize(payments: fresh.upcoming, allowCreate: true, reminderDays: reminderDays)
        } catch {
            guard current == generation else { return }
            if (error as? APIError)?.status == 401 { handle(error) }
            else { calendarSync.recordError(error) }
        }
    }
    func renewal(for sub: Subscription) -> String {
        summary?.upcoming.first(where: { $0.subscriptionId == sub.id })?.date ?? sub.nextPayment
    }
    func save(id: Int?, values: [String: Any]) async throws {
        let _: Subscription = try await api.request(id.map { "/api/subscriptions/\($0)" } ?? "/api/subscriptions", method: id == nil ? "POST" : "PATCH", body: values)
        await refresh()
    }
    func remove(_ sub: Subscription) async throws {
        _ = try await api.data("/api/subscriptions/\(sub.id)", method: "DELETE"); await refresh()
    }
}

@main
struct SubscriptionDetectiveApp: App {
    @StateObject private var store = AppStore()
    var body: some Scene {
        WindowGroup {
            RootView().environmentObject(store).tint(Palette.ink).preferredColorScheme(.light).environment(\.locale, Locale(identifier: "en_US"))
                .task { await store.restore() }
        }
    }
}
