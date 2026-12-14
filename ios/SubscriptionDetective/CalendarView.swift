import SwiftUI

struct CalendarView: View {
    @EnvironmentObject var store: AppStore
    @State private var month = Dates.calendar.date(from: Dates.calendar.dateComponents([.year, .month], from: Date()))!
    @State private var calendar: RenewalCalendar?
    @State private var selected: String?
    @State private var loading = false
    @State private var error: String?
    @State private var exportURL: URL?
    @State private var exporting = false
    @State private var syncSettings = false
    private var days: [Date?] {
        let leading = (Dates.calendar.component(.weekday, from: month) + 5) % 7
        let count = Dates.calendar.range(of: .day, in: .month, for: month)?.count ?? 30
        return Array(repeating: nil, count: leading) + (0..<count).map { Dates.calendar.date(byAdding: .day, value: $0, to: month) }
    }
    private var refreshKey: String {
        Dates.month(month) + store.subscriptions.map { "\($0.id):\($0.cost.raw):\($0.nextPayment):\($0.billingCycle)" }.joined(separator: ";")
    }
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                VStack(alignment: .leading, spacing: 6) { Text("No more surprises.").font(.system(size: 31, weight: .semibold, design: .rounded)).tracking(-1); Text("Every renewal, right where you can see it.").font(.subheadline).foregroundStyle(Palette.muted) }
                CalendarSyncCard(sync: store.calendarSync) { syncSettings = true }
                VStack(spacing: 20) {
                    HStack {
                        Button { move(-1) } label: { Image(systemName: "chevron.left").frame(width: 35, height: 40) }.accessibilityLabel("Previous month").disabled(Dates.month(month) <= "2000-01")
                        Spacer(); Text(Dates.formatter("MMMM yyyy").string(from: month)).font(.headline); Spacer()
                        Button { move(1) } label: { Image(systemName: "chevron.right").frame(width: 35, height: 40) }.accessibilityLabel("Next month").disabled(Dates.month(month) >= "2100-12")
                    }
                    LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 3), count: 7), spacing: 8) {
                        ForEach(Array(["M", "T", "W", "T", "F", "S", "S"].enumerated()), id: \.offset) { _, letter in Text(letter).font(.system(size: 11, weight: .medium)).foregroundStyle(Palette.muted).frame(height: 20) }
                        ForEach(Array(days.enumerated()), id: \.offset) { _, date in
                            if let date {
                                let key = Dates.key(date)
                                Button { selected = selected == key ? nil : key } label: {
                                    VStack(spacing: 5) {
                                        Text("\(Dates.calendar.component(.day, from: date))").font(.system(size: 14, weight: Dates.calendar.isDateInToday(date) ? .bold : .regular))
                                        Circle().fill(calendar?.days.contains(where: { $0.date == key }) == true ? (selected == key ? Palette.lime : Palette.ink) : .clear).frame(width: 4, height: 4)
                                    }.frame(maxWidth: .infinity).frame(height: 41)
                                        .background(selected == key ? Palette.ink : (Dates.calendar.isDateInToday(date) ? Palette.sage : .clear), in: RoundedRectangle(cornerRadius: 12))
                                        .foregroundStyle(selected == key ? .white : Palette.ink)
                                }.accessibilityLabel(Dates.label(key))
                            } else { Color.clear.frame(height: 41) }
                        }
                    }.disabled(loading)
                    HStack { Text("Scheduled this month").font(.caption).foregroundStyle(Palette.muted); Spacer(); Text(calendar?.total.formatted ?? "—").font(.title3.weight(.semibold)) }
                }.card()
                if loading { ProgressView().frame(maxWidth: .infinity) }
                if let error { ErrorMessage(text: error); Button("Retry") { Task { await load() } } }
                HStack { SectionTitle(title: selected.map(Dates.short) ?? "This month"); if selected != nil { Button("Show all") { selected = nil }.font(.caption) } }
                if !loading, let calendar {
                    let visible = calendar.days.filter { selected == nil || $0.date == selected }
                    if visible.isEmpty { EmptyCard(icon: "calendar.badge.checkmark", title: "A little breathing room", message: "No renewals scheduled for \(selected == nil ? "this month" : "this day").") }
                    ForEach(visible) { day in
                        VStack(alignment: .leading, spacing: 8) {
                            Text(Dates.label(day.date).uppercased()).font(.system(size: 10, weight: .medium)).tracking(1).foregroundStyle(Palette.muted)
                            ForEach(day.payments) { payment in
                                if let sub = store.subscriptions.first(where: { $0.id == payment.subscriptionId }) { NavigationLink { SubscriptionDetailView(subscription: sub) } label: { PaymentRow(payment: payment, subscription: sub) }.buttonStyle(.plain) }
                            }
                        }
                    }
                }
                Button { exporting = true; Task { do { exportURL = try await exportFile(api: store.api, path: "/api/calendar.ics", name: "subscription-renewals.ics") } catch { self.error = error.localizedDescription }; exporting = false } } label: { Label(exporting ? "Preparing…" : "Export .ics file", systemImage: "square.and.arrow.up") }.buttonStyle(.bordered).disabled(exporting).padding(.bottom, 20)
            }.padding(24)
        }.task(id: refreshKey) { await load() }.refreshable { await store.refresh(); await load() }
            .sheet(isPresented: $syncSettings) { CalendarSyncSettingsView(sync: store.calendarSync) }
            .sheet(item: Binding(get: { exportURL.map(SharedFile.init) }, set: { exportURL = $0?.url })) { ShareSheet(items: [$0.url]) }
    }
    func move(_ amount: Int) { month = Dates.calendar.date(byAdding: .month, value: amount, to: month)!; selected = nil; calendar = nil }
    func load() async {
        loading = true; error = nil; let key = Dates.month(month)
        do { let result: RenewalCalendar = try await store.api.request("/api/calendar?month=\(key)"); guard !Task.isCancelled, key == Dates.month(month) else { return }; calendar = result }
        catch { if !Task.isCancelled { self.error = error.localizedDescription; if (error as? APIError)?.status == 401 { store.handle(error) } } }
        if !Task.isCancelled { loading = false }
    }
}
