import XCTest

/// Smoke test of the listening flow, run against the built-in sample episodes.
final class PlaybackUITests: XCTestCase {
    func testListenSkipAndSleepTimer() throws {
        let app = XCUIApplication()
        app.launch()

        let listen = app.buttons["Listen"]
        XCTAssertTrue(listen.waitForExistence(timeout: 10))
        snapshot("1-calendar")
        listen.tap()

        // Now Playing opens and playback starts.
        let playPause = app.buttons["nowPlaying.playPause"]
        XCTAssertTrue(playPause.waitForExistence(timeout: 10))
        expectLabel("Pause", on: playPause)
        let position = app.descendants(matching: .any)["nowPlaying.scrubber"]
        XCTAssertTrue(position.waitForExistence(timeout: 5))

        // The remaining-time label reads "-m:ss"; with elapsed time it gives the length.
        sleep(1)
        let remaining = app.staticTexts.matching(NSPredicate(format: "label BEGINSWITH '-'")).firstMatch.label
        let duration = Double(seconds(position.value) + seconds(String(remaining.dropFirst())))
        XCTAssertGreaterThan(duration, 45)

        // Start from a known spot: playback resumes wherever the last run left off.
        position.coordinate(withNormalizedOffset: CGVector(dx: 0.1, dy: 0.5)).tap()
        sleep(1)
        let start = seconds(position.value)

        app.buttons["Skip ahead 30 seconds"].tap()
        sleep(2)
        let skipped = seconds(position.value)
        XCTAssertGreaterThanOrEqual(skipped, start + 30)
        snapshot("2-now-playing")

        app.buttons["Rewind 30 seconds"].tap()
        sleep(2)
        XCTAssertLessThan(seconds(position.value), skipped)

        // Scrub forward, then back, by dragging. Playback must jump and keep going.
        for target in [0.7, 0.2] {
            let from = Double(seconds(position.value)) / duration
            position.coordinate(withNormalizedOffset: CGVector(dx: from, dy: 0.5))
                .press(forDuration: 0.1, thenDragTo: position.coordinate(withNormalizedOffset: CGVector(dx: target, dy: 0.5)))
            sleep(1)
            let landed = seconds(position.value)
            XCTAssertEqual(Double(landed), target * duration, accuracy: 0.06 * duration)
            sleep(3)
            XCTAssertGreaterThan(seconds(position.value), landed, "playback should continue after scrubbing")
        }

        app.buttons["Sleep timer"].tap()
        app.buttons["5 minutes"].tap()
        XCTAssertTrue(app.buttons["Sleep timer on"].waitForExistence(timeout: 5))
        snapshot("3-sleep-timer-on")

        app.buttons["Sleep timer on"].tap()
        XCTAssertTrue(app.buttons["Turn Off Timer"].waitForExistence(timeout: 5))
        snapshot("4-sleep-timer-sheet")
        app.buttons["Turn Off Timer"].tap()
        XCTAssertTrue(app.buttons["Sleep timer"].waitForExistence(timeout: 5))

        playPause.tap()
        expectLabel("Play", on: playPause)
    }

    private func expectLabel(_ label: String, on element: XCUIElement) {
        let matches = expectation(for: NSPredicate(format: "label == %@", label), evaluatedWith: element)
        wait(for: [matches], timeout: 10)
    }

    /// "0:32" -> 32
    private func seconds(_ value: Any?) -> Int {
        let parts = (value as? String ?? "").split(separator: ":").compactMap { Int($0) }
        return parts.reduce(0) { $0 * 60 + $1 }
    }

    private func snapshot(_ name: String) {
        let attachment = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        attachment.name = name
        attachment.lifetime = .keepAlways
        add(attachment)
        if let dir = ProcessInfo.processInfo.environment["SNAPSHOT_DIR"] {
            try? XCUIScreen.main.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: dir).appendingPathComponent("\(name).png"))
        }
    }
}
