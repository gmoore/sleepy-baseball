import AVFoundation
import MediaPlayer
import Observation

@MainActor
@Observable
final class AudioPlayer {
    static let skipInterval: Double = 30
    static let sleepFadeDuration: Double = 20

    private(set) var episode: Episode?
    /// True while playing or trying to (buffering).
    private(set) var isPlaying = false
    private(set) var isBuffering = false
    private(set) var currentTime: Double = 0
    private(set) var duration: Double = 0
    private(set) var playbackFailed = false
    /// When the sleep timer will pause playback, or nil when it's off.
    private(set) var sleepTimerEnd: Date?

    @ObservationIgnored private let player = AVPlayer()
    @ObservationIgnored private var timeObserver: Any?
    @ObservationIgnored private var observations: [NSKeyValueObservation] = []
    @ObservationIgnored private var itemObservation: NSKeyValueObservation?
    @ObservationIgnored private var endObserver: NSObjectProtocol?
    @ObservationIgnored private var sleepTask: Task<Void, Never>?
    @ObservationIgnored private var isSeeking = false
    @ObservationIgnored private var lastSavedTime: Double = 0
    @ObservationIgnored private var lockScreenArtwork: MPMediaItemArtwork?

    init() {
        observations.append(player.observe(\.timeControlStatus, options: [.new]) { [weak self] _, _ in
            Task { @MainActor in self?.statusChanged() }
        })
        let interval = CMTime(seconds: 0.5, preferredTimescale: 600)
        timeObserver = player.addPeriodicTimeObserver(forInterval: interval, queue: .main) { [weak self] time in
            MainActor.assumeIsolated { self?.timeChanged(time.seconds) }
        }
        NotificationCenter.default.addObserver(
            forName: AVAudioSession.interruptionNotification, object: nil, queue: .main
        ) { [weak self] note in
            let type = (note.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt).flatMap(AVAudioSession.InterruptionType.init)
            let options = AVAudioSession.InterruptionOptions(
                rawValue: note.userInfo?[AVAudioSessionInterruptionOptionKey] as? UInt ?? 0)
            guard type == .ended, options.contains(.shouldResume) else { return }
            MainActor.assumeIsolated { self?.resume() }
        }
        configureRemoteCommands()
    }

    // MARK: - Playback

    /// Starts an episode, or toggles play/pause if it's already loaded.
    func play(_ newEpisode: Episode) {
        if newEpisode.id == episode?.id {
            togglePlayPause()
            return
        }
        savePosition()
        episode = newEpisode
        playbackFailed = false
        duration = newEpisode.durationSec
        currentTime = 0
        loadLockScreenArtwork(for: newEpisode)

        let item = AVPlayerItem(url: newEpisode.url)
        itemObservation = item.observe(\.status, options: [.new]) { [weak self] item, _ in
            Task { @MainActor in self?.itemStatusChanged(item) }
        }
        if let endObserver { NotificationCenter.default.removeObserver(endObserver) }
        endObserver = NotificationCenter.default.addObserver(
            forName: AVPlayerItem.didPlayToEndTimeNotification, object: item, queue: .main
        ) { [weak self] _ in
            MainActor.assumeIsolated { self?.didFinish() }
        }
        player.replaceCurrentItem(with: item)

        let saved = UserDefaults.standard.double(forKey: positionKey(newEpisode))
        if saved > 5, saved < newEpisode.durationSec - 10 {
            currentTime = saved
            player.seek(to: CMTime(seconds: saved, preferredTimescale: 600))
        }
        resume()
    }

    func togglePlayPause() {
        if isPlaying { pause() } else { resume() }
    }

    func resume() {
        guard episode != nil else { return }
        if let end = sleepTimerEnd, end <= Date() { cancelSleepTimer() }
        if playbackFailed, let episode {
            // Retry from scratch after an error.
            self.episode = nil
            play(episode)
            return
        }
        let session = AVAudioSession.sharedInstance()
        try? session.setCategory(.playback, mode: .spokenAudio)
        try? session.setActive(true)
        player.play()
    }

    func pause() {
        player.pause()
        savePosition()
    }

    func skip(by seconds: Double) {
        guard episode != nil else { return }
        let base = isSeeking ? currentTime : player.currentTime().seconds
        seek(to: (base.isFinite ? base : currentTime) + seconds)
    }

    func seek(to seconds: Double) {
        guard episode != nil else { return }
        let target = min(max(seconds, 0), max(duration - 1, 0))
        currentTime = target
        isSeeking = true
        player.seek(to: CMTime(seconds: target, preferredTimescale: 600)) { [weak self] _ in
            Task { @MainActor in
                guard let self else { return }
                // Only the latest of several quick seeks should clear the flag.
                if abs(self.currentTime - target) < 0.01 { self.isSeeking = false }
                self.updateNowPlaying()
            }
        }
    }

    // MARK: - Sleep timer

