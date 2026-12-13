import SwiftUI
import UIKit

struct SettingsView: View {
    @EnvironmentObject var store: AppStore
    @Environment(\.dismiss) private var dismiss
    @State private var budget = false
    @State private var server = false
    @State private var importing = false
    @State private var settings: ReminderSettings?
    @State private var email = ""
    @State private var enabled = false
    @State private var days = 3
    @State private var big = true
    @State private var busy = false
    @State private var error: String?
    @State private var message: String?
    @State private var file: SharedFile?
    var body: some View {
        NavigationStack {
            Form {
                Section {
                    HStack(spacing: 14) { Image(systemName: "person.crop.circle").font(.largeTitle); VStack(alignment: .leading, spacing: 5) { Text(store.user?.username ?? "").font(.headline); Text("A clearer picture starts with you.").font(.caption).foregroundStyle(Palette.muted) } }.padding(.vertical, 8)
                }
                Section("Spending") { Button("Monthly budget") { budget = true }; LabeledContent("Currency", value: "USD") }
                Section("Renewal reminders") {
                    if settings == nil { ProgressView("Loading preferences…") }
                    TextField("Email address", text: $email).textContentType(.emailAddress).keyboardType(.emailAddress).textInputAutocapitalization(.never).autocorrectionDisabled()
                    Toggle("Email reminders", isOn: $enabled)
                    Picker("Remind me before", selection: $days) { ForEach([1, 3, 7], id: \.self) { Text("\($0) \($0 == 1 ? "day" : "days")").tag($0) } }
                    Toggle("30-day heads-up for big renewals", isOn: $big)
                    Button("Save reminder preferences") { saveSettings() }.disabled(settings == nil || busy)
                    Button("Send test email") { sendTest() }.disabled(settings == nil || busy)
                }.disabled(busy)
                Section("Your data") {
                    Button("Import subscriptions from CSV") { importing = true }
                    Button("Export subscriptions to CSV") { busy = true; Task { do { file = SharedFile(url: try await exportFile(api: store.api, path: "/api/export.csv", name: "subscriptions.csv")) } catch { self.error = error.localizedDescription }; busy = false } }.disabled(busy)
                }
                Section("Connection") { Button("Server settings") { server = true }; Text(store.api.baseURL.absoluteString).font(.caption).foregroundStyle(Palette.muted) }
                if let error { Section { ErrorMessage(text: error); if settings == nil { Button("Retry") { Task { await load() } } } } }
                if let message { Section { Text(message).font(.subheadline).foregroundStyle(Palette.muted) } }
                Section { Button("Sign out", role: .destructive) { busy = true; Task { await store.logout(); dismiss() } }.disabled(busy).accessibilityIdentifier("signOut") }
                Section { Text("Subscription Detective · 1.0\nMade for a little more peace of mind.").font(.caption).foregroundStyle(Palette.muted) }
            }.scrollContentBackground(.hidden).screenBackground().navigationTitle("Your space").navigationBarTitleDisplayMode(.inline)
                .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
                .task { await load() }
                .sheet(isPresented: $budget) { BudgetEditor() }
                .sheet(isPresented: $server) { ServerSettingsView() }
                .sheet(isPresented: $importing) { ImportView() }
                .sheet(item: $file) { ShareSheet(items: [$0.url]) }
        }
    }
    func load() async { do { let value: ReminderSettings = try await store.api.request("/api/notifications/settings"); settings = value; email = value.email ?? ""; enabled = value.remindEmail; days = value.remindDays; big = value.remindBig; error = nil } catch { self.error = error.localizedDescription } }
    func saveSettings() {
        busy = true; error = nil; message = nil
        Task { do { let value: ReminderSettings = try await store.api.request("/api/notifications/settings", method: "PUT", body: ["email": email, "remind_email": enabled, "remind_days": days, "remind_big": big]); settings = value; message = "Your reminder preferences are saved."; await store.refresh() } catch { self.error = error.localizedDescription }; busy = false }
    }
    func sendTest() {
        busy = true; error = nil; message = nil
        Task { do { let bytes = try await store.api.data("/api/notifications/test-email", method: "POST"); let result = (try? JSONSerialization.jsonObject(with: bytes)) as? [String: Any]; message = "Test email prepared for \(result?["sent_to"] as? String ?? "your saved address"). Delivery: \(result?["how"] as? String ?? "server mail configuration")." } catch { self.error = error.localizedDescription }; busy = false }
    }
}
struct ServerSettingsView: View {
    @EnvironmentObject var store: AppStore
    @Environment(\.dismiss) private var dismiss
    @State private var address = ""
    @State private var error: String?
    var body: some View {
        NavigationStack {
            Form {
                Section("API server") { TextField("https://api.example.com", text: $address).keyboardType(.URL).textInputAutocapitalization(.never).autocorrectionDisabled().accessibilityIdentifier("serverAddress") }
                Section { Text("For the iPhone simulator on this Mac, use http://127.0.0.1:8000. A physical iPhone needs a reachable HTTPS server. Changing the server signs you out.").font(.subheadline).foregroundStyle(Palette.muted) }
                if let error { ErrorMessage(text: error) }
                Button("Save connection") { do { try store.configure(address); dismiss() } catch { self.error = error.localizedDescription } }.accessibilityIdentifier("saveConnection")
            }.scrollContentBackground(.hidden).screenBackground().navigationTitle("Connection").navigationBarTitleDisplayMode(.inline).onAppear { address = store.api.baseURL.absoluteString }
                .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } } }
        }
    }
}
struct NotificationsView: View {
    @EnvironmentObject var store: AppStore
    @Environment(\.dismiss) private var dismiss
    @State private var error: String?
    @State private var busy = false
    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    Text("A heads-up, just for you.").font(.system(size: 29, weight: .semibold, design: .rounded)).tracking(-1)
                    if let error { ErrorMessage(text: error) }
                    if store.notices.notifications.isEmpty { EmptyCard(icon: "bell.badge", title: "You're all caught up", message: "Renewal reminders will appear here when a payment is coming up.") }
                    ForEach(store.notices.notifications) { item in
                        VStack(alignment: .leading, spacing: 12) {
                            HStack { BrandIcon(name: item.name); VStack(alignment: .leading, spacing: 5) { Text(item.name).font(.headline); Text("\(item.amount.formatted) · \(Dates.short(item.dueDate))").font(.caption).foregroundStyle(Palette.muted) }; Spacer(); if item.unread { Circle().fill(Palette.ink).frame(width: 7, height: 7) } }
                            Text(item.kind == "trial" ? (item.daysLeft == 0 ? "Free trial ends today: the first charge is due." : "Free trial ends in \(item.daysLeft) days.") : item.kind == "big" ? "A bigger renewal is on the horizon." : (item.daysLeft == 0 ? "Renews today." : "Renews in \(item.daysLeft) days.")).font(.subheadline)
                            if let sub = store.subscriptions.first(where: { $0.id == item.subscriptionId }) { NavigationLink("Review subscription") { SubscriptionDetailView(subscription: sub) }.font(.caption.weight(.medium)) }
                        }.card(item.unread ? Palette.sage : .white)
                    }
                }.padding(24)
            }.screenBackground().navigationTitle("Notifications").navigationBarTitleDisplayMode(.inline)
                .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Done") { dismiss() } }; ToolbarItem(placement: .confirmationAction) { Button("Read all") { busy = true; Task { do { _ = try await store.api.data("/api/notifications/read", method: "POST", body: [:]); await store.refresh() } catch { self.error = error.localizedDescription }; busy = false } }.disabled(busy || store.notices.unread == 0) } }
                .refreshable { await store.refresh() }
        }
    }
}
struct SharedFile: Identifiable { let url: URL; var id: String { url.absoluteString } }
struct ShareSheet: UIViewControllerRepresentable {
    let items: [Any]
    func makeUIViewController(context: Context) -> UIActivityViewController { UIActivityViewController(activityItems: items, applicationActivities: nil) }
    func updateUIViewController(_ uiViewController: UIActivityViewController, context: Context) {}
}
@MainActor
func exportFile(api: APIClient, path: String, name: String) async throws -> URL {
    let data = try await api.data(path)
    let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    let url = directory.appendingPathComponent(name)
    try data.write(to: url, options: .atomic)
    return url
}
