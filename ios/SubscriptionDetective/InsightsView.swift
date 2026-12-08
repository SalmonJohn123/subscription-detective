import SwiftUI
import Charts

struct InsightsView: View {
    @EnvironmentObject var store: AppStore
    @State private var budget = false
    var categories: [(name: String, money: Money)] { (store.summary?.byCategory ?? [:]).map { ($0.key, $0.value) }.sorted { $0.money.value > $1.money.value } }
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                VStack(alignment: .leading, spacing: 6) { Text("The bigger picture").font(.system(size: 31, weight: .semibold, design: .rounded)).tracking(-1); Text("Small commitments add up. Stay in the know.").font(.subheadline).foregroundStyle(Palette.muted) }
                HStack(spacing: 12) {
                    metric("MONTHLY", store.summary?.totalMonthly.formatted ?? "—", Palette.sage)
                    metric("YEARLY", store.summary?.totalAnnual.formatted ?? "—", .white)
                }
                VStack(alignment: .leading, spacing: 18) {
                    SectionTitle(title: "Where it goes", caption: "MONTHLY")
                    if categories.isEmpty { EmptyCard(icon: "chart.donut", title: "Your picture starts here", message: "Add a plan to see your spending by category.") }
                    else {
                        Chart(Array(categories.enumerated()), id: \.element.name) { index, item in
                            SectorMark(angle: .value("Monthly cost", item.money.double), innerRadius: .ratio(0.76), angularInset: 3).cornerRadius(5).foregroundStyle(Palette.colors[index % Palette.colors.count])
                        }.frame(height: 205).chartLegend(.hidden).chartBackground { _ in VStack(spacing: 5) { Text("\(store.subscriptions.count)").font(.system(size: 38, weight: .medium, design: .rounded)); Text("ACTIVE PLANS").font(.system(size: 9, weight: .medium)).tracking(1.5).foregroundStyle(Palette.muted) } }
                        ForEach(Array(categories.enumerated()), id: \.element.name) { index, item in HStack { Circle().fill(Palette.colors[index % Palette.colors.count]).frame(width: 8, height: 8); Text(item.name).font(.subheadline); Spacer(); Text(item.money.formatted).font(.subheadline.weight(.medium)) } }
                    }
                }.card()
                VStack(alignment: .leading, spacing: 18) {
                    SectionTitle(title: "Looking ahead", caption: "12 MONTHS")
                    Text("Actual scheduled charges, starting today.").font(.caption).foregroundStyle(Palette.muted)
                    Chart(store.cashflow) { month in
                        BarMark(x: .value("Month", String(month.month.suffix(2))), y: .value("Charges", month.amount.double)).cornerRadius(4).foregroundStyle(Palette.ink)
                        if let limit = store.budget?.monthlyBudget { RuleMark(y: .value("Budget", limit.double)).lineStyle(StrokeStyle(lineWidth: 1, dash: [4])).foregroundStyle(Color.orange) }
                    }.frame(height: 180).chartYAxis { AxisMarks(position: .leading) }.accessibilityLabel("Projected monthly charges")
                    DisclosureGroup("View all months") { ForEach(store.cashflow) { month in HStack { Text(Dates.formatter("MMM yyyy").string(from: Dates.parse(month.month + "-01"))); Spacer(); Text(month.amount.formatted) }.font(.caption).padding(.vertical, 5) } }
                    if store.budget?.monthlyBudget != nil { Text("Dashed line: your monthly budget").font(.caption2).foregroundStyle(Palette.muted) }
                }.card()
                Button { budget = true } label: { Label("Adjust your monthly budget", systemImage: "slider.horizontal.3") }.buttonStyle(PrimaryButton()).padding(.bottom, 20)
            }.padding(24)
        }.refreshable { await store.refresh() }.sheet(isPresented: $budget) { BudgetEditor() }
    }
    func metric(_ title: String, _ value: String, _ color: Color) -> some View { VStack(alignment: .leading, spacing: 14) { Text(title).font(.system(size: 9, weight: .semibold)).tracking(1.5).foregroundStyle(Palette.muted); Text(value).font(.system(size: 25, weight: .medium, design: .rounded)).minimumScaleFactor(0.5).lineLimit(1) }.frame(maxWidth: .infinity, alignment: .leading).card(color) }
}
struct BudgetEditor: View {
    @EnvironmentObject var store: AppStore
    @Environment(\.dismiss) private var dismiss
    @State private var amount = ""
    @State private var busy = false
    @State private var error: String?
    var body: some View {
        NavigationStack {
            Form {
                Section { TextField("Monthly budget in USD", text: $amount).keyboardType(.decimalPad).accessibilityIdentifier("budgetAmount") } header: { Text("Make space for what matters") } footer: { Text("Leave empty to remove your budget. Your budget compares against the monthly equivalent of all tracked plans.") }
                if let error { ErrorMessage(text: error) }
                Button(busy ? "Saving…" : "Save budget") {
                    busy = true
                    Task { do { let _: Budget = try await store.api.request("/api/budget", method: "PUT", body: ["monthly_budget": amount.isEmpty ? NSNull() : amount as Any]); await store.refresh(); dismiss() } catch { self.error = error.localizedDescription }; busy = false }
                }.disabled(busy).accessibilityIdentifier("saveBudget")
            }.scrollContentBackground(.hidden).screenBackground().navigationTitle("Monthly budget").navigationBarTitleDisplayMode(.inline)
                .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() }.disabled(busy) } }.interactiveDismissDisabled(busy)
                .onAppear { amount = store.budget?.monthlyBudget?.raw ?? "" }
        }
    }
}
