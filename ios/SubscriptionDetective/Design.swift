import SafariServices
import SwiftUI

enum Palette {
    static let background = Color(red: 0.96, green: 0.97, blue: 0.94)
    static let ink = Color(red: 0.09, green: 0.19, blue: 0.16)
    static let muted = Color(red: 0.42, green: 0.49, blue: 0.44)
    static let lime = Color(red: 0.84, green: 1, blue: 0.40)
    static let sage = Color(red: 0.89, green: 0.92, blue: 0.82)
    static let line = Color(red: 0.85, green: 0.88, blue: 0.83)
    static let trial = Color(red: 0.99, green: 0.89, blue: 0.74)        // free-trial cards
    static let trialInk = Color(red: 0.62, green: 0.33, blue: 0.05)     // free-trial text and badge
    static let urgent = Color(red: 0.75, green: 0.18, blue: 0.13)       // a trial that ends within 3 days
    static let colors: [Color] = [ink, Color(red: 0.50, green: 0.64, blue: 0.40), Color(red: 0.73, green: 0.79, blue: 0.44), Color(red: 0.90, green: 0.66, blue: 0.43), Color(red: 0.59, green: 0.64, blue: 0.76)]
}
struct PrimaryButton: ButtonStyle {
    var dark = false
    @Environment(\.isEnabled) private var isEnabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.font(.system(size: 16, weight: .semibold)).frame(maxWidth: .infinity).padding(.vertical, 17)
            .foregroundStyle(dark ? .white : Palette.ink)
            .background(dark ? Palette.ink : Palette.lime, in: RoundedRectangle(cornerRadius: 18))
            .opacity(!isEnabled ? 0.45 : configuration.isPressed ? 0.65 : 1)   // a disabled button must look it
    }
}
struct BrandIcon: View {
    let name: String
    var size: CGFloat = 46
    private var appearance: (String, Color) {
        let key = name.lowercased()
        if key.contains("netflix") { return ("N", .red) }
        if key.contains("spotify") { return ("waveform", Color(red: 0.1, green: 0.65, blue: 0.3)) }
        if key.contains("icloud") || key.contains("cloud") { return ("cloud.fill", .blue) }
        if key.contains("apple") { return ("apple.logo", Palette.ink) }
        if key.contains("notion") { return ("N", Palette.ink) }
        if key.contains("adobe") { return ("A", .red) }
        if key.contains("gym") || key.contains("fitness") { return ("figure.strengthtraining.traditional", .orange) }
        return (String(name.prefix(1)).uppercased(), Palette.ink)
    }
    var body: some View {
        Group {
            if appearance.0.count == 1 { Text(appearance.0).font(.system(size: size * 0.47, weight: .bold)) }
            else { Image(systemName: appearance.0).font(.system(size: size * 0.43, weight: .semibold)) }
        }.foregroundStyle(appearance.1).frame(width: size, height: size)
            .background(appearance.1.opacity(0.08), in: RoundedRectangle(cornerRadius: size * 0.30))
            .accessibilityHidden(true)
    }
}
struct SectionTitle: View {
    let title: String
    var caption: String? = nil
    var body: some View {
        HStack(alignment: .firstTextBaseline) {
            Text(title).font(.system(size: 23, weight: .semibold, design: .rounded)).tracking(-0.7)
            Spacer()
            if let caption { Text(caption).font(.system(size: 11, weight: .medium)).foregroundStyle(Palette.muted) }
        }.foregroundStyle(Palette.ink)
    }
}
/// The "FREE TRIAL" tag on a plan, so trials stand out from paid plans.
struct TrialBadge: View {
    var body: some View {
        Label("FREE TRIAL", systemImage: "gift.fill").font(.system(size: 10, weight: .bold)).tracking(0.8)
            .padding(.horizontal, 8).padding(.vertical, 4)
            .foregroundStyle(.white).background(Palette.trialInk, in: Capsule())
            .lineLimit(1).fixedSize()           // never wrap: next to a long name, the name gives way
            .accessibilityLabel("Free trial")
    }
}
struct EmptyCard: View {
    let icon: String; let title: String; let message: String
    var body: some View {
        VStack(spacing: 14) {
            Image(systemName: icon).font(.system(size: 28, weight: .light)).padding(20).background(Palette.sage, in: Circle())
            if !title.isEmpty { Text(title).font(.headline) }
            Text(message).font(.subheadline).foregroundStyle(Palette.muted).multilineTextAlignment(.center)
        }.frame(maxWidth: .infinity).padding(28).background(.white.opacity(0.65), in: RoundedRectangle(cornerRadius: 24))
    }
}
struct ErrorMessage: View {
    let text: String
    var body: some View {
        Label(text, systemImage: "exclamationmark.circle").font(.subheadline)
            .foregroundStyle(Color(red: 0.65, green: 0.20, blue: 0.13)).padding(16)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Color.orange.opacity(0.10), in: RoundedRectangle(cornerRadius: 16))
            .accessibilityIdentifier("errorMessage")
    }
}
struct PaymentRow: View {
    let payment: Payment
    var subscription: Subscription? = nil      // to mark the first charge after a free trial
    var firstChargeAfterTrial: Bool { subscription?.trialDaysLeft() != nil && subscription?.trialEnds == payment.date }
    var body: some View {
        HStack(spacing: 13) {
            BrandIcon(name: payment.name)
            VStack(alignment: .leading, spacing: 5) {
                Text(payment.name).font(.system(size: 16, weight: .semibold))
                if firstChargeAfterTrial {
                    HStack(spacing: 8) { TrialBadge(); Text("Charges \(Dates.short(payment.date))").font(.system(size: 13, weight: .medium)).foregroundStyle(Palette.trialInk).lineLimit(1).minimumScaleFactor(0.8) }
                } else {
                    Text(Dates.short(payment.date)).font(.system(size: 13)).foregroundStyle(Palette.muted)
                }
            }
            Spacer()
            Text(payment.amount.formatted).font(.system(size: 17, weight: .medium)).monospacedDigit()
        }.foregroundStyle(Palette.ink).padding(.vertical, 10)
    }
}
extension View {
    func card(_ color: Color = .white.opacity(0.75)) -> some View {
        padding(20).background(color, in: RoundedRectangle(cornerRadius: 24))
    }
    func screenBackground() -> some View { background(Palette.background.ignoresSafeArea()) }
}

/// A web page shown inside the app (Safari's in-app browser: its own address bar, Done button,
/// share and "Open in Safari"). The page cannot read anything from the app.
struct WebPage: Identifiable { let url: URL; var id: String { url.absoluteString } }
struct InAppBrowser: UIViewControllerRepresentable {
    let url: URL
    var onDone: () -> Void = {}
    func makeCoordinator() -> Coordinator { Coordinator(onDone: onDone) }
    func makeUIViewController(context: Context) -> SFSafariViewController {
        let browser = SFSafariViewController(url: url)
        browser.preferredControlTintColor = UIColor(Palette.ink)
        browser.dismissButtonStyle = .done
        browser.delegate = context.coordinator
        return browser
    }
    func updateUIViewController(_ controller: SFSafariViewController, context: Context) {}
    final class Coordinator: NSObject, SFSafariViewControllerDelegate {
        let onDone: () -> Void
        init(onDone: @escaping () -> Void) { self.onDone = onDone }
        func safariViewControllerDidFinish(_ controller: SFSafariViewController) { onDone() }
    }
}
