import SwiftUI

private struct MonthKey: Hashable, Comparable {
    let year: Int
    let month: Int

    init(year: Int, month: Int) {
        self.year = year
        self.month = month
    }

    init(_ day: DayKey) { self.init(year: day.year, month: day.month) }

    func adding(_ months: Int) -> MonthKey {
        let index = year * 12 + (month - 1) + months
        return MonthKey(year: index / 12, month: index % 12 + 1)
    }

    static func < (a: MonthKey, b: MonthKey) -> Bool { (a.year, a.month) < (b.year, b.month) }
}

/// Month grid plus the details of the selected day.
struct CalendarView: View {
    var onPlay: (Episode) -> Void

    @Environment(ScheduleStore.self) private var store
    @Environment(AudioPlayer.self) private var player
    // Until the user picks something, follow the newest released episode.
    @State private var pickedDay: DayKey?
    @State private var pickedMonth: MonthKey?

    private var calendar: Calendar {
        var calendar = Calendar(identifier: .gregorian)
        calendar.locale = .current
        calendar.firstWeekday = Calendar.current.firstWeekday
        return calendar
    }

    private var today: DayKey { DayKey(date: store.now, calendar: calendar) }
    private var selectedDay: DayKey { pickedDay ?? store.released.last?.day ?? today }
    private var month: MonthKey { pickedMonth ?? MonthKey(selectedDay) }
    private var firstMonth: MonthKey { min(MonthKey(store.released.first?.day ?? today), MonthKey(today)) }
    private var lastMonth: MonthKey { max(MonthKey(store.released.last?.day ?? today), MonthKey(today)) }

    var body: some View {
        VStack(spacing: 20) {
            VStack(spacing: 14) {
                monthHeader
                weekdayRow
                dayGrid
            }
            .padding(16)
            .background(Theme.panel, in: RoundedRectangle(cornerRadius: 20, style: .continuous))

            if let error = store.loadError {
                errorBanner(error)
            }
            DayDetail(day: selectedDay, calendar: calendar, onPlay: onPlay)
        }
    }

    // MARK: - Month

    private var monthHeader: some View {
        HStack {
            monthButton("chevron.left", label: "Previous month", enabled: month > firstMonth) {
                pickedMonth = month.adding(-1)
            }
            Spacer()
            Text(monthTitle)
                .font(Theme.title(20))
                .foregroundStyle(Theme.cream)
            Spacer()
            monthButton("chevron.right", label: "Next month", enabled: month < lastMonth) {
                pickedMonth = month.adding(1)
            }
        }
    }

    private func monthButton(_ symbol: String, label: String, enabled: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: symbol)
                .font(.system(size: 17, weight: .semibold))
                .frame(width: 44, height: 44)
                .contentShape(Rectangle())
        }
        .foregroundStyle(Theme.gold)
        .opacity(enabled ? 1 : 0.25)
        .disabled(!enabled)
        .accessibilityLabel(label)
    }

    private var monthTitle: String {
        guard let date = DayKey(year: month.year, month: month.month, day: 1).date(in: calendar) else { return "" }
        return date.formatted(.dateTime.month(.wide).year())
    }

    private var weekdayRow: some View {
        let symbols = calendar.veryShortStandaloneWeekdaySymbols
        let shift = calendar.firstWeekday - 1
        let ordered = Array(symbols[shift...] + symbols[..<shift])
        return HStack(spacing: 0) {
            ForEach(Array(ordered.enumerated()), id: \.offset) { _, symbol in
                Text(symbol)
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(Theme.cream.opacity(0.55))
                    .frame(maxWidth: .infinity)
            }
        }
        .accessibilityHidden(true)
    }

    private var dayGrid: some View {
        let first = DayKey(year: month.year, month: month.month, day: 1)
        let firstDate = first.date(in: calendar) ?? Date()
        let dayCount = calendar.range(of: .day, in: .month, for: firstDate)?.count ?? 30
        let leading = (calendar.component(.weekday, from: firstDate) - calendar.firstWeekday + 7) % 7
        let columns = Array(repeating: GridItem(.flexible(), spacing: 0), count: 7)

        return LazyVGrid(columns: columns, spacing: 6) {
            // One ForEach so every cell has a unique id: values below 1 are the
            // blank cells before the first of the month.
            ForEach((1 - leading)...dayCount, id: \.self) { number in
                if number < 1 {
                    Color.clear.frame(height: 44)
                } else {
                    dayCell(DayKey(year: month.year, month: month.month, day: number))
                }
            }
        }
    }

    private func dayCell(_ day: DayKey) -> some View {
        let hasEpisode = store.episode(on: day)?.isReleased(at: store.now) == true
        let isSelected = day == selectedDay
        let isFuture = day > today && !hasEpisode

        return Button {
            pickedDay = day
            pickedMonth = MonthKey(day)
        } label: {
            ZStack {
                if isSelected {
                    Circle().fill(Theme.gold)
                } else if hasEpisode {
                    Circle().fill(Theme.brown)
                }
                if day == today && !isSelected {
                    Circle().strokeBorder(Theme.gold, lineWidth: 1.5)
                }
                Text("\(day.day)")
                    .font(Theme.body(17, weight: hasEpisode || isSelected ? .bold : .regular))
                    .foregroundStyle(isSelected ? Theme.green : Theme.cream.opacity(hasEpisode ? 1 : (isFuture ? 0.25 : 0.6)))
            }
            .frame(width: 40, height: 40)
            .frame(maxWidth: .infinity, minHeight: 44)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(isFuture)
        .accessibilityLabel(accessibilityLabel(for: day, hasEpisode: hasEpisode))
        .accessibilityAddTraits(isSelected ? .isSelected : [])
    }

    private func accessibilityLabel(for day: DayKey, hasEpisode: Bool) -> String {
        let text = day.date(in: calendar)?.formatted(.dateTime.weekday(.wide).month(.wide).day()) ?? "\(day.day)"
        return hasEpisode ? "\(text), game available" : text
    }

    private func errorBanner(_ message: String) -> some View {
        HStack(spacing: 10) {
            Image(systemName: "wifi.exclamationmark")
            Text(message)
                .font(.subheadline)
                .frame(maxWidth: .infinity, alignment: .leading)
            Button("Retry") { Task { await store.load() } }
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(Theme.gold)
        }
        .foregroundStyle(Theme.cream)
        .padding(14)
        .background(Theme.brick.opacity(0.55), in: RoundedRectangle(cornerRadius: 14, style: .continuous))
    }
}

