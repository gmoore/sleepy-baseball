import SwiftUI

@main
struct SleepyBaseballApp: App {
    @State private var store = ScheduleStore()
    @State private var player = AudioPlayer()

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(store)
                .environment(player)
                .preferredColorScheme(.dark)
                .tint(Theme.gold)
        }
    }
}
