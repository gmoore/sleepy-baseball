import SwiftUI

/// Episode image, or a placeholder when the episode has none (or it fails to load).
struct EpisodeArtwork: View {
    var url: URL?
    var cornerRadius: CGFloat = 20

    @State private var image: UIImage?

    var body: some View {
        GeometryReader { geo in
            let side = min(geo.size.width, geo.size.height)
            ZStack {
                placeholder(side: side)
                if let image {
                    Image(uiImage: image)
                        .resizable()
                        .scaledToFill()
                        .frame(width: side, height: side)
                        .transition(.opacity)
                }
            }
            .frame(width: side, height: side)
            .clipShape(RoundedRectangle(cornerRadius: cornerRadius, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                    .strokeBorder(Theme.gold.opacity(0.6), lineWidth: max(side / 120, 1))
            )
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .aspectRatio(1, contentMode: .fit)
        .task(id: url) {
            guard let url else {
                image = nil
                return
            }
            if let cached = ArtworkCache.shared.cachedImage(for: url) {
                image = cached
                return
            }
            image = nil
            let loaded = await ArtworkCache.shared.image(for: url)
            guard !Task.isCancelled else { return }
            withAnimation(.easeIn(duration: 0.25)) { image = loaded }
        }
        .accessibilityHidden(true)
    }

    private func placeholder(side: CGFloat) -> some View {
        ZStack {
            LinearGradient(colors: [Theme.brown, Theme.brown.opacity(0.75)], startPoint: .top, endPoint: .bottom)
            Image(systemName: "baseball.fill")
                .font(.system(size: side * 0.42))
                .foregroundStyle(Theme.cream.opacity(0.9))
        }
    }
}
