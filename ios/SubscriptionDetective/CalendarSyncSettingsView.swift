import SwiftUI
import UIKit

struct CalendarSyncCard: View {
    @ObservedObject var sync: AppleCalendarSync
    let open: () -> Void
    var body: some View {
        Button(action: open) {
            HStack(spacing: 14) {
                Image(systemName: "calendar.badge.clock").font(.system(size: 24, weight: .light))
                VStack(alignment: .leading, spacing: 5) {
                    Text("Apple Calendar").font(.subheadline.weight(.semibold))
                    Text(sync.error != nil ? "Sync needs attention" : (sync.configuration.enabled ? "Automatic updates are on" : "Keep your renewals in your calendar"))
                        .font(.caption).foregroundStyle(Palette.muted)
                }
                Spacer(); Image(systemName: "arrow.up.right")
            }.card(Palette.sage)
        }.buttonStyle(.plain).accessibilityIdentifier("appleCalendarSync")
    }
}
struct CalendarSyncSettingsView: View {
    @EnvironmentObject var store: AppStore
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openURL) private var openURL
    @ObservedObject var sync: AppleCalendarSync
    @State private var reminderDays = 3
    @State private var busy = false
    @State private var confirmRemoval = false
    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 24) {
                    Image(systemName: "calendar.badge.checkmark").font(.system(size: 36, weight: .light)).padding(20).background(Palette.lime, in: RoundedRectangle(cornerRadius: 24))
                    VStack(alignment: .leading, spacing: 10) {
                        Text("Right in your calendar.").font(.system(size: 30, weight: .semibold, design: .rounded)).tracking(-1)
                        Text("Keep the next year of renewals in a dedicated Subscription Detective calendar.").font(.subheadline).foregroundStyle(Palette.muted)
                    }
                    VStack(alignment: .leading, spacing: 15) {
                        Label("Updates when you save a plan or open Detective.", systemImage: "arrow.trianglehead.2.clockwise.rotate.90")
                        Label("Repeat syncs update events without adding duplicates.", systemImage: "checkmark.circle")
                        Label("Past events and entries you create yourself are kept.", systemImage: "lock.shield")
                    }.font(.subheadline).card()
                    VStack(alignment: .leading, spacing: 12) {
                        Text("Renewal reminder").font(.headline)
                        Picker("Renewal reminder", selection: $reminderDays) {
                            Text("None").tag(0); Text("1 day").tag(1); Text("3 days").tag(3); Text("7 days").tag(7)
                        }.pickerStyle(.segmented)
                        Text("Remind me at 9:00 AM before the renewal date.").font(.caption).foregroundStyle(Palette.muted)
                    }.card(Palette.sage.opacity(0.5))
                    if let last = sync.configuration.lastSynced {
                        VStack(alignment: .leading, spacing: 6) {
                            Text(sync.configuration.enabled ? "Automatic updates are on" : "Sync is paused").font(.subheadline.weight(.semibold))
                            Text("Last synced \(last.formatted(date: .abbreviated, time: .shortened))").font(.caption).foregroundStyle(Palette.muted)
                            if let source = sync.configuration.sourceName { Text("Calendar account: \(source)").font(.caption).foregroundStyle(Palette.muted) }
                        }
                    }
                    if let error = sync.error {
                        ErrorMessage(text: error)
                        if !sync.permissionGranted { Button("Open iPhone Settings") { if let url = URL(string: UIApplication.openSettingsURLString) { openURL(url) } } }
                    }
                    if let message = sync.message { Text(message).font(.subheadline).foregroundStyle(Palette.muted).accessibilityIdentifier("calendarSyncMessage") }
                    Button {
                        busy = true
                        Task { await store.connectCalendar(reminderDays: reminderDays); busy = false }
                    } label: { HStack { if busy { ProgressView() }; Text(busy ? "Syncing…" : (sync.configuration.enabled ? "Sync now" : "Enable Apple Calendar sync")) } }
                        .buttonStyle(PrimaryButton()).disabled(busy).accessibilityIdentifier("enableCalendarSync")
                    Text("Apple will ask for full Calendar access so Detective can update existing events. Only the dedicated renewal calendar is read or changed; calendar data is never sent to the server. It uses your default Calendar account, with a local calendar as a fallback.")
                        .font(.caption).foregroundStyle(Palette.muted)
                    Text("Sync runs while Detective is open. Changes made elsewhere appear the next time you open or refresh the app. Edits to managed events in Apple Calendar may be replaced by Detective.")
                        .font(.caption).foregroundStyle(Palette.muted)
                    if sync.configuration.enabled { Button("Pause automatic updates") { sync.pause() }.disabled(busy).frame(maxWidth: .infinity) }
                    if sync.connected { Button("Remove synced future events", role: .destructive) { confirmRemoval = true }.disabled(busy).frame(maxWidth: .infinity) }
                }.padding(24)
            }.screenBackground().foregroundStyle(Palette.ink).navigationTitle("Apple Calendar").navigationBarTitleDisplayMode(.inline)
                .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() }.disabled(busy) } }
                .interactiveDismissDisabled(busy)
                .onAppear { reminderDays = sync.configuration.reminderDays }
                .confirmationDialog("Remove future renewal events from Apple Calendar?", isPresented: $confirmRemoval, titleVisibility: .visible) {
                    Button("Remove future events", role: .destructive) {
                        do { try sync.removeFutureEvents() } catch { sync.recordError(error) }
                    }
                } message: { Text("Only Detective's future renewal events for this account are removed. Your past events and other entries remain. Automatic updates will be paused.") }
        }
    }
}
