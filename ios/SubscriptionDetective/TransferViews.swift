import AuthenticationServices
import SwiftUI
import UniformTypeIdentifiers

/// Inbox detective: Sign in with Google (read-only Gmail), then the server reads the last year of
/// email in the background (a large scan can take 13 minutes or longer) while this screen shows how far it is.
/// The scan keeps going on the server if this screen is closed; opening it again picks it up.
struct ScanView: View {
    @EnvironmentObject var store: AppStore
    @Environment(\.dismiss) private var dismiss
    @Environment(\.webAuthenticationSession) private var webAuthenticationSession
    @State private var google: GoogleStatus?
    @State private var status: ScanStatus?
    @State private var signingIn = false
    @State private var error: String?
    @State private var editing: ScanSuggestion?
    @State private var added = Set<String>()
    private var running: Bool { status?.state == "running" }
    private var result: ScanResult? { status?.result }
    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 22) {
                    VStack(alignment: .leading, spacing: 12) {
                        Image(systemName: "viewfinder").font(.system(size: 38, weight: .light)).padding(20).background(Palette.lime, in: RoundedRectangle(cornerRadius: 24))
                        Text("Find the forgotten ones.").font(.system(size: 30, weight: .semibold, design: .rounded)).tracking(-1)
                        Text("Turn receipts and renewal emails into a clearer picture of your subscriptions.").font(.subheadline).foregroundStyle(Palette.muted)
                    }
                    if running, let status { progressCard(status) } else { connectCard }
                    if let error { ErrorMessage(text: error) }
                    if let result { resultsSection(result) }
                }.padding(24)
            }.screenBackground().navigationTitle("Inbox detective").navigationBarTitleDisplayMode(.inline)
                .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Done") { dismiss() }.disabled(signingIn) } }
                .interactiveDismissDisabled(signingIn)
                .sheet(item: $editing) { suggestion in SubscriptionEditor(suggestion: suggestion, onSaved: { added.insert(suggestion.id) }) }
                .task {
                    google = try? await store.api.request("/api/scan/google")
                    await refreshStatus()
                }
                .task(id: running) {
                    // Follow a running scan; the server keeps it going even if this screen closes
                    while running && !Task.isCancelled {
                        try? await Task.sleep(for: .seconds(2))
                        if !Task.isCancelled { await refreshStatus() }
                    }
                }
        }
    }
    private var connectCard: some View {
        VStack(alignment: .leading, spacing: 14) {
            Label("Gmail", systemImage: "envelope.badge.shield.half.filled").font(.headline)
            if google?.ready == false {
                Text("Connect Gmail (Sign in with Google) isn't set up on your server yet: it needs instance/google_client.json. See the README.").font(.caption).foregroundStyle(Palette.muted)
            } else {
                Text("Sign in with Google and allow read-only access. The server reads the last year of your email (a large scan can take 13 minutes or longer), then withdraws the access. Only plans you review and save are added.").font(.caption).foregroundStyle(Palette.muted)
                Button { connectGmail() } label: {
                    HStack { if signingIn { ProgressView() }; Text(signingIn ? "Waiting for Google…" : (result == nil ? "Connect Gmail" : "Scan again")) }
                }.buttonStyle(PrimaryButton()).disabled(signingIn).accessibilityIdentifier("connectGmail")
            }
        }.card()
    }
    private func progressCard(_ status: ScanStatus) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack { Text(status.stage.isEmpty ? "Starting" : status.stage).font(.headline); Spacer()
                if status.total > 0 { Text("\(status.done) of \(status.total)").font(.caption.monospacedDigit()).foregroundStyle(Palette.muted) } }
            if status.total > 0 { ProgressView(value: Double(min(status.done, status.total)), total: Double(status.total)) } else { ProgressView().frame(maxWidth: .infinity) }
            Text("Reading the last year of your email. Large scans can take 13 minutes or longer. Running for \(status.seconds / 60) min \(status.seconds % 60) s. Gmail limits how fast an app may read email, so most of the time is spent waiting. You can close this screen: the scan keeps going.").font(.caption).foregroundStyle(Palette.muted)
        }.card().accessibilityElement(children: .combine).accessibilityIdentifier("scanProgress")
    }
    @ViewBuilder private func resultsSection(_ result: ScanResult) -> some View {
        SectionTitle(title: "What we found", caption: "\(result.emailsChecked) EMAILS CHECKED")
        if let ai = result.aiCheck {
            Text(ai.skipped.isEmpty ? "AI check (\(ai.model)) looked at \(ai.checked) emails and removed \(ai.rejected.count) that were not about a subscription." : ai.skipped)
                .font(.caption).foregroundStyle(Palette.muted)
        }
        if result.suggestions.isEmpty { EmptyCard(icon: "envelope.open", title: "No subscriptions found", message: "Nothing in the last year looked like a subscription email.") }
        ForEach(result.suggestions) { suggestion in
            VStack(alignment: .leading, spacing: 14) {
                HStack { BrandIcon(name: suggestion.name); VStack(alignment: .leading, spacing: 5) { Text(suggestion.name).font(.headline); Text("\(suggestion.currency) \(suggestion.cost?.raw ?? "Unknown amount") · \(suggestion.billingCycle)").font(.caption).foregroundStyle(Palette.muted) }; Spacer() }
                Text("\(suggestion.status.uppercased()) · \(suggestion.confidence.uppercased()) CONFIDENCE").font(.system(size: 9, weight: .semibold)).tracking(0.8)
                if !suggestion.note.isEmpty { Text(suggestion.note).font(.caption).foregroundStyle(Palette.muted) }
                DisclosureGroup("Email evidence") { ForEach(Array(suggestion.emails.enumerated()), id: \.offset) { _, mail in EmailEvidenceRow(mail: mail) { error = $0 } } }.font(.caption)
                if suggestion.status == "new" {
                    Button(added.contains(suggestion.id) ? "Added to your plans" : "Review & add") { editing = suggestion }.buttonStyle(PrimaryButton()).disabled(added.contains(suggestion.id))
                } else if suggestion.status == "tracked" { Text("Already tracked — review changes in your Plans tab.").font(.caption).foregroundStyle(Palette.muted) }
            }.card()
        }
    }
    func refreshStatus() async {
        do {
            let latest: ScanStatus = try await store.api.request("/api/scan/status")
            status = latest
            if latest.state == "failed" { error = latest.error } else if latest.state != "none" { error = nil }
        } catch {
            if (error as? APIError)?.status == 401 { store.handle(error) }
        }
    }
    /// Google's page opens in a sign-in sheet; Google sends it to the server, which starts the scan
    /// and hands back to the app (subscriptiondetective://gmail). Then this screen follows the scan.
    func connectGmail() {
        signingIn = true; error = nil
        Task {
            defer { signingIn = false }
            do {
                if google == nil { google = try? await store.api.request("/api/scan/google") }   // the first check may have failed
                let start: GoogleStart = try await store.api.request("/api/scan/google/start", method: "POST")
                _ = try await webAuthenticationSession.authenticate(using: start.authUrl, callbackURLScheme: start.callbackScheme, preferredBrowserSession: .shared)
                added = []
                await refreshStatus()
            } catch let failure as ASWebAuthenticationSessionError where failure.code == .canceledLogin {
                // closed the Google page: nothing was started
            } catch {
                if (error as? APIError)?.status == 409 { await refreshStatus(); return }   // a scan is already running
                self.error = error.localizedDescription
                if (error as? APIError)?.status == 401 { store.handle(error) }
            }
        }
    }
}
/// One email a suggestion came from. Tap it to open the email itself: in Gmail on the web
/// (Gmail scans) or in the Mail app (any account that is also set up in Mail).
struct EmailEvidenceRow: View {
    let mail: EmailEvidence
    var onFail: (String) -> Void = { _ in }
    @Environment(\.openURL) private var openURL
    private var details: some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(mail.subject).font(.caption.weight(.medium)).multilineTextAlignment(.leading)
            Text("\(mail.sender) · \(Dates.short(mail.date))").font(.caption2).foregroundStyle(Palette.muted)
        }
    }
    var body: some View {
        Group {
            if mail.link == nil && mail.mailAppLink == nil {
                details
            } else {
                Menu {
                    if let link = mail.link { Button { open(link, app: "Gmail") } label: { Label("Open in Gmail", systemImage: "safari") } }
                    if let link = mail.mailAppLink { Button { open(link, app: "Mail") } label: { Label("Open in Mail", systemImage: "envelope") } }
                } label: {
                    HStack(alignment: .top) {
                        details
                        Spacer(minLength: 8)
                        Image(systemName: "arrow.up.forward.square").font(.caption).foregroundStyle(Palette.muted)
                    }.contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Open email: \(mail.subject)")
                .accessibilityIdentifier("email-evidence-link")
            }
        }.frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 5)
    }
    private func open(_ url: URL, app: String) {
        openURL(url) { accepted in
            if !accepted { onFail(app == "Mail" ? "The Mail app could not open this email. Add this email account to Mail, or open it in Gmail." : "Could not open \(app).") }
        }
    }
}
struct ImportView: View {
    @EnvironmentObject var store: AppStore
    @Environment(\.dismiss) private var dismiss
    @State private var importing = false
    @State private var file: Upload?
    @State private var mode = "skip"
    @State private var report: ImportReport?
    @State private var busy = false
    @State private var error: String?
    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 22) {
                    Text("Bring your plans along.").font(.system(size: 29, weight: .semibold, design: .rounded)).tracking(-1)
                    Text("Choose a CSV, review the preview, then confirm. Nothing changes until you import.").font(.subheadline).foregroundStyle(Palette.muted)
                    Text("Required columns: name, cost, billing_cycle, next_payment. Optional: category, notes. Dates use YYYY-MM-DD; amounts use USD.").font(.caption).foregroundStyle(Palette.muted).card(Palette.sage)
                    Picker("Existing names", selection: $mode) { Text("Skip duplicates").tag("skip"); Text("Update existing").tag("update") }.pickerStyle(.segmented).disabled(busy).onChange(of: mode) { _, _ in report = nil }
                    Button { importing = true } label: { Label(file?.name ?? "Choose CSV file", systemImage: "doc.badge.plus") }.buttonStyle(PrimaryButton()).disabled(busy)
                    if file != nil { Button(busy ? "Working…" : "Preview import") { run(dry: true) }.disabled(busy).frame(maxWidth: .infinity) }
                    if let error { ErrorMessage(text: error) }
                    if let report {
                        SectionTitle(title: report.applied ? "Import complete" : "Review your import")
                        Text(report.counts.sorted { $0.key < $1.key }.map { "\($0.value) \($0.key)" }.joined(separator: " · ")).font(.subheadline).foregroundStyle(Palette.muted)
                        if !report.ignoredColumns.isEmpty { Text("Ignored columns: " + report.ignoredColumns.joined(separator: ", ")).font(.caption) }
                        ForEach(report.rows) { row in VStack(alignment: .leading, spacing: 6) { HStack { Text(row.name.isEmpty ? "Row \(row.line)" : row.name).font(.subheadline.weight(.medium)); Spacer(); Text(row.status.uppercased()).font(.caption2).foregroundStyle(row.status == "error" ? .red : Palette.muted) }; ForEach(row.errors.sorted { $0.key < $1.key }, id: \.key) { key, value in Text("\(key): \(value)").font(.caption).foregroundStyle(.red) } }.card() }
                        if !report.applied {
                            Text("Valid rows will be imported. Rows marked error or skip will not be changed.").font(.caption).foregroundStyle(Palette.muted)
                            Button("Confirm import") { run(dry: false) }.buttonStyle(PrimaryButton()).disabled(busy || (report.counts["new", default: 0] + report.counts["update", default: 0] == 0))
                        }
                    }
                }.padding(24)
            }.screenBackground().navigationTitle("Import CSV").navigationBarTitleDisplayMode(.inline)
                .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Done") { dismiss() }.disabled(busy) } }.interactiveDismissDisabled(busy)
                .fileImporter(isPresented: $importing, allowedContentTypes: [.commaSeparatedText, .plainText], allowsMultipleSelection: false) { result in
                    do { file = try loadUploads(result.get(), extensions: ["csv"], maxBytes: 1_000_000).first; report = nil; error = nil; run(dry: true) } catch { self.error = error.localizedDescription }
                }
        }
    }
    func run(dry: Bool) {
        guard let file else { return }; busy = true; error = nil
        Task { do { report = try await store.api.request("/api/import?mode=\(mode)&dry_run=\(dry)", method: "POST", upload: [file]); if !dry { await store.refresh() } } catch { self.error = error.localizedDescription }; busy = false }
    }
}
func loadUploads(_ urls: [URL], extensions: Set<String>, maxBytes: Int) throws -> [Upload] {
    var total = 0
    return try urls.map { url in
        guard extensions.contains(url.pathExtension.lowercased()) else { throw APIError(status: 0, message: "Choose a \(extensions.sorted().joined(separator: " or ")) file.") }
        let access = url.startAccessingSecurityScopedResource()
        defer { if access { url.stopAccessingSecurityScopedResource() } }
        let size = try url.resourceValues(forKeys: [.fileSizeKey]).fileSize ?? 0
        guard size <= maxBytes - total else { throw APIError(status: 0, message: "Files exceed the \(maxBytes / 1_000_000) MB limit.") }
        let data = try Data(contentsOf: url, options: .mappedIfSafe)
        total += data.count
        guard total <= maxBytes else { throw APIError(status: 0, message: "Files exceed the upload limit.") }
        return Upload(name: url.lastPathComponent, data: data)
    }
}
