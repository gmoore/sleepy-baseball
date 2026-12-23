import Foundation
import Observation

@MainActor
@Observable
final class ScheduleStore {
    private(set) var episodes: [Episode] = []
    private(set) var isLoading = false
    private(set) var hasLoaded = false
    /// Set when the last refresh failed. Episodes from the previous good load stay visible.
    private(set) var loadError: String?
    /// Drives which episodes count as released. Refreshed periodically by the root view.
    var now = Date()

    let isSample = AppConfig.scheduleURL == nil

    @ObservationIgnored private var byDay: [DayKey: Episode] = [:]
    @ObservationIgnored private let session: URLSession

    init(session: URLSession = .shared) {
        self.session = session
        if let data = try? Data(contentsOf: Self.cacheFile), let schedule = try? Schedule.decode(data) {
            apply(schedule.episodes)
        }
    }

    var released: [Episode] { episodes.filter { $0.isReleased(at: now) } }

    /// The episode scheduled for a day, released or not.
    func episode(on day: DayKey) -> Episode? {
        _ = episodes // register observation
        return byDay[day]
    }

    func load() async {
        guard !isLoading else { return }
        isLoading = true
        defer {
            isLoading = false
            hasLoaded = true
            now = Date()
        }

        guard let url = AppConfig.scheduleURL else {
            apply(SampleData.episodes())
            return
        }
        do {
            let (data, response) = try await session.data(from: url)
            if let http = response as? HTTPURLResponse, http.statusCode != 200 {
                throw URLError(.badServerResponse)
            }
            let schedule = try Schedule.decode(data)
            apply(schedule.episodes)
            loadError = nil
            try? data.write(to: Self.cacheFile, options: .atomic)
        } catch is CancellationError {
        } catch let error as URLError where error.code == .cancelled {
        } catch is DecodingError {
            loadError = "The schedule couldn't be read. Try updating the app."
        } catch {
            loadError = "Couldn't reach the ballpark. Check your connection."
        }
    }

    private func apply(_ list: [Episode]) {
        episodes = list.sorted { $0.day < $1.day }
        byDay = Dictionary(episodes.map { ($0.day, $0) }, uniquingKeysWith: { _, last in last })
    }

    private static var cacheFile: URL {
        URL.cachesDirectory.appending(path: "schedule.json")
    }
}

/// Stand-in episodes used until AppConfig.scheduleURL is set.
enum SampleData {
    static func episodes(now: Date = Date()) -> [Episode] {
        guard let audio = Bundle.main.url(forResource: "sample-episode", withExtension: "mp3") else { return [] }
        let calendar = Calendar(identifier: .gregorian)
        let names = ["Tuesday Night Millers", "Foundrymen at Home", "Rain Delay Special", "Sunday Doubleheader",
                     "Extra Innings", "A Pitchers' Duel", "The Ninth Inning"]
        // Past week (skipping one night), plus one that releases in a few hours.
        var result: [Episode] = [8, 7, 6, 5, 3, 2, 1].enumerated().compactMap { index, daysAgo in
            guard let date = calendar.date(byAdding: .day, value: -daysAgo, to: now) else { return nil }
            return Episode(id: "sample-\(daysAgo)", day: DayKey(date: date, calendar: calendar), releaseAt: date,
                           name: names[index % names.count], url: audio, durationSec: 61.5)
        }
        result.append(Episode(id: "sample-upcoming", day: DayKey(date: now, calendar: calendar),
                              releaseAt: now.addingTimeInterval(3 * 3600), name: "Tonight's Game",
                              url: audio, durationSec: 61.5))
        return result
    }
}
