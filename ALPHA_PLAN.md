# Sleepy Baseball — Alpha

## 0. Context & Decisions So Far

**What exists today:** a Python pipeline (`elevenlabs/`) that turns play-by-play + game state into a two-announcer 1949-style radio script (OpenAI), voices it (ElevenLabs Text-to-Dialogue), and mixes in sound effects. Output per game directory is one or more `broadcast_N_mixed.mp3` segments plus `broadcast_N.txt` scripts and cue files. The pipeline is new and will change.

## 1. Alpha release

I'd like to pilot this with a tiny handful of friendly users to make sure it works before investing too much time in it. We will call this the Alpha release. 

Therefore, much of the plan in PLAN.md will be pushed off to later phases: Beta, GA, and so on.

Here is what I want in an Alpha release

### Server-side

#### Releasing episodes

* Episodes will be hosted on S3/cloud-front
* To push a new episode, I will invoke a python script to push the episode to S3. 
** Arguments to the Python script should be: relative path to the mp3 file to push, an episode name (for example "Tuesday Night Millers"), 
** The script should use the [sleepy-baseball] profile in ~/.aws/credentials. The current sleepy-baseball credentials are out of date and will not work. That is okay.
** Push the mp3 file to S3
** Read and update schedule.json from S3
*** schedule.json should convey which dates have which episodes released. The client apps will use schedule.json to server mp3 on the correct dates

### Client-side

#### This will be an iOS app

We will handle this later. Do not do anything client-related at the moment.

### Your task

* Read this document
* Implement items in the "Server-side" section
* output a lists of tasks for me to do (set up S3 bucket, set up cloudfront, etc...) into a new section at the end of this document

## 2. What was built (server-side)

Everything is in `server/`. See `server/README.md` for full usage.

* `publish_episode.py` with three commands:
  * `publish <mp3> "<name>" <image> --date YYYY-MM-DD [--replace] [--dry-run]`: checks the mp3 with ffprobe and the image type (PNG/JPEG/WebP), uploads them to `episodes/<random-id>.mp3` and `images/<content-hash>.<ext>`, adds the episode (with `image_url`) to `schedule.json`, and clears CloudFront's cached copy of `schedule.json`.
  * `list`: shows the schedule.
  * `remove --date YYYY-MM-DD [--dry-run]`: takes a date off the schedule. The mp3 and image stay in S3.
* Decisions:
  * `--date` is required.
  * A taken date is refused unless `--replace` is passed.
  * The pipeline delivers one finished mp3 per episode.
  * Audio is public (unguessable URLs) for Alpha.
  * Each episode releases at 4:00 PM ET on its date. This is stored as `release_at` in `schedule.json`.
* Settings (bucket, CloudFront domain, distribution ID, profile, release time) live in `server/config.json`. Copy it from `config.example.json`.
* `schedule.json` uses conditional writes, so if it changes mid-run the script stops instead of overwriting it.
* Episodes published before images were supported have `"image_url": null`. The app should show a fallback image for them.
* Tests: `server/tests/` (22 tests, using a fake S3; no AWS needed).

## 3. Tasks for you

### AWS setup

1. **S3 bucket**
   1. Create a bucket (e.g. `sleepy-baseball-episodes`) in `us-east-1`.
   2. Leave **Block all public access ON**. CloudFront reads it privately.
   3. Default encryption (SSE-S3) is fine.
2. **CloudFront distribution**
   1. Create one with the bucket as origin, using **Origin Access Control (OAC)**. When the console asks, let it update the bucket policy (or copy the policy it gives you into the bucket's permissions).
   2. Viewer protocol policy: **Redirect HTTP to HTTPS**. Allowed methods: **GET, HEAD**.
   3. Cache policy: **CachingOptimized**. It honors the `Cache-Control` headers the script sets: mp3s are cached for a year, `schedule.json` for 60 seconds.
   4. Price class: **North America and Europe only**. It's the cheapest, and fine for a handful of testers.
   5. Note the **distribution ID** (e.g. `E1234567890ABC`) and **domain** (e.g. `d1234abcd.cloudfront.net`).
3. **Publishing credentials** (fixes the outdated `[sleepy-baseball]` profile)
   1. Create an IAM user (e.g. `sleepy-baseball-publisher`) with only this policy. Replace `BUCKET`, `ACCOUNT_ID` and `DISTRIBUTION_ID`:
      ```json
      {
        "Version": "2012-10-17",
        "Statement": [
          { "Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject"], "Resource": "arn:aws:s3:::BUCKET/*" },
          { "Effect": "Allow", "Action": "s3:ListBucket", "Resource": "arn:aws:s3:::BUCKET" },
          { "Effect": "Allow", "Action": "cloudfront:CreateInvalidation",
            "Resource": "arn:aws:cloudfront::ACCOUNT_ID:distribution/DISTRIBUTION_ID" }
        ]
      }
      ```
      `s3:ListBucket` matters: without it, S3 answers "access denied" instead of "not found" for a missing `schedule.json`, and the first publish fails.
   2. Create an access key for that user and replace the `[sleepy-baseball]` entry in `~/.aws/credentials` with it.
4. **Billing alert:** in AWS Budgets, create a monthly cost budget (e.g. $10) with an email alert.
5. **Optional custom domain** (e.g. `play.sleepybaseball.app`):
   1. Request a certificate in ACM in **us-east-1**.
   2. Add the domain as an alternate domain name on the distribution.
   3. Point a DNS record at it.
   4. Set `cloudfront_domain` in `config.json` to the custom domain. Worth doing before the app ships, because the episode URLs stored in `schedule.json` include the domain.

### First run

6. Set up the script. The `sleepy-baseball` conda env already has Python 3.12 and the requirements installed:
   ```
   conda activate sleepy-baseball
   cd server
   cp config.example.json config.json   # fill in bucket, cloudfront_domain, distribution_id
   ```
7. Try a dry run, then a real publish, then check both URLs:
   ```
   python publish_episode.py publish ../elevenlabs/games/20261201/broadcast_0_mixed.mp3 "Test Game" images/wfwa.png --date 2026-12-20 --dry-run
   python publish_episode.py publish ../elevenlabs/games/20261201/broadcast_0_mixed.mp3 "Test Game" images/wfwa.png --date 2026-12-20
   curl https://<cloudfront_domain>/schedule.json
   curl -I <episode url from the output>      # expect 200, Content-Type: audio/mpeg
   python publish_episode.py remove --date 2026-12-20
   ```
8. Check the S3 bucket's own URL (`https://BUCKET.s3.amazonaws.com/schedule.json`) returns **AccessDenied**. That confirms files are only reachable through CloudFront.

### Before testers can listen

9. **Pipeline:** make it output one finished mp3 per episode. Some game folders currently have several `broadcast_N_mixed.mp3` segments.
10. **Keep a few nights scheduled ahead.** Run `list` to spot empty nights. There's no automatic alert in Alpha.
11. **Apple Developer Program** membership ($99/yr). It's required for TestFlight, which is how friends will install the iOS app.
12. **Feedback channel:** decide how testers report problems and what you want to learn. For example, did it help them sleep, how long did they listen, and was the volume OK?