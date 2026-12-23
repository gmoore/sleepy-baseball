# Sleepy Baseball — iOS app (Alpha)

SwiftUI app (iOS 17+, iPhone) that reads `schedule.json` (see `../server/README.md`) and plays the
episode for the day picked on a calendar.

## Run

Open `SleepyBaseball.xcodeproj` in Xcode and run the `SleepyBaseball` scheme.

The project file is generated from `project.yml` with [XcodeGen](https://github.com/yonaskolb/XcodeGen).
After adding or removing files, or changing `project.yml`, run `xcodegen generate` in this directory.

## Pointing it at the server

Set `scheduleURL` in `SleepyBaseball/AppConfig.swift`:

```swift
static let scheduleURL: URL? = URL(string: "https://<cloudfront_domain>/schedule.json")
```

While it is `nil`, the app shows built-in sample episodes that all play the bundled
`Resources/sample-episode.mp3`. Delete that file once the real endpoint is in.

## Layout

- `Models/Schedule.swift`: the `schedule.json` format. An episode shows only once `release_at` has passed.
- `Services/ScheduleStore.swift`: fetches the schedule, keeps the last good copy for offline launches.
- `Services/AudioPlayer.swift`: playback, 30-second skips, sleep timer with fade-out, lock screen controls, resume position.
- `Views/`: calendar, mini player, Now Playing, sleep timer sheet.
- `Views/EpisodeArtwork.swift`: the episode image from `image_url`, or a baseball placeholder when it is null
  or fails to load. `Services/ArtworkCache.swift` downloads each image once and also feeds the lock screen.

## Tests

```
xcodebuild -project SleepyBaseball.xcodeproj -scheme SleepyBaseball \
  -destination 'platform=iOS Simulator,name=iPhone 17' test
```

Unit tests cover schedule decoding; one UI test plays a sample episode, skips, and sets the sleep timer.
