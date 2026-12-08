import SwiftUI

struct HomeView: View {
    @EnvironmentObject var store: AppStore
    @State private var add = false
    @State private var scan = false
    @State private var budget = false
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 25) {
                VStack(alignment: .leading, spacing: 7) {
                    Text(Dates.formatter("EEEE, d MMMM").string(from: Date())).font(.system(size: 13)).foregroundStyle(Palette.muted)
                    Text("A little clarity.\nA lot more freedom.").font(.system(size: 31, weight: .semibold, design: .rounded)).tracking(-1.2)
                }.padding(.top, 12)
                VStack(alignment: .leading, spacing: 22) {
                    HStack { Text("Your monthly spend").font(.system(size: 14)); Spacer(); Text("USD").font(.system(size: 10, weight: .medium)).padding(.horizontal, 11).padding(.vertical, 8).overlay(Capsule().stroke(.white.opacity(0.25))) }.foregroundStyle(.white.opacity(0.75))
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        Text(store.summary?.totalMonthly.formatted ?? "—").font(.system(size: 47, weight: .medium, design: .rounded)).tracking(-2).minimumScaleFactor(0.5).lineLimit(1)
                        Text("/ month").font(.system(size: 12)).foregroundStyle(.white.opacity(0.5))
                    }
                    HStack(spacing: 8) {
                        Label("\(store.summary?.count ?? 0) active plans", systemImage: "square.stack").font(.system(size: 12))
                        Spacer()
                        Text("\(store.summary?.totalAnnual.formatted ?? "—") / year").font(.system(size: 12))
                    }.foregroundStyle(.white.opacity(0.65))
                    HStack(spacing: 8) {
                        Button { add = true } label: { Label("Add plan", systemImage: "plus").frame(maxWidth: .infinity).padding(.vertical, 14).background(Palette.lime, in: RoundedRectangle(cornerRadius: 14)).foregroundStyle(Palette.ink) }.accessibilityIdentifier("addPlan")
                        Button { scan = true } label: { Label("Scan inbox", systemImage: "viewfinder").frame(maxWidth: .infinity).padding(.vertical, 14).background(.white.opacity(0.08), in: RoundedRectangle(cornerRadius: 14)) }
                    }.font(.system(size: 13, weight: .medium))
                }.padding(24).foregroundStyle(.white)
                    .background {
                        ZStack(alignment: .topTrailing) {
                            Palette.ink
                            ForEach(0..<3) { i in Circle().stroke(.white.opacity(0.04), lineWidth: 25).frame(width: CGFloat(110 + i * 65)).offset(x: 90, y: -100) }
                        }.clipShape(RoundedRectangle(cornerRadius: 29))
                    }
                VStack(spacing: 12) {
                    SectionTitle(title: "Room to breathe", caption: "YOUR BUDGET")
                    Button { budget = true } label: {
                        VStack(alignment: .leading, spacing: 16) {
                            HStack {
                                VStack(alignment: .leading, spacing: 6) {
                                    Text(store.budget?.status.map { $0.remaining.value >= 0 ? "\($0.remaining.formatted) left this month" : "\(Money(-$0.remaining.value).formatted) over budget" } ?? "Give your spending a little structure").font(.system(size: 16, weight: .medium))
                                    Text(store.budget?.status.map { "\($0.spent.formatted) of \($0.budget.formatted) monthly budget" } ?? "Set a monthly budget that works for you.").font(.system(size: 12)).foregroundStyle(Palette.muted)
                                }
                                Spacer(); Image(systemName: "arrow.up.right").font(.system(size: 25, weight: .light))
                            }
                            if let status = store.budget?.status { ProgressView(value: min(Double(status.percent), 100), total: 100).tint(status.level == "over" ? .orange : Palette.ink) }
                        }.card(Palette.sage)
                    }.buttonStyle(.plain)
                }
                VStack(spacing: 12) {
                    HStack { SectionTitle(title: "Coming up next"); Button("See all") { store.selectedTab = 2 }.font(.system(size: 12)) }
                    if let payments = store.summary?.upcoming, !payments.isEmpty {
                        VStack(spacing: 0) { ForEach(Array(payments.prefix(4))) { payment in
                            if let sub = store.subscriptions.first(where: { $0.id == payment.subscriptionId }) { NavigationLink { SubscriptionDetailView(subscription: sub) } label: { PaymentRow(payment: payment) }.buttonStyle(.plain) }
                        } }
                    } else { EmptyCard(icon: "sparkles", title: "A fresh start", message: "Add your first plan or scan your emails to see upcoming renewals here.") }
                }
                HStack { Spacer(); Text("A CLEARER PICTURE. EVERY DAY.").font(.system(size: 9, weight: .medium)).tracking(1.7).foregroundStyle(Palette.muted); Spacer() }.padding(.vertical, 10)
            }.padding(.horizontal, 24).padding(.bottom, 20)
        }.refreshable { await store.refresh() }
            .sheet(isPresented: $add) { SubscriptionEditor() }
            .sheet(isPresented: $scan) { ScanView() }
            .sheet(isPresented: $budget) { BudgetEditor() }
    }
}
