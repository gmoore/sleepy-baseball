import SwiftUI

enum Theme {
    static let green = Color(hex: 0x244D3C)
    static let gold = Color(hex: 0xD9A441)
    static let cream = Color(hex: 0xF4E8D0)
    static let brown = Color(hex: 0x70402E)
    static let brick = Color(hex: 0xA34235)

    /// A darker shade of the green, for panels that sit on the background.
    static let panel = Color.black.opacity(0.22)

    static func title(_ size: CGFloat) -> Font { .system(size: size, weight: .bold, design: .serif) }
    static func body(_ size: CGFloat, weight: Font.Weight = .regular) -> Font {
        .system(size: size, weight: weight, design: .serif)
    }
}

extension Color {
    init(hex: UInt32) {
        self.init(.sRGB,
                  red: Double((hex >> 16) & 0xFF) / 255,
                  green: Double((hex >> 8) & 0xFF) / 255,
                  blue: Double(hex & 0xFF) / 255)
    }
}

enum Format {
    /// 75 -> "1:15", 3700 -> "1:01:40"
    static func clock(_ seconds: Double) -> String {
        let total = Int(max(seconds, 0).rounded(.down))
        let (h, m, s) = (total / 3600, (total % 3600) / 60, total % 60)
        return h > 0 ? String(format: "%d:%02d:%02d", h, m, s) : String(format: "%d:%02d", m, s)
    }

    /// "6 min", "1 hr 12 min"
    static func length(_ seconds: Double) -> String {
        let minutes = max(Int((seconds / 60).rounded()), 1)
        if minutes < 60 { return "\(minutes) min" }
        return minutes % 60 == 0 ? "\(minutes / 60) hr" : "\(minutes / 60) hr \(minutes % 60) min"
    }
}
