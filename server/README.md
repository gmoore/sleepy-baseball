# Sleepy Baseball — episode publishing (Alpha)

`publish_episode.py` uploads an episode mp3 and its artwork to S3 and records them in `schedule.json`,
which the iOS app reads through CloudFront.

## Setup

Uses the `sleepy-baseball` conda environment (Python 3.12):

```
conda activate sleepy-baseball
cd server
pip install -r requirements-dev.txt              # boto3 + test tools (requirements.txt alone is enough to publish)
cp config.example.json config.json               # then fill in your bucket / CloudFront values
```

To recreate the environment from scratch: `conda create -n sleepy-baseball python=3.12`.

Credentials come from the `[sleepy-baseball]` profile in `~/.aws/credentials`
(change `aws_profile` in `config.json` to use another one).

## Usage

With the conda env active, from `server/`:

```
python publish_episode.py publish ../elevenlabs/games/20261201/broadcast_0_mixed.mp3 "Tuesday Night Millers" images/wfwa.png --date 2026-12-15
python publish_episode.py publish episode.mp3 "Better Version" images/wfwa.png --date 2026-12-15 --replace
python publish_episode.py list
python publish_episode.py remove --date 2026-12-15
```

- `--date` is required. Episodes release at `release_time` in `release_timezone` (default 4:00 PM ET) on that date.
- A date that already has an episode is refused unless you pass `--replace`.
- `--dry-run` (publish/remove) shows what would happen without changing anything.
- The image must be a PNG, JPEG, or WebP (checked by file contents, not extension). It's stored under
  `images/<content-hash>.<ext>`, so reusing the same artwork for many episodes uploads and caches it only once.
  Images over 2 MB get a warning.
- Replaced or removed mp3s and images are left in S3. Only `schedule.json` changes.
- `ffprobe` (from ffmpeg) must be installed. It checks the file is an mp3 and reads its duration.

## schedule.json

```json
{
  "version": 1,
  "updated_at": "2026-12-13T21:04:11+00:00",
  "episodes": [
    {
      "id": "3f2c...",
      "date": "2026-12-15",
      "release_at": "2026-12-15T16:00:00-05:00",
      "name": "Tuesday Night Millers",
      "url": "https://d1234abcd.cloudfront.net/episodes/3f2c....mp3",
      "duration_sec": 371.2,
      "bytes": 3089132,
      "image_url": "https://d1234abcd.cloudfront.net/images/246cc93b....png"
    }
  ]
}
```

Episodes are sorted by date. `image_url` is `null` for episodes published before images were supported,
so the app needs a fallback image. The app should show an episode only once `release_at` has passed
(compare timestamps; don't do time-zone math on `date`).

## YouTube videos

`make_video.py` turns artwork + broadcast audio into an MP4 for uploading to YouTube by hand:

```
python make_video.py images/wfwa.png ../elevenlabs/games/20261201/broadcast_0_mixed.mp3 videos/episode.mp4
```

- The image is scaled to fit 1920x1080 with black bars (a square image gets bars on the sides).
- The video is H.264 at 1 frame per second (the picture never changes, so the file stays small).
  Audio is AAC 192 kbps / 48 kHz, as YouTube recommends.
- Refuses to overwrite an existing file unless you pass `--force`.
- A 3-minute inning takes about 10 seconds and produces a ~5 MB file.

## Tests

```
conda activate sleepy-baseball
python -m pytest
```

The tests use `moto` (a fake S3) and generate a short mp3 with ffmpeg, so they need no AWS account.
