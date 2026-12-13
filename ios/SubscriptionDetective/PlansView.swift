import SwiftUI

struct PlansView: View {
    @EnvironmentObject var store: AppStore
    @State private var query = ""
    @State private var category = "All"
    @State private var sort = "Name"
    @State private var add = false
    @State private var scan = false
    var categories: [String] { ["All"] + Set(store.subscriptions.map(\.category)).sorted() }
    var filtered: [Subscription] {
        store.subscriptions.filter { (category == "All" || $0.category == category) && (query.isEmpty || $0.name.localizedCaseInsensitiveContains(query)) }.sorted {
            if sort == "Cost" { return $0.monthlyCost.value > $1.monthlyCost.value }
            if sort == "Renewal" { return store.renewal(for: $0) < store.renewal(for: $1) }
            return $0.name.localizedCaseInsensitiveCompare($1.name) == .orderedAscending
        }
    }
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                HStack {
                    VStack(alignment: .leading, spacing: 6) { Text("Your subscriptions").font(.system(size: 30, weight: .semibold, design: .rounded)).tracking(-1); Text("Keep the good. Rethink the rest.").font(.subheadline).foregroundStyle(Palette.muted) }
                    Spacer()
                    Button { add = true } label: { Image(systemName: "plus").font(.title3).frame(width: 44, height: 44).background(Palette.lime, in: Circle()) }.accessibilityLabel("Add subscription")
                }
                HStack { Image(systemName: "magnifyingglass"); TextField("Find a subscription", text: $query).accessibilityIdentifier("searchPlans") }.padding(15).background(.white, in: RoundedRectangle(cornerRadius: 16))
                ScrollView(.horizontal, showsIndicators: false) { HStack(spacing: 8) { ForEach(categories, id: \.self) { item in Button(item) { category = item }.font(.system(size: 12, weight: .medium)).padding(.horizontal, 16).padding(.vertical, 10).background(category == item ? Palette.ink : Palette.sage.opacity(0.5), in: Capsule()).foregroundStyle(category == item ? .white : Palette.ink) } } }
                HStack { Text("\(filtered.count) PLANS").font(.system(size: 10, weight: .semibold)).tracking(1.5).foregroundStyle(Palette.muted); Spacer(); Menu { Picker("Sort", selection: $sort) { Text("Name").tag("Name"); Text("Monthly cost").tag("Cost"); Text("Next renewal").tag("Renewal") } } label: { Label(sort, systemImage: "arrow.up.arrow.down").font(.caption) } }
                if filtered.isEmpty { EmptyCard(icon: "square.stack", title: query.isEmpty ? "Make your first connection" : "No matching plans", message: query.isEmpty ? "Add a subscription to start seeing where your money goes." : "Try another name or category.") }
                LazyVStack(spacing: 12) {
                    ForEach(filtered) { sub in
                        NavigationLink { SubscriptionDetailView(subscription: sub) } label: {
                            VStack(alignment: .leading, spacing: 15) {
                                HStack(spacing: 12) { BrandIcon(name: sub.name); VStack(alignment: .leading, spacing: 5) { Text(sub.name).font(.system(size: 17, weight: .semibold)); Text(sub.category).font(.caption).foregroundStyle(Palette.muted) }; Spacer(); VStack(alignment: .trailing, spacing: 5) { Text(sub.cost.formatted).font(.system(size: 18, weight: .semibold)); Text(sub.billingCycle).font(.caption).foregroundStyle(Palette.muted) } }
                                Divider().overlay(Palette.line)
                                HStack { Label("Renews \(Dates.short(store.renewal(for: sub)))", systemImage: "arrow.trianglehead.2.clockwise.rotate.90").font(.caption); Spacer(); Image(systemName: "arrow.up.right").font(.caption) }.foregroundStyle(Palette.muted)
                            }.card()
                        }.buttonStyle(.plain).accessibilityIdentifier("plan-\(sub.name)")
                    }
                }
                Button { scan = true } label: { Label("Find subscriptions in your inbox", systemImage: "viewfinder") }.buttonStyle(PrimaryButton()).padding(.bottom, 20)
            }.padding(24)
        }.refreshable { await store.refresh() }.sheet(isPresented: $add) { SubscriptionEditor() }.sheet(isPresented: $scan) { ScanView() }
    }
}
struct SubscriptionDetailView: View {
    @EnvironmentObject var store: AppStore
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openURL) private var openURL
    let subscription: Subscription
    @State private var editing = false
    @State private var deleting = false
    @State private var busy = false
    @State private var error: String?
    @State private var destination: CancelDestination?
    var sub: Subscription { store.subscriptions.first(where: { $0.id == subscription.id }) ?? subscription }
    var body: some View {
        ScrollView {
            VStack(spacing: 24) {
                BrandIcon(name: sub.name, size: 78).padding(.top, 24)
                VStack(spacing: 8) { Text(sub.name).font(.largeTitle.bold()); Text(sub.category).font(.subheadline).foregroundStyle(Palette.muted) }
                VStack(spacing: 8) { Text(sub.cost.formatted).font(.system(size: 48, weight: .medium, design: .rounded)).tracking(-2); Text("Billed \(sub.billingCycle)").foregroundStyle(Palette.muted) }.frame(maxWidth: .infinity).card(Palette.sage)
                VStack(spacing: 18) {
                    detail("Next renewal", Dates.label(store.renewal(for: sub)))
                    Divider(); detail("Monthly equivalent", sub.monthlyCost.formatted)
                    Divider(); detail("Annual equivalent", sub.annualCost.formatted)
                    if let notes = sub.notes, !notes.isEmpty { Divider(); VStack(alignment: .leading, spacing: 8) { Text("Notes").font(.caption).foregroundStyle(Palette.muted); Text(notes).frame(maxWidth: .infinity, alignment: .leading) } }
                }.card()
                if let error { ErrorMessage(text: error) }
                Button("Edit subscription") { editing = true }.buttonStyle(PrimaryButton()).accessibilityIdentifier("editSubscription")
                Button {
                    busy = true
                    Task { do { destination = try await store.api.request("/api/subscriptions/\(sub.id)/cancel-link") } catch { self.error = error.localizedDescription; if (error as? APIError)?.status == 401 { store.handle(error) } }; busy = false }
                } label: { Label("Manage with provider", systemImage: "arrow.up.right.square") }.disabled(busy)
                Text("Open the provider’s website to change or cancel your plan. Removing it below only stops tracking it here.").font(.caption).multilineTextAlignment(.center).foregroundStyle(Palette.muted)
                Button("Remove from tracking", role: .destructive) { deleting = true }.disabled(busy).accessibilityIdentifier("removeSubscription")
            }.padding(24)
        }.screenBackground().foregroundStyle(Palette.ink).navigationTitle("Plan details").navigationBarTitleDisplayMode(.inline).toolbar(.visible, for: .navigationBar)
            .sheet(isPresented: $editing) { SubscriptionEditor(subscription: sub) }
            .confirmationDialog("Remove \(sub.name) from tracking?", isPresented: $deleting, titleVisibility: .visible) {
                Button("Remove plan", role: .destructive) { busy = true; Task { do { try await store.remove(sub); dismiss() } catch { self.error = error.localizedDescription }; busy = false } }
            } message: { Text("This deletes the record in Detective and removes its future synced renewal events. It does not cancel billing with the provider.") }
            .alert(destination?.official == true ? "Open provider website?" : "Find cancellation instructions?", isPresented: Binding(get: { destination != nil }, set: { if !$0 { destination = nil } })) {
                Button("Open website") { if let url = destination?.url, ["https", "http"].contains(url.scheme ?? "") { openURL(url) }; destination = nil }
                Button("Cancel", role: .cancel) { destination = nil }
            } message: { Text(destination?.url.host ?? "") }
    }
    func detail(_ key: String, _ value: String) -> some View { HStack { Text(key).foregroundStyle(Palette.muted); Spacer(); Text(value).fontWeight(.medium) }.font(.subheadline) }
}
struct SubscriptionEditor: View {
    @EnvironmentObject var store: AppStore
    @Environment(\.dismiss) private var dismiss
    var subscription: Subscription? = nil
    var suggestion: ScanSuggestion? = nil
    var onSaved: (() -> Void)? = nil
    @State private var name = ""
    @State private var cost = ""
    @State private var cycle = "monthly"
    @State private var category = ""
    @State private var date = Date()
    @State private var notes = ""
    @State private var trial = false
    @State private var busy = false
    @State private var error: String?
    @State private var categoryHint: CategorySuggestion?
    @State private var lookingUpOnline = false
    private let categories = ["Entertainment", "Music", "Gaming", "Software", "Health", "News", "Education", "Shopping", "Food", "Other"]
    var body: some View {
        NavigationStack {
            Form {
                Section("The essentials") {
                    TextField("Service name", text: $name).autocorrectionDisabled().accessibilityIdentifier("serviceName")
                    HStack { Text("USD").foregroundStyle(Palette.muted); TextField("Amount", text: $cost).keyboardType(.decimalPad).accessibilityIdentifier("planAmount") }
                    Picker("Billing cycle", selection: $cycle) { ForEach(["weekly", "monthly", "quarterly", "yearly"], id: \.self) { Text($0.capitalized).tag($0) } }
                    Toggle("This is a free trial", isOn: $trial).accessibilityIdentifier("freeTrial")
                    DatePicker(trial ? "Trial ends (first charge)" : (subscription == nil ? "Next payment" : "Billing anchor date"), selection: $date, displayedComponents: .date)
                }
                Section {
                    Picker("Category", selection: $category) {
                        Text("Detect automatically").tag("")
                        ForEach(Array(Set(categories + (category.isEmpty ? [] : [category]))).sorted(), id: \.self) { Text($0).tag($0) }
                    }
                    if category.isEmpty { categorySuggestionView }
                    TextField("Notes (optional)", text: $notes, axis: .vertical).lineLimit(3...6)
                } footer: { Text("Amounts are tracked in USD. The billing anchor preserves your original renewal day across shorter months.") }
                if let suggestion {
                    Section("Review before adding") {
                        Text("Source: \(suggestion.kind.replacingOccurrences(of: "_", with: " ")) · \(suggestion.confidence) confidence")
                        if suggestion.currency != "USD" { Text("The email amount is in \(suggestion.currency). Enter the correct USD amount before saving.").foregroundStyle(.orange) }
                        if suggestion.cycleGuessed { Text("Billing cycle was inferred. Please verify it.") }
                        if suggestion.nextPaymentEstimated { Text("Payment date was estimated. Please verify it.") }
                    }.font(.caption)
                }
                if let error { Section { ErrorMessage(text: error) } }
                Section { Button { save() } label: { HStack { Spacer(); if busy { ProgressView() }; Text("Save subscription"); Spacer() } }.disabled(busy || name.trimmingCharacters(in: .whitespaces).isEmpty || cost.isEmpty).accessibilityIdentifier("saveSubscription") }
            }.scrollContentBackground(.hidden).screenBackground().navigationTitle(subscription == nil ? "New subscription" : "Edit subscription").navigationBarTitleDisplayMode(.inline)
                .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() }.disabled(busy) } }
                .interactiveDismissDisabled(busy)
                .onAppear {
                    name = subscription?.name ?? suggestion?.name ?? ""
                    cost = subscription?.cost.raw ?? (suggestion?.currency == "USD" ? suggestion?.cost?.raw : nil) ?? ""
                    cycle = subscription?.billingCycle ?? suggestion?.billingCycle ?? "monthly"
                    category = subscription?.category ?? suggestion?.category ?? ""
                    date = (subscription?.nextPayment ?? suggestion?.nextPayment).map(Dates.parse) ?? Date()
                    notes = subscription?.notes ?? suggestion?.note ?? ""
                    trial = subscription.map { $0.trialEnds != nil } ?? (suggestion?.kind == "trial")
                }
                .task(id: name) {
                    categoryHint = nil; lookingUpOnline = false
                    guard name.count >= 3, category.isEmpty else { return }
                    do {
                        try await Task.sleep(for: .milliseconds(450))
                        let encoded = name.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed.subtracting(CharacterSet(charactersIn: "&+=?#"))) ?? ""
                        let local: CategorySuggestion = try await store.api.request("/api/categories/suggest?name=\(encoded)&online=false")
                        guard !Task.isCancelled else { return }
                        categoryHint = local
                        // Not in the built-in list: like the web version, ask Wikidata once typing has paused
                        // (only the name is sent; the server limits and caches lookups)
                        guard local.suggested == nil, local.candidates?.isEmpty ?? true else { return }
                        lookingUpOnline = true
                        defer { lookingUpOnline = false }
                        try await Task.sleep(for: .milliseconds(600))
                        let online: CategorySuggestion = try await store.api.request("/api/categories/suggest?name=\(encoded)&online=true")
                        if !Task.isCancelled { categoryHint = online }
                    } catch { /* A suggestion is optional; saving still validates on the server. */ }
                }
        }
    }
    @ViewBuilder private var categorySuggestionView: some View {
        if lookingUpOnline {
            HStack(spacing: 8) { ProgressView().controlSize(.small); Text("Not a service we know. Looking it up online…") }.font(.caption).foregroundStyle(Palette.muted)
        } else if let hint = categoryHint, let suggested = hint.suggested {
            Button { category = suggested } label: {
                switch hint.source {
                case "yours": Text("You used **\(suggested)** for this before. Tap to use it.")
                case "online": Text("Wikidata: “\(hint.description ?? "")” → **\(suggested)**. Tap to use it.")
                default: Text("Looks like **\(suggested)**. Tap to use it.")
                }
            }.font(.caption).accessibilityIdentifier("categorySuggestion")
        } else if let candidates = categoryHint?.candidates, !candidates.isEmpty {
            VStack(alignment: .leading, spacing: 6) {
                Text("Which one is it?").font(.caption).foregroundStyle(Palette.muted)
                ForEach(candidates.prefix(4), id: \.self) { option in
                    Button("\(option.service) → \(option.category)") { category = option.category }.font(.caption)
                }
            }
        } else if let description = categoryHint?.description, !description.isEmpty {
            Text("Wikidata: “\(description)”. Pick a category above.").font(.caption).foregroundStyle(Palette.muted)
        }
    }
    func save() {
        busy = true; error = nil
        let values: [String: Any] = ["name": name, "cost": cost, "billing_cycle": cycle, "category": category, "next_payment": Dates.key(date), "notes": notes, "trial": trial]
        Task {
            do { try await store.save(id: subscription?.id, values: values); onSaved?(); dismiss() }
            catch { self.error = error.localizedDescription; if (error as? APIError)?.status == 401 { store.handle(error) } }
            busy = false
        }
    }
}
