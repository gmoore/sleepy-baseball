import SwiftUI

struct RootView: View {
    @Environment(ScheduleStore.self) private var store
    @Environment(AudioPlayer.self) private var player
    @Environment(\.scenePhase) private var scenePhase
    @State private var showPlayer = false

    var body: some View {
        ScrollView {
            VStack(spacing: 20) {
                header
                CalendarView(onPlay: { episode in
                    if player.episode?.id != episode.id || !player.isPlaying { player.play(episode) }
                    showPlayer = true
                })
            }
            .padding(.horizontal, 20)
            .padding(.bottom, 24)
        }
        .refreshable { await store.load() }
        .background(Theme.green.ignoresSafeArea())
        .safeAreaInset(edge: .bottom, spacing: 0) {
            if player.episode != nil {
                MiniPlayerBar { showPlayer = true }
            }
        }
        .sheet(isPresented: $showPlayer) {
            NowPlayingView()
                .presentationDragIndicator(.visible)
                .presentationBackground(Theme.green)
        }
        .task(id: scenePhase) {
            // Refresh on launch and on every return to the foreground, then keep
            // the clock moving so an episode appears when its release time passes.
            guard scenePhase == .active else { return }
            await store.load()
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(30))
                store.now = Date()
            }
        }
    }

    private var header: some View {
        VStack(spacing: 6) {
            Text("Sleepy Baseball")
                .font(Theme.title(30))
                .foregroundStyle(Theme.cream)
            Rectangle()
                .fill(Theme.gold)
                .frame(width: 56, height: 2)
            if store.isSample {
                Text("Sample episodes · no server configured")
                    .font(.caption)
                    .foregroundStyle(Theme.cream.opacity(0.6))
                    .padding(.top, 2)
            }
        }
        .frame(maxWidth: .infinity)
        .padding(.top, 12)
    }
}
