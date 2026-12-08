import SwiftUI

struct RootView: View {
    @EnvironmentObject var store: AppStore
    @Environment(\.scenePhase) private var scenePhase
    var body: some View {
        Group {
            if store.restoring { VStack(spacing: 22) { Image(systemName: "viewfinder.circle").font(.system(size: 64, weight: .thin)); Text("detective.").font(.largeTitle.bold()); ProgressView() }.frame(maxWidth: .infinity, maxHeight: .infinity).screenBackground() }
            else if store.user == nil { AuthView() }
            else { MainView() }
        }.onChange(of: scenePhase) { _, phase in
            if phase == .active && store.user != nil { Task { await store.refresh() } }
        }
    }
}
struct MainView: View {
    @EnvironmentObject var store: AppStore
    @State private var settings = false
    @State private var notifications = false
    private let tabs = [("Home", "house"), ("Plans", "square.stack"), ("Calendar", "calendar"), ("Insights", "chart.bar.xaxis")]
    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                HStack {
                    HStack(spacing: 6) { Image(systemName: "viewfinder").font(.system(size: 21, weight: .semibold)); Text("detective.").font(.system(size: 25, weight: .bold, design: .rounded)).tracking(-1.1) }
                    Spacer()
                    Button { notifications = true } label: {
                        Image(systemName: "bell").font(.system(size: 20)).overlay(alignment: .topTrailing) {
                            if store.notices.unread > 0 { Circle().fill(Palette.lime).frame(width: 8, height: 8).offset(x: 3, y: -2) }
                        }.frame(width: 40, height: 44)
                    }.accessibilityLabel("Notifications")
                    Button { settings = true } label: {
                        Text(String(store.user?.username.prefix(2) ?? "SD").uppercased()).font(.system(size: 12, weight: .semibold)).frame(width: 42, height: 42).background(Palette.sage.opacity(0.7), in: Circle())
                    }.accessibilityLabel("Settings")
                }.padding(.horizontal, 24).padding(.vertical, 12)
                if let error = store.error {
                    VStack { ErrorMessage(text: error); Button("Retry") { Task { await store.refresh() } } }.padding(.horizontal, 22)
                }
                Group {
                    switch store.selectedTab {
                    case 1: PlansView()
                    case 2: CalendarView()
                    case 3: InsightsView()
                    default: HomeView()
                    }
                }.frame(maxWidth: .infinity, maxHeight: .infinity)
            }
            .foregroundStyle(Palette.ink).screenBackground()
            .safeAreaInset(edge: .bottom, spacing: 0) {
                HStack(spacing: 2) {
                    ForEach(0..<tabs.count, id: \.self) { index in
                        Button { withAnimation(.easeInOut(duration: 0.18)) { store.selectedTab = index } } label: {
                            VStack(spacing: 5) {
                                Image(systemName: tabs[index].1).font(.system(size: 20, weight: .regular))
                                Text(tabs[index].0).font(.system(size: 10, weight: .medium))
                            }.frame(maxWidth: .infinity).frame(height: 58)
                                .foregroundStyle(store.selectedTab == index ? Palette.background : Palette.muted)
                                .background(store.selectedTab == index ? Palette.ink : .clear, in: RoundedRectangle(cornerRadius: 22))
                        }.accessibilityIdentifier("tab\(tabs[index].0)").accessibilityAddTraits(store.selectedTab == index ? .isSelected : [])
                    }
                }.padding(6).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 29))
                    .overlay(RoundedRectangle(cornerRadius: 29).stroke(Palette.line.opacity(0.7), lineWidth: 1))
                    .padding(.horizontal, 18).padding(.bottom, 6)
            }
            .toolbar(.hidden, for: .navigationBar)
            .sheet(isPresented: $settings) { SettingsView() }
            .sheet(isPresented: $notifications) { NotificationsView() }
        }
    }
}
struct AuthView: View {
    @EnvironmentObject var store: AppStore
    @State private var username = ""
    @State private var password = ""
    @State private var register = false
    @State private var busy = false
    @State private var error: String?
    @State private var server = false
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                HStack { Text("detective.").font(.system(size: 28, weight: .bold, design: .rounded)); Spacer(); Image(systemName: "viewfinder").font(.title2) }.padding(.top, 24)
                ZStack {
                    Circle().stroke(Palette.line, lineWidth: 1).frame(width: 220, height: 220)
                    Circle().stroke(Palette.line, lineWidth: 1).frame(width: 160, height: 160)
                    Image(systemName: "viewfinder.circle.fill").font(.system(size: 90, weight: .ultraLight)).foregroundStyle(Palette.ink)
                    Image(systemName: "sparkle").font(.title).offset(x: 80, y: -65).foregroundStyle(Palette.ink)
                    Text("LESS SPEND. MORE LIFE.").font(.system(size: 9, weight: .semibold)).tracking(2).padding(10).background(Palette.lime, in: Capsule()).offset(y: 92)
                }.frame(maxWidth: .infinity).padding(.vertical, 12).accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 10) {
                    Text("Make room\nfor what matters.").font(.system(size: 40, weight: .semibold, design: .rounded)).tracking(-1.8)
                    Text("All your subscriptions. One clear picture.").font(.system(size: 16)).foregroundStyle(Palette.muted)
                }
                VStack(spacing: 14) {
                    TextField("Username", text: $username).textContentType(.username).textInputAutocapitalization(.never).autocorrectionDisabled().accessibilityIdentifier("username")
                    Divider()
                    SecureField("Password", text: $password).textContentType(register ? .newPassword : .password).accessibilityIdentifier("password")
                }.padding(20).background(.white, in: RoundedRectangle(cornerRadius: 20))
                if register { Text("Username: 3–30 letters, numbers, dots, dashes or underscores. Password: at least 8 characters.").font(.caption).foregroundStyle(Palette.muted) }
                if let message = error ?? store.error { ErrorMessage(text: message) }
                Button {
                    busy = true; error = nil; store.error = nil
                    Task {
                        do { try await store.authenticate(username: username, password: password, register: register); password = "" }
                        catch { self.error = error.localizedDescription }
                        busy = false
                    }
                } label: {
                    HStack { if busy { ProgressView() }; Text(register ? "Create account" : "Sign in"); Spacer(); Image(systemName: "arrow.up.right") }.padding(.horizontal, 20)
                }.buttonStyle(PrimaryButton()).disabled(busy || username.isEmpty || password.isEmpty).accessibilityIdentifier("authenticate")
                Button(register ? "Already have an account? Sign in" : "New here? Create an account") { register.toggle(); error = nil }.font(.subheadline).frame(maxWidth: .infinity).accessibilityIdentifier("toggleRegister")
                Button("Connection settings") { server = true }.font(.caption).foregroundStyle(Palette.muted).frame(maxWidth: .infinity).padding(.bottom, 20)
            }.padding(.horizontal, 28)
        }.scrollDismissesKeyboard(.interactively).foregroundStyle(Palette.ink).screenBackground().sheet(isPresented: $server) { ServerSettingsView() }
    }
}
