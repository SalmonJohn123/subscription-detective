import SwiftUI

struct RootView: View {
    @EnvironmentObject var store: AppStore
    @Environment(\.scenePhase) private var scenePhase
    var body: some View {
        Group {
            if store.restoring { VStack(spacing: 22) { Image(systemName: "viewfinder.circle").font(.system(size: 64, weight: .thin)); Text("subscription.").font(.largeTitle.bold()); ProgressView() }.frame(maxWidth: .infinity, maxHeight: .infinity).screenBackground() }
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
                    HStack(spacing: 6) { Image(systemName: "viewfinder").font(.system(size: 21, weight: .semibold)); Text("subscription.").font(.system(size: 25, weight: .bold, design: .rounded)).tracking(-1.1) }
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
    @FocusState private var focus: Field?
    private enum Field { case username, password }
    /// How much of the screen there is: the layout shrinks to fit instead of scrolling
    /// (smaller phones, the keyboard, or an error message take room away).
    private enum Room: Int, Comparable { case tight, compact, regular, roomy; static func < (a: Room, b: Room) -> Bool { a.rawValue < b.rawValue } }
    private func room(_ height: CGFloat) -> Room { height >= 720 ? .roomy : height >= 600 ? .regular : height >= 470 ? .compact : .tight }
    var body: some View {
        GeometryReader { geo in
            // the register hint and an error message need room too
            let room = room(geo.size.height - (register ? 50 : 0) - (error ?? store.error == nil ? 0 : 64))
            VStack(alignment: .leading, spacing: 0) {
                HStack { Text("subscription.").font(.system(size: 28, weight: .bold, design: .rounded)); Spacer(); Image(systemName: "viewfinder").font(.title2) }
                    .padding(.top, room == .tight ? 4 : 12)
                Spacer(minLength: 8)
                if room >= .regular {
                    hero(size: room == .roomy ? 200 : 140).frame(maxWidth: .infinity).transition(.opacity.combined(with: .scale(scale: 0.9)))
                    Spacer(minLength: 8)
                }
                if room >= .compact {
                    VStack(alignment: .leading, spacing: 8) {
                        Text("Make room\nfor what matters.").font(.system(size: room == .roomy ? 38 : 32, weight: .semibold, design: .rounded)).tracking(-1.6).fixedSize(horizontal: false, vertical: true)
                        Text("All your subscriptions. One clear picture.").font(.system(size: 16)).foregroundStyle(Palette.muted)
                    }.transition(.opacity)
                    Spacer(minLength: 12)
                }
                form(room)
                Spacer(minLength: 8)
                Button("Connection settings") { server = true }.font(.caption).foregroundStyle(Palette.muted).frame(maxWidth: .infinity).padding(.bottom, 8)
            }
            .padding(.horizontal, 28)
            .frame(width: geo.size.width, height: geo.size.height)
            .animation(.easeInOut(duration: 0.22), value: room)
        }
        .contentShape(Rectangle()).onTapGesture { focus = nil }
        .foregroundStyle(Palette.ink).screenBackground().sheet(isPresented: $server) { ServerSettingsView() }
    }
    private func hero(size: CGFloat) -> some View {
        ZStack {
            Circle().stroke(Palette.line, lineWidth: 1).frame(width: size, height: size)
            Circle().stroke(Palette.line, lineWidth: 1).frame(width: size * 0.73, height: size * 0.73)
            Image(systemName: "viewfinder.circle.fill").font(.system(size: size * 0.41, weight: .ultraLight)).foregroundStyle(Palette.ink)
            Image(systemName: "sparkle").font(.system(size: size * 0.13)).offset(x: size * 0.36, y: -size * 0.3).foregroundStyle(Palette.ink)
            Text("LESS SPEND. MORE LIFE.").font(.system(size: 9, weight: .semibold)).tracking(2).padding(10).background(Palette.lime, in: Capsule()).offset(y: size * 0.42)
        }.frame(height: size + 24).accessibilityHidden(true)
    }
    private func form(_ room: Room) -> some View {
        VStack(alignment: .leading, spacing: room == .tight ? 10 : 14) {
            VStack(spacing: 14) {
                TextField("Username", text: $username).textContentType(.username).textInputAutocapitalization(.never).autocorrectionDisabled()
                    .focused($focus, equals: .username).submitLabel(.next).onSubmit { focus = .password }.accessibilityIdentifier("username")
                Divider()
                SecureField("Password", text: $password).textContentType(register ? .newPassword : .password)
                    .focused($focus, equals: .password).submitLabel(.go).onSubmit { if canSubmit { submit() } }.accessibilityIdentifier("password")
            }.padding(room == .tight ? 16 : 20).background(.white, in: RoundedRectangle(cornerRadius: 20))
            if register { Text("Username: 3–30 letters, numbers, dots, dashes or underscores. Password: at least 8 characters.").font(.caption).foregroundStyle(Palette.muted).fixedSize(horizontal: false, vertical: true) }
            if let message = error ?? store.error { ErrorMessage(text: message) }
            Button { submit() } label: {
                HStack { if busy { ProgressView() }; Text(register ? "Create account" : "Sign in"); Spacer(); Image(systemName: "arrow.up.right") }.padding(.horizontal, 20)
            }.buttonStyle(PrimaryButton()).disabled(!canSubmit).accessibilityIdentifier("authenticate")
            Button(register ? "Already have an account? Sign in" : "New here? Create an account") { register.toggle(); error = nil }.font(.subheadline).frame(maxWidth: .infinity).accessibilityIdentifier("toggleRegister")
        }
    }
    private var canSubmit: Bool { !busy && !username.isEmpty && !password.isEmpty }
    private func submit() {
        busy = true; error = nil; store.error = nil
        Task {
            do { try await store.authenticate(username: username, password: password, register: register); password = "" }
            catch { self.error = error.localizedDescription }
            busy = false
        }
    }
}