/// What's on for the selected day: a playable episode, an upcoming one, or nothing.
private struct DayDetail: View {
    let day: DayKey
    let calendar: Calendar
    var onPlay: (Episode) -> Void

    @Environment(ScheduleStore.self) private var store
    @Environment(AudioPlayer.self) private var player

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(dateTitle.uppercased())
                .font(.caption.weight(.semibold))
                .kerning(1.2)
                .foregroundStyle(Theme.gold)

            if let episode = store.episode(on: day) {
                if episode.isReleased(at: store.now) {
                    released(episode)
                } else {
                    message("First pitch \(firstPitch(episode.releaseAt))", symbol: "clock")
                }
            } else if !store.hasLoaded && store.episodes.isEmpty {
                ProgressView()
                    .tint(Theme.cream)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 12)
            } else {
                message("No game on the radio this day.", symbol: "moon.zzz")
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(18)
        .background(Theme.panel, in: RoundedRectangle(cornerRadius: 20, style: .continuous))
    }

    private func released(_ episode: Episode) -> some View {
        let isCurrent = player.episode?.id == episode.id
        return VStack(alignment: .leading, spacing: 16) {
            HStack(spacing: 14) {
                EpisodeArtwork(url: episode.artworkURL, cornerRadius: 12)
                    .frame(width: 72, height: 72)
                VStack(alignment: .leading, spacing: 4) {
                    Text(episode.name)
                        .font(Theme.title(22))
                        .foregroundStyle(Theme.cream)
                        .fixedSize(horizontal: false, vertical: true)
                    Text(Format.length(episode.durationSec))
                        .font(.subheadline)
                        .foregroundStyle(Theme.cream.opacity(0.65))
                }
            }
            Button {
                onPlay(episode)
            } label: {
                Label(isCurrent ? "Now Playing" : "Listen",
                      systemImage: isCurrent ? "waveform" : "play.fill")
                    .font(Theme.body(18, weight: .bold))
                    .frame(maxWidth: .infinity, minHeight: 52)
                    .background(Theme.gold, in: Capsule())
                    .foregroundStyle(Theme.green)
            }
            .buttonStyle(.plain)
        }
    }

    private func message(_ text: String, symbol: String) -> some View {
        Label(text, systemImage: symbol)
            .font(Theme.body(17))
            .foregroundStyle(Theme.cream.opacity(0.8))
            .padding(.vertical, 6)
    }

    private var dateTitle: String {
        day.date(in: calendar)?.formatted(.dateTime.weekday(.wide).month(.wide).day()) ?? ""
    }

    private func firstPitch(_ release: Date) -> String {
        let time = release.formatted(date: .omitted, time: .shortened)
        if Calendar.current.isDate(release, inSameDayAs: store.now) { return "at \(time)" }
        return "\(release.formatted(.dateTime.weekday(.wide))) at \(time)"
    }
}
