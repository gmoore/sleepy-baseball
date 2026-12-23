import AVKit
import SwiftUI

struct NowPlayingView: View {
    @Environment(AudioPlayer.self) private var player
    /// 0...1 while a finger is on the scrubber. Resets itself if the drag is cancelled.
    @GestureState private var scrubFraction: Double?
    @State private var showSleepTimer = false

    var body: some View {
        VStack(spacing: 0) {
            Spacer(minLength: 24)
            EpisodeArtwork(url: player.episode?.artworkURL)
                .padding(.horizontal, 24)
            Spacer(minLength: 24)

            VStack(spacing: 6) {
                Text(player.episode?.name ?? "")
                    .font(Theme.title(26))
                    .foregroundStyle(Theme.cream)
                    .multilineTextAlignment(.center)
                Text(statusLine)
                    .font(.subheadline)
                    .foregroundStyle(player.playbackFailed ? Theme.gold : Theme.cream.opacity(0.65))
            }

            scrubber
                .padding(.top, 24)
            transport
                .padding(.top, 12)

            HStack {
                sleepTimerButton
                Spacer()
                RoutePicker()
                    .frame(width: 48, height: 48)
                    .accessibilityLabel("AirPlay")
            }
            .padding(.top, 20)
        }
        .padding(.horizontal, 28)
        .padding(.bottom, 16)
        .sheet(isPresented: $showSleepTimer) {
            SleepTimerSheet()
                .presentationDetents([.medium])
                .presentationBackground(Theme.green)
        }
    }

    private var statusLine: String {
        if player.playbackFailed { return "Couldn't play this game. Tap play to retry." }
        guard let episode = player.episode else { return "" }
        let calendar = Calendar(identifier: .gregorian)
        return episode.day.date(in: calendar)?.formatted(.dateTime.weekday(.wide).month(.wide).day()) ?? ""
    }

    // A hand-rolled scrubber: the system Slider doesn't reliably report the end
    // of a drag, which left the seek undone and the slider frozen.
    private var scrubber: some View {
        let duration = max(player.duration, 1)
        let time = scrubFraction.map { $0 * duration } ?? player.currentTime
        let fraction = min(max(time / duration, 0), 1)
        let thumb: CGFloat = scrubFraction == nil ? 16 : 24

        return VStack(spacing: 0) {
            GeometryReader { geo in
                let width = geo.size.width
                ZStack(alignment: .leading) {
                    Capsule()
                        .fill(Theme.cream.opacity(0.2))
                        .frame(height: 5)
                    Capsule()
                        .fill(Theme.gold)
                        .frame(width: width * fraction, height: 5)
                    Circle()
                        .fill(Theme.cream)
                        .frame(width: thumb, height: thumb)
                        .offset(x: (width - thumb) * fraction)
                }
                .frame(maxHeight: .infinity)
                .contentShape(Rectangle())
                .gesture(
                    DragGesture(minimumDistance: 0)
                        .updating($scrubFraction) { value, state, _ in
                            state = min(max(value.location.x / width, 0), 1)
                        }
                        .onEnded { value in
                            player.seek(to: min(max(value.location.x / width, 0), 1) * duration)
                        }
                )
            }
            .frame(height: 44)
            .animation(.easeOut(duration: 0.15), value: scrubFraction == nil)
            .accessibilityElement()
            .accessibilityLabel("Position")
            .accessibilityValue(Format.clock(time))
            .accessibilityIdentifier("nowPlaying.scrubber")
            .accessibilityAdjustableAction { direction in
                switch direction {
                case .increment: player.skip(by: AudioPlayer.skipInterval)
                case .decrement: player.skip(by: -AudioPlayer.skipInterval)
                @unknown default: break
                }
            }

            HStack {
                Text(Format.clock(time))
                Spacer()
                Text("-" + Format.clock(player.duration - time))
            }
            .font(.caption)
            .monospacedDigit()
            .foregroundStyle(Theme.cream.opacity(0.65))
        }
    }

