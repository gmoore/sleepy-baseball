import XCTest
@testable import SleepyBaseball

final class ScheduleTests: XCTestCase {
    // The example from server/README.md, plus one entry the app can't read.
    private let json = """
    {
      "version": 1,
      "updated_at": "2026-12-13T21:04:11+00:00",
      "episodes": [
        {
          "id": "3f2c",
          "date": "2026-12-15",
          "release_at": "2026-12-15T16:00:00-05:00",
          "name": "Tuesday Night Millers",
          "url": "https://d1234abcd.cloudfront.net/episodes/3f2c.mp3",
          "duration_sec": 371.2,
          "bytes": 3089132,
          "image_url": "https://d1234abcd.cloudfront.net/images/246c.png"
        },
        {
          "id": "9a1b",
          "date": "2026-12-16",
          "release_at": "2026-12-16T16:00:00-05:00",
          "name": "No Image",
          "url": "https://d1234abcd.cloudfront.net/episodes/9a1b.mp3",
          "duration_sec": 100,
          "bytes": 1,
          "image_url": null
        },
        { "id": "broken", "date": "not-a-date" }
      ]
    }
    """

    func testDecodesServerFormatAndSkipsUnreadableEntries() throws {
        let schedule = try Schedule.decode(Data(json.utf8))
        XCTAssertEqual(schedule.version, 1)
        XCTAssertEqual(schedule.episodes.count, 2)

        let episode = try XCTUnwrap(schedule.episodes.first)
        XCTAssertEqual(episode.day, DayKey(year: 2026, month: 12, day: 15))
        XCTAssertEqual(episode.name, "Tuesday Night Millers")
        XCTAssertEqual(episode.durationSec, 371.2)
        XCTAssertEqual(episode.artworkURL?.absoluteString, "https://d1234abcd.cloudfront.net/images/246c.png")
        XCTAssertNil(schedule.episodes[1].artworkURL, "null image_url means placeholder")
        // 16:00 at -05:00 is 21:00 UTC.
        XCTAssertEqual(episode.releaseAt, Timestamp.parse("2026-12-15T21:00:00Z"))
    }

    func testReleaseComparesInstantsNotDates() throws {
        let episode = try XCTUnwrap(try Schedule.decode(Data(json.utf8)).episodes.first)
        let justBefore = try XCTUnwrap(Timestamp.parse("2026-12-15T20:59:59Z"))
        XCTAssertFalse(episode.isReleased(at: justBefore))
        XCTAssertTrue(episode.isReleased(at: justBefore.addingTimeInterval(1)))
    }

    func testTimestampAcceptsFractionalSeconds() {
        XCTAssertNotNil(Timestamp.parse("2026-12-13T21:04:11.123456+00:00"))
    }

    func testDayKeyOrdering() {
        XCTAssertLessThan(DayKey(year: 2026, month: 11, day: 30), DayKey(year: 2026, month: 12, day: 1))
        XCTAssertNil(DayKey(string: "2026-13-01"))
    }
}
