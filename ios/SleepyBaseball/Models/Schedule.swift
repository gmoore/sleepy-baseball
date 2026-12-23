import Foundation

/// A calendar day as written in schedule.json ("2026-12-15"). It is a label for
/// the episode, not a moment in time, so it carries no time zone.
struct DayKey: Hashable, Comparable {
    let year: Int
    let month: Int
    let day: Int

    init(year: Int, month: Int, day: Int) {
        self.year = year
        self.month = month
        self.day = day
    }

    init?(string: String) {
        let parts = string.split(separator: "-").compactMap { Int($0) }
        guard parts.count == 3, (1...12).contains(parts[1]), (1...31).contains(parts[2]) else { return nil }
        self.init(year: parts[0], month: parts[1], day: parts[2])
    }

    init(date: Date, calendar: Calendar) {
        let c = calendar.dateComponents([.year, .month, .day], from: date)
        self.init(year: c.year ?? 0, month: c.month ?? 1, day: c.day ?? 1)
    }

    func date(in calendar: Calendar) -> Date? {
        calendar.date(from: DateComponents(year: year, month: month, day: day, hour: 12))
    }

    static func < (a: DayKey, b: DayKey) -> Bool {
        (a.year, a.month, a.day) < (b.year, b.month, b.day)
    }
}

struct Episode: Identifiable, Equatable, Decodable {
    let id: String
    let day: DayKey
    let releaseAt: Date
    let name: String
    let url: URL
    let durationSec: Double
    let bytes: Int?

    /// Episode image (`image_url`). Nil when none was published with the episode;
    /// EpisodeArtwork then shows the placeholder.
    let artworkURL: URL?

    func isReleased(at now: Date) -> Bool { releaseAt <= now }

    init(id: String, day: DayKey, releaseAt: Date, name: String, url: URL, durationSec: Double, bytes: Int? = nil,
         artworkURL: URL? = nil) {
        self.id = id
        self.day = day
        self.releaseAt = releaseAt
        self.name = name
        self.url = url
        self.durationSec = durationSec
        self.bytes = bytes
        self.artworkURL = artworkURL
    }

    private enum CodingKeys: String, CodingKey {
        case id, date, name, url, bytes
        case releaseAt = "release_at"
        case durationSec = "duration_sec"
        case imageURL = "image_url"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        name = try c.decode(String.self, forKey: .name)
        url = try c.decode(URL.self, forKey: .url)
        durationSec = try c.decode(Double.self, forKey: .durationSec)
        bytes = try c.decodeIfPresent(Int.self, forKey: .bytes)
        // Missing, null or unusable all mean "no image"; never drop the episode over it.
        let image = (try? c.decodeIfPresent(String.self, forKey: .imageURL)) ?? nil
        artworkURL = image.flatMap(URL.init(string:))

        let dateString = try c.decode(String.self, forKey: .date)
        guard let day = DayKey(string: dateString) else {
            throw DecodingError.dataCorruptedError(forKey: .date, in: c, debugDescription: "Expected YYYY-MM-DD")
        }
        self.day = day

        let releaseString = try c.decode(String.self, forKey: .releaseAt)
        guard let releaseAt = Timestamp.parse(releaseString) else {
            throw DecodingError.dataCorruptedError(forKey: .releaseAt, in: c, debugDescription: "Expected ISO 8601 timestamp")
        }
        self.releaseAt = releaseAt
    }
}

struct Schedule: Decodable {
    let version: Int
    let episodes: [Episode]

    private enum CodingKeys: String, CodingKey { case version, episodes }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        version = try c.decode(Int.self, forKey: .version)
        // One entry this build can't read shouldn't hide every other episode.
        episodes = try c.decode([Lenient<Episode>].self, forKey: .episodes).compactMap(\.value)
    }

    static func decode(_ data: Data) throws -> Schedule {
        try JSONDecoder().decode(Schedule.self, from: data)
    }
}

private struct Lenient<T: Decodable>: Decodable {
    let value: T?
    init(from decoder: Decoder) throws { value = try? T(from: decoder) }
}

enum Timestamp {
    static func parse(_ string: String) -> Date? {
        let plain = ISO8601DateFormatter()
        plain.formatOptions = [.withInternetDateTime]
        if let date = plain.date(from: string) { return date }
        let fractional = ISO8601DateFormatter()
        fractional.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return fractional.date(from: string)
    }
}