    func setSleepTimer(minutes: Int) {
        cancelSleepTimer()
        sleepTimerEnd = Date().addingTimeInterval(Double(minutes) * 60)
        sleepTask = Task { [weak self] in
            while !Task.isCancelled {
                guard let self, let end = self.sleepTimerEnd else { return }
                let remaining = end.timeIntervalSinceNow
                if remaining <= 0 {
                    self.pause()
                    self.player.volume = 1
                    self.sleepTimerEnd = nil
                    return
                }
                let fade = Self.sleepFadeDuration
                let wait: Double
                if remaining <= fade {
                    self.player.volume = Float(remaining / fade)
                    wait = 0.25
                } else {
                    wait = min(remaining - fade, 1)
                }
                try? await Task.sleep(for: .seconds(wait))
            }
        }
    }

    func cancelSleepTimer() {
        sleepTask?.cancel()
        sleepTask = nil
        sleepTimerEnd = nil
        player.volume = 1
    }

    // MARK: - Player events

    private func statusChanged() {
        isPlaying = player.timeControlStatus != .paused
        isBuffering = player.timeControlStatus == .waitingToPlayAtSpecifiedRate
        updateNowPlaying()
    }

    private func timeChanged(_ seconds: Double) {
        guard !isSeeking, seconds.isFinite, episode != nil else { return }
        currentTime = seconds
        if abs(seconds - lastSavedTime) >= 5 { savePosition() }
    }

    private func itemStatusChanged(_ item: AVPlayerItem) {
        guard item === player.currentItem else { return }
        switch item.status {
        case .readyToPlay:
            let seconds = item.duration.seconds
            if seconds.isFinite, seconds > 0 { duration = seconds }
            updateNowPlaying()
        case .failed:
            playbackFailed = true
            player.pause()
        default:
            break
        }
    }

    private func didFinish() {
        guard let episode else { return }
        UserDefaults.standard.removeObject(forKey: positionKey(episode))
        player.pause()
        player.seek(to: .zero)
        currentTime = 0
        lastSavedTime = 0
        cancelSleepTimer()
        updateNowPlaying()
    }

    // MARK: - Resume position

    private func positionKey(_ episode: Episode) -> String { "position.\(episode.id)" }

    private func savePosition() {
        guard let episode, !playbackFailed else { return }
        lastSavedTime = currentTime
        UserDefaults.standard.set(currentTime, forKey: positionKey(episode))
    }

    // MARK: - Lock screen / Control Center

    private func configureRemoteCommands() {
        let center = MPRemoteCommandCenter.shared()
        center.playCommand.addTarget { [weak self] _ in
            MainActor.assumeIsolated { self?.resume() }
            return .success
        }
        center.pauseCommand.addTarget { [weak self] _ in
            MainActor.assumeIsolated { self?.pause() }
            return .success
        }
        center.togglePlayPauseCommand.addTarget { [weak self] _ in
            MainActor.assumeIsolated { self?.togglePlayPause() }
            return .success
        }
        let interval = NSNumber(value: Self.skipInterval)
        center.skipForwardCommand.preferredIntervals = [interval]
        center.skipForwardCommand.addTarget { [weak self] _ in
            MainActor.assumeIsolated { self?.skip(by: Self.skipInterval) }
            return .success
        }
        center.skipBackwardCommand.preferredIntervals = [interval]
        center.skipBackwardCommand.addTarget { [weak self] _ in
            MainActor.assumeIsolated { self?.skip(by: -Self.skipInterval) }
            return .success
        }
        center.changePlaybackPositionCommand.addTarget { [weak self] event in
            guard let event = event as? MPChangePlaybackPositionCommandEvent else { return .commandFailed }
            MainActor.assumeIsolated { self?.seek(to: event.positionTime) }
            return .success
        }
    }

    private func loadLockScreenArtwork(for episode: Episode) {
        lockScreenArtwork = nil
        guard let url = episode.artworkURL else { return }
        Task { [weak self] in
            guard let image = await ArtworkCache.shared.image(for: url),
                  let self, self.episode?.id == episode.id else { return }
            self.lockScreenArtwork = ArtworkCache.mediaArtwork(image)
            self.updateNowPlaying()
        }
    }

    private func updateNowPlaying() {
        guard let episode else {
            MPNowPlayingInfoCenter.default().nowPlayingInfo = nil
            return
        }
        var info: [String: Any] = [
            MPMediaItemPropertyTitle: episode.name,
            MPMediaItemPropertyArtist: "Sleepy Baseball",
            MPMediaItemPropertyPlaybackDuration: duration,
            MPNowPlayingInfoPropertyElapsedPlaybackTime: currentTime,
            MPNowPlayingInfoPropertyPlaybackRate: player.timeControlStatus == .playing ? 1.0 : 0.0,
        ]
        if let lockScreenArtwork { info[MPMediaItemPropertyArtwork] = lockScreenArtwork }
        MPNowPlayingInfoCenter.default().nowPlayingInfo = info
    }
}
