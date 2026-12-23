import Foundation

enum AppConfig {
    /// Where the app fetches schedule.json (see server/README.md).
    ///
    /// Set this once the CloudFront distribution exists, e.g.
    /// `URL(string: "https://d1234abcd.cloudfront.net/schedule.json")`.
    /// While it is nil the app shows built-in sample episodes instead.
    static let scheduleURL: URL? = URL(string: "https://episodes-dev.sleepybaseball.com/schedule.json")
}