    private var transport: some View {
        HStack(spacing: 36) {
            Button {
                player.skip(by: -AudioPlayer.skipInterval)
            } label: {
                Image(systemName: "gobackward.30")
                    .font(.system(size: 32))
                    .frame(width: 60, height: 60)
            }
            .accessibilityLabel("Rewind 30 seconds")

            Button {
                player.togglePlayPause()
            } label: {
                ZStack {
                    Circle().fill(Theme.gold)
                    Image(systemName: player.isPlaying ? "pause.fill" : "play.fill")
                        .font(.system(size: 32))
                        .foregroundStyle(Theme.green)
                    if player.isBuffering {
                        Circle()
                            .strokeBorder(Theme.cream.opacity(0.7), lineWidth: 3)
                            .padding(-6)
                    }
                }
                .frame(width: 80, height: 80)
            }
            .accessibilityLabel(player.isPlaying ? "Pause" : "Play")
            .accessibilityIdentifier("nowPlaying.playPause")

            Button {
                player.skip(by: AudioPlayer.skipInterval)
            } label: {
                Image(systemName: "goforward.30")
                    .font(.system(size: 32))
                    .frame(width: 60, height: 60)
            }
            .accessibilityLabel("Skip ahead 30 seconds")
        }
        .foregroundStyle(Theme.cream)
        .buttonStyle(.plain)
    }

    private var sleepTimerButton: some View {
        Button {
            showSleepTimer = true
        } label: {
            HStack(spacing: 8) {
                Image(systemName: player.sleepTimerEnd == nil ? "moon" : "moon.fill")
                    .font(.system(size: 20))
                if let end = player.sleepTimerEnd {
                    TimelineView(.periodic(from: .now, by: 1)) { context in
                        Text(Format.clock(end.timeIntervalSince(context.date)))
                            .monospacedDigit()
                    }
                } else {
                    Text("Sleep Timer")
                }
            }
            .font(Theme.body(16, weight: .semibold))
            .padding(.horizontal, 16)
            .frame(minHeight: 48)
            .background(player.sleepTimerEnd == nil ? Theme.panel : Theme.brick, in: Capsule())
            .foregroundStyle(Theme.cream)
        }
        .buttonStyle(.plain)
        .accessibilityLabel(player.sleepTimerEnd == nil ? "Sleep timer" : "Sleep timer on")
    }
}

struct SleepTimerSheet: View {
    @Environment(AudioPlayer.self) private var player
    @Environment(\.dismiss) private var dismiss

    private let options = [5, 15, 30, 45, 60, 90]

    var body: some View {
        VStack(spacing: 18) {
            Text("Sleep Timer")
                .font(Theme.title(22))
                .foregroundStyle(Theme.cream)
                .padding(.top, 28)
            Text("The broadcast fades out and pauses.")
                .font(.subheadline)
                .foregroundStyle(Theme.cream.opacity(0.65))

            LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 12), count: 3), spacing: 12) {
                ForEach(options, id: \.self) { minutes in
                    Button {
                        player.setSleepTimer(minutes: minutes)
                        dismiss()
                    } label: {
                        VStack(spacing: 0) {
                            Text("\(minutes)").font(Theme.title(24))
                            Text("min").font(.caption)
                        }
                        .frame(maxWidth: .infinity, minHeight: 64)
                        .background(Theme.panel, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                        .foregroundStyle(Theme.cream)
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("\(minutes) minutes")
                }
            }

            if player.sleepTimerEnd != nil {
                Button {
                    player.cancelSleepTimer()
                    dismiss()
                } label: {
                    Text("Turn Off Timer")
                        .font(Theme.body(17, weight: .bold))
                        .frame(maxWidth: .infinity, minHeight: 52)
                        .background(Theme.brick, in: Capsule())
                        .foregroundStyle(Theme.cream)
                }
                .buttonStyle(.plain)
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 24)
    }
}

/// System AirPlay / output picker.
private struct RoutePicker: UIViewRepresentable {
    func makeUIView(context: Context) -> AVRoutePickerView {
        let view = AVRoutePickerView()
        view.tintColor = UIColor(Theme.cream)
        view.activeTintColor = UIColor(Theme.gold)
        view.prioritizesVideoDevices = false
        return view
    }

    func updateUIView(_ uiView: AVRoutePickerView, context: Context) {}
}
