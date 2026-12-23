import SwiftUI

struct MiniPlayerBar: View {
    var onExpand: () -> Void

    @Environment(AudioPlayer.self) private var player

    var body: some View {
        VStack(spacing: 0) {
            GeometryReader { geo in
                Rectangle()
                    .fill(Theme.gold)
                    .frame(width: geo.size.width * progress)
            }
            .frame(height: 2)
            .background(Theme.cream.opacity(0.15))

            HStack(spacing: 12) {
                Button(action: onExpand) {
                    HStack(spacing: 12) {
                        EpisodeArtwork(url: player.episode?.artworkURL, cornerRadius: 8)
                            .frame(width: 44, height: 44)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(player.episode?.name ?? "")
                                .font(Theme.body(16, weight: .semibold))
                                .foregroundStyle(Theme.cream)
                                .lineLimit(1)
                            Text(subtitle)
                                .font(.caption)
                                .monospacedDigit()
                                .foregroundStyle(player.playbackFailed ? Theme.gold : Theme.cream.opacity(0.65))
                        }
                        Spacer(minLength: 0)
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Open player, \(player.episode?.name ?? "")")

                Button {
                    player.togglePlayPause()
                } label: {
                    Image(systemName: player.isPlaying ? "pause.fill" : "play.fill")
                        .font(.system(size: 22))
                        .frame(width: 48, height: 48)
                        .contentShape(Rectangle())
                }
                .foregroundStyle(Theme.gold)
                .accessibilityLabel(player.isPlaying ? "Pause" : "Play")
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 8)
        }
        .background(Theme.brown.ignoresSafeArea(edges: .bottom))
    }

    private var progress: Double {
        player.duration > 0 ? min(player.currentTime / player.duration, 1) : 0
    }

    private var subtitle: String {
        if player.playbackFailed { return "Couldn't play. Tap play to retry." }
        return "\(Format.clock(player.currentTime)) / \(Format.clock(player.duration))"
    }
}
