import AuthenticationServices
import SwiftUI
import UniformTypeIdentifiers

struct ScanView: View {
    @EnvironmentObject var store: AppStore
    @Environment(\.dismiss) private var dismiss
    @State private var provider = "gmail"
    @State private var email = ""
    @State private var password = ""
    @State private var days = 30
    @State private var busy = false
    @State private var importing = false
    @State private var result: ScanResult?
    @State private var error: String?
    @State private var editing: ScanSuggestion?
    @State private var added = Set<String>()
    @State private var google: GoogleStatus?
    @State private var useAppPassword = false
    @State private var waitingForGoogle = false
    @Environment(\.webAuthenticationSession) private var webAuthenticationSession
    /// Gmail with Sign in with Google (read-only Gmail API) instead of an app password
    private var gmailSignIn: Bool { provider == "gmail" && google?.ready == true && !useAppPassword }
    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 22) {
                    VStack(alignment: .leading, spacing: 12) {
                        Image(systemName: "viewfinder").font(.system(size: 38, weight: .light)).padding(20).background(Palette.lime, in: RoundedRectangle(cornerRadius: 24))
                        Text("Find the forgotten ones.").font(.system(size: 30, weight: .semibold, design: .rounded)).tracking(-1)
                        Text("Turn receipts and renewal emails into a clearer picture of your subscriptions.").font(.subheadline).foregroundStyle(Palette.muted)
                    }
                    VStack(spacing: 16) {
                        Picker("Email provider", selection: $provider) { Text("Gmail").tag("gmail"); Text("Yahoo").tag("yahoo"); Text("iCloud").tag("icloud"); Text("AOL").tag("aol") }.pickerStyle(.segmented)
                        if gmailSignIn {
                            Picker("Look back", selection: $days) { ForEach([7, 30, 60, 90], id: \.self) { Text("Last \($0) days").tag($0) } }
                            Text("Sign in with Google and allow read-only access. No password needed: access is withdrawn right after the scan, and only plans you review and save are added.").font(.caption).foregroundStyle(Palette.muted)
                            Button { connectGmail() } label: { HStack { if busy { ProgressView() } else { Image(systemName: "envelope.badge.shield.half.filled") }; Text(waitingForGoogle ? "Waiting for Google…" : busy ? "Scanning your Gmail…" : "Connect Gmail") } }
                                .buttonStyle(PrimaryButton()).disabled(busy).accessibilityIdentifier("connectGmail")
                            Button("Use an app password instead") { useAppPassword = true }.font(.caption).foregroundStyle(Palette.muted)
                        } else {
                            TextField("Email address", text: $email).keyboardType(.emailAddress).textInputAutocapitalization(.never).autocorrectionDisabled()
                            Divider()
                            SecureField("App password", text: $password).textContentType(.password)
                            Picker("Look back", selection: $days) { ForEach([7, 30, 60, 90], id: \.self) { Text("Last \($0) days").tag($0) } }
                            Text("Use a provider-generated app password. Your inbox is read-only; the password is used once and is not saved. Only plans you review and save are added.").font(.caption).foregroundStyle(Palette.muted)
                            Button { scanMailbox() } label: { HStack { if busy { ProgressView() }; Text(busy ? "Scanning your emails…" : "Scan inbox") } }.buttonStyle(PrimaryButton()).disabled(busy || email.isEmpty || password.isEmpty)
                            if provider == "gmail" && google?.ready == true { Button("Connect Gmail with Google instead") { useAppPassword = false }.font(.caption).foregroundStyle(Palette.muted) }
                            if provider == "gmail" && google?.ready == false { Text("Connect Gmail (Sign in with Google) isn't set up on your server yet: it needs instance/google_client.json. See the README.").font(.caption).foregroundStyle(Palette.muted) }
                        }
                    }.card().disabled(busy)
                    Button { importing = true } label: { Label("Scan .eml or .mbox files", systemImage: "doc.badge.magnifyingglass") }.frame(maxWidth: .infinity).padding(16).background(Palette.sage, in: RoundedRectangle(cornerRadius: 18)).disabled(busy)
                    if busy { Text("Large inbox scans can take a minute or two.").font(.caption).foregroundStyle(Palette.muted) }
                    if let error { ErrorMessage(text: error) }
                    if let result {
                        SectionTitle(title: "What we found", caption: "\(result.emailsChecked) EMAILS CHECKED")
                        if result.suggestions.isEmpty { EmptyCard(icon: "envelope.open", title: "No subscriptions found", message: "Try a longer date range or another mailbox export.") }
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
                }.padding(24)
            }.screenBackground().navigationTitle("Inbox detective").navigationBarTitleDisplayMode(.inline)
                .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Done") { password = ""; dismiss() }.disabled(busy) } }.interactiveDismissDisabled(busy)
                .fileImporter(isPresented: $importing, allowedContentTypes: [.data], allowsMultipleSelection: true) { selection in
                    do {
                        let urls = try selection.get()
                        let files = try loadUploads(urls, extensions: ["eml", "mbox"], maxBytes: 25_000_000)
                        busy = true; error = nil
                        Task { do { result = try await store.api.request("/api/scan/upload?days=\(days)", method: "POST", upload: files, field: "files"); added = [] } catch { self.error = error.localizedDescription }; busy = false }
                    } catch { self.error = error.localizedDescription }
                }
                .sheet(item: $editing) { suggestion in SubscriptionEditor(suggestion: suggestion, onSaved: { added.insert(suggestion.id) }) }
                .task { google = try? await store.api.request("/api/scan/google") }
        }
    }
    /// Google's page opens in a sign-in browser; Google sends it back to the server, which hands
    /// back to the app (subscriptiondetective://gmail?state=…). The server then reads Gmail.
    func connectGmail() {
        busy = true; error = nil
        Task {
            defer { busy = false; waitingForGoogle = false }
            do {
                let start: GoogleStart = try await store.api.request("/api/scan/google/start", method: "POST", body: ["days": days])
                waitingForGoogle = true
                let callback = try await webAuthenticationSession.authenticate(using: start.authUrl, callbackURLScheme: start.callbackScheme, preferredBrowserSession: .shared)
                waitingForGoogle = false
                guard let state = URLComponents(url: callback, resolvingAgainstBaseURL: false)?.queryItems?.first(where: { $0.name == "state" })?.value else {
                    throw APIError(status: 0, message: "Google sign-in did not finish. Please try again.")
                }
                result = try await store.api.request("/api/scan/google/finish", method: "POST", body: ["state": state], timeout: 150); added = []
            } catch let failure as ASWebAuthenticationSessionError where failure.code == .canceledLogin {
                // closed the Google page: nothing to report
            } catch {
                self.error = error.localizedDescription
                if (error as? APIError)?.status == 401 { store.handle(error) }
            }
        }
    }
    func scanMailbox() {
        busy = true; error = nil; let oneUsePassword = password; password = ""
        Task {
            do { result = try await store.api.request("/api/scan/mailbox", method: "POST", body: ["provider": provider, "email": email, "app_password": oneUsePassword, "days": days], timeout: 150); added = [] }
            catch { self.error = error.localizedDescription; if (error as? APIError)?.status == 401 { store.handle(error) } }
            busy = false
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
