# Sleepy Baseball — Serving Architecture Plan

## 0. Context & Decisions So Far

**What exists today:** a Python pipeline (`elevenlabs/`) that turns play-by-play + game state into a two-announcer 1949-style radio script (OpenAI), voices it (ElevenLabs Text-to-Dialogue), and mixes in sound effects. Output per game directory is one or more `broadcast_N_mixed.mp3` segments plus `broadcast_N.txt` scripts and cue files. The pipeline is new and will change.

**Requirements gathered:**

| Topic | Decision |
|---|---|
| Content unit | "Some length of baseball": starts as a single inning, may grow to full games. An **episode** is one audio file of any length. |
| Cadence | **One game nightly**, single league. |
| Cloud | AWS. |
| Backend style | **Serverless**, but **relational database** (no DynamoDB as the system of record, to avoid the access-pattern lock-in experienced on a previous project). |
| iOS v1 must-haves | Sleep timer + fade-out, offline downloads, lock screen / CarPlay / AirPlay. |
| Out of scope v1 | Box scores, standings, team pages, continuing-season storylines, in-app transcripts. |
| Release time | **One global release time** for everyone: **4:00 PM ET** (confirmed). |
| Schedule UX | **Tonight's game + a calendar of past games.** No future schedule or season view until continuing seasons arrive. |
| Content QA | **No approval step.** Publishing an episode and scheduling it are one action. |
| Audio | **Mastering and loudness are handled in the pipeline.** The serving side never changes the sound. |
| Platforms | **iOS first; Android and web later.** Entitlements and access control are server-authoritative from day one. |

**Guiding principles**

1. **As few moving parts as possible:** one S3 bucket, one CloudFront distribution, one Lambda function, one Postgres database.
2. **Releases happen by query, not by jobs.** An episode is visible once `release_at <= now()`. Nothing has to run at 4:00 PM for tonight's game to appear, so there's nothing to break.
3. **Publishing is one command on your laptop** (`sb publish`). There's no server-side ingest pipeline.
4. **Audio never touches Lambda or the database.** It streams straight from S3 through CloudFront. The catalog is cached at CloudFront, so the database sees about one catalog query per minute no matter how many people are listening.
5. **No login required to listen.** Accounts exist for sync and purchases, not as a gate.

---

## 1. Architecture

```
 YOUR LAPTOP
   elevenlabs pipeline ──► games/20261203/ ──► sb publish games/20261203 --date 2026-12-03
                                                 1. join segments into one file (ffmpeg, local)
                                                 2. upload audio to S3
                                                 3. register episode via the admin API
                                                              │
 AWS ─────────────────────────────────────────────────────────┼──────────────────────────────
                                                              ▼
   CloudFront  (one domain, e.g. play.sleepybaseball.app)
     ├── /media/*  ──► S3 bucket (private; signed cookie or signed URL required)
     └── /api/*    ──► API Gateway HTTP API ──► ONE Lambda (Python) ──► Aurora Serverless v2
                          GET  /api/catalog          public, cached 60 s       (Postgres,
                          POST /api/attest/register  App Attest                  Data API)
                          POST /api/media-access     returns signed cookies
                          /api/me, progress, ...     Cognito JWT (Phase 2)
                          /api/admin/*               IAM auth (only your AWS credentials)
                          POST /api/appstore/...     App Store notifications (Phase 2)

   EventBridge rule, daily at 4:00 PM ET ──► same Lambda:
                          • push "Tonight's game is ready" (APNs)
                          • email you if tomorrow has no episode

   Cognito user pool (Sign in with Apple, email code)       ← Phase 2
```

### AWS services (that's all of them)

| Service | Used for |
|---|---|
| **S3** | One private bucket for audio (`media/<episode-id>/episode.mp3`). Versioning on. |
| **CloudFront** | One distribution, one domain. Serves audio (with signed cookies) and fronts the API (caches `/api/catalog`). Using one domain also means the API can set the CloudFront signed cookies directly. |
| **API Gateway HTTP API + one Lambda** | All server logic in a single Python function with a small router (FastAPI + Mangum, or similar). One thing to deploy, log, and monitor. Split it up only if it ever gets big. |
| **Aurora Serverless v2 (PostgreSQL)** | Episodes, users, entitlements, progress. Accessed via the **RDS Data API**, so the Lambda needs no VPC, NAT, or connection pooling. |
| **EventBridge (one scheduled rule)** | The daily 4:00 PM job: push notification + "tomorrow is missing" check. |
| **Cognito** | User accounts (Phase 2). |
| **SSM Parameter Store** | Secrets: CloudFront signing key, APNs key, App Store API key. |
| **CDK** | Defines all of the above as one stack, deployed per environment (`dev`, `prod`). |

### Database choice

**Aurora Serverless v2 Postgres:** full SQL (joins, foreign keys, migrations), so it grows into seasons, standings and box scores without a redesign. In `dev`, it auto-pauses to zero. In `prod`, keep a minimum of 0.5 ACU (about $45/mo) to avoid cold starts. DynamoDB isn't used. Aurora DSQL was considered and rejected for now because of its gaps (e.g. no foreign key enforcement).

---

## 2. Content Model

Deliberately small. Add tables when a feature needs them; with Postgres that's a normal migration, not a redesign.

```
team (code, name, short_name, city, ...)        ← loaded from elevenlabs/teams/*.json
episode
   id (random, unguessable), title, description, kind ('inning' | 'game')
   home_team, away_team, venue
   release_at (timestamptz; null = not scheduled), hidden (bool; to pull an episode)
   audio_key, duration_sec, bytes
   chapters (jsonb: [{ "label": "Top 7th", "start_sec": 0 }, ...])
user, entitlement, listening_progress, favorite, device (APNs token), app_attest_key
```

- **One audio file per episode.** `sb` joins the pipeline's segments locally (stream copy, no re-encode) and records the segment boundaries as chapters. Moving to HLS is a later option if full games make files large.
- **Release:** one global time, **4:00 PM ET**. "Tonight's game" = the latest episode with `release_at <= now()` and `hidden = false`. Everyone hears the same game on the same night.
- **Later:** `game` and `season` tables arrive with continuing seasons (and Model B, if chosen).

---

## 3. Server-Side & Admin

### 3.1 Publishing: the `sb` command-line tool

`sb` (short for **S**leepy **B**aseball) is a small Python tool that lives next to the pipeline. It's the entire admin side. There's no admin web app.

```
sb publish elevenlabs/games/20261203 --date 2026-12-03   # release at 4:00 PM ET on that date
sb list                                                  # recent + upcoming episodes, flags empty nights
sb move <episode-id> --date 2026-12-05                   # reschedule
sb pull <episode-id>                                     # hide an episode
sb replace <episode-id> elevenlabs/games/20261203        # upload corrected audio
```

**What `sb publish` does:**
1. Reads the game directory: `broadcast_N_mixed.mp3` files in order, plus `game_state.json` and `teams/*.json` for the title, teams and venue.
2. Joins the segments into one file with ffmpeg (stream copy, so the audio is unchanged) and computes chapter times from the segment lengths.
3. Uploads it to `s3://<bucket>/media/<new-random-id>/episode.mp3`.
4. Calls `POST /api/admin/episodes` with the metadata and release date. It refuses if that night already has an episode (unless `--replace`).

**Auth:** the admin routes use API Gateway's **IAM authorization**, so `sb` signs requests with your normal AWS credentials. No admin accounts or logins are needed.

**Why this is the pipeline contract:** the pipeline only has to produce a game directory that `sb` can read. When the pipeline's output changes, you update `sb`, and nothing in AWS changes.

### 3.2 The API (one Lambda)

| Route | Auth | Purpose |
|---|---|---|
| `GET /api/catalog` | none (cached 60 s at CloudFront) | Tonight's episode, past episodes for the calendar, next release time, and app config (e.g. free-tier settings) |
| `POST /api/attest/register` | Apple attestation | Registers the app's App Attest key (see 3.3) |
| `POST /api/media-access` | App Attest (+ optional JWT / StoreKit transaction) | Returns signed cookies or signed URLs for audio (see 3.3) |
| `GET/PUT /api/progress/{id}`, `/api/favorites` | Cognito JWT | Sync across devices (Phase 2) |
| `POST /api/devices` | none | Register the APNs push token |
| `POST /api/entitlements/sync` | Cognito JWT | Verify a StoreKit purchase with Apple (Phase 2) |
| `POST /api/appstore/notifications` | Apple-signed | Renewals, refunds, expirations (Phase 2) |
| `DELETE /api/me` | Cognito JWT | In-app account deletion (App Store requirement) |
| `/api/admin/*` | IAM | Used only by `sb` |

The **daily 4:00 PM job** is the same Lambda, triggered by an EventBridge rule. It sends the "Tonight's game is ready" push and emails you (via SNS) if there's no episode scheduled for tomorrow.

### 3.3 Protecting the audio

All audio under `/media/*` is private. CloudFront serves it only with a valid **signed cookie** or **signed URL**, and those are only given to genuine installs of the iOS app.

1. **First launch:** the app creates a key with Apple's **App Attest** (`DCAppAttestService`), and Apple certifies it belongs to your genuine app on a real device. The app sends this to `POST /api/attest/register`, and the Lambda verifies it and stores the key. Use an existing App Attest verification library rather than writing the certificate checks yourself.
2. **Before playing or downloading:** the app signs a request to `POST /api/media-access` with that key. The Lambda checks the signature and decides what this install may play:
   - **Full access** (subscribers; every install under Model C): a signed cookie for all of `/media/*`.
   - **Partial access** (Model A free users: tonight's episode only): a signed URL for that one episode.
3. Access lasts about **12 hours**, so a stream never expires in the middle of the night. The app refreshes it when opened.
4. Episode IDs are random and only appear in the catalog after release, so files can't be guessed early.

**Fallback:** devices without App Attest (older devices, the Simulator) get short-lived single-episode URLs with stricter rate limits. In `dev`, a flag skips attestation.

**Accepted risk:** someone with a genuine device could extract their own cookie and download files. Expiry and per-device rate limits keep that small.

**Android and web (later):** Android uses Google's **Play Integrity** in place of App Attest. The web requires sign-in. Everything else stays the same.

### 3.4 Later: pipeline in the cloud

If you ever want generation to run unattended, run the pipeline plus `sb publish` together in a scheduled container (ECS Fargate task). Nothing else changes.

---

## 4. Login & Identity

### Approach: anonymous-first, optional account

1. **No login to listen.** On first launch, users go straight to Tonight's Game. Apple's guidelines discourage forcing registration for non-account-based features, and a sleepy user at 11pm will not make an account.
2. **Sign in when it adds value:** syncing progress and favorites across devices, restoring a subscription on a new device, or managing notifications. Prompt softly, e.g. "Sign in to sync your archive across iPhone and iPad."
3. **Methods** (Cognito User Pool):
   - **Sign in with Apple** (primary). One tap, no password, and it's the expected method on iOS.
   - **Email one-time code** (Cognito passwordless email OTP) as a fallback for people who don't want Apple ID linkage.
   - No Google or Facebook in v1. If you add any third-party login, Sign in with Apple must also be offered, and it already is.
4. **Implementation on iOS:**
   - Use `AuthenticationServices` (`ASAuthorizationAppleIDProvider`) natively to get the Apple identity token, then exchange it with Cognito (Amplify Swift Auth, or a thin custom call to Cognito's federation endpoints). Avoid a web-view login.
   - Store Cognito refresh token in **Keychain**; access token in memory.
5. **Purchases are not tied to login.** StoreKit 2 entitlements live with the Apple ID, so an anonymous user can subscribe and it just works. When the user signs in, the app sets `appAccountToken` (a UUID mapped to the Cognito user) on purchases and calls `/entitlements/sync`, so the server knows the user is premium. Server knowledge is needed for signed cookies, a future web or Android client, and analytics.
6. **Media access without an account:** every `/media-access` request is authenticated by **App Attest** (the app), not by login (the user). For paid content without an account, the app also sends its StoreKit signed transaction (JWS). The server verifies it against Apple and issues full-access cookies. No account needed. See 3.3.
7. **Account deletion:** in Settings, calls `DELETE /me`, revokes the Sign in with Apple token, and deletes user rows (required by App Review).
8. **Android and web later:** Cognito already supports Sign in with Apple and email codes on any platform (web uses the Cognito Hosted UI or the same OAuth flow), and **Sign in with Google** can be added for Android. Because accounts and entitlements live on the server, a user who subscribed on iOS is recognized on Android or the web after signing in. The `entitlement.source` column expands to `'google_play'` (Play Billing + Real-time Developer Notifications) and `'stripe'` (web checkout). Note that Apple's rules on mentioning or linking to cheaper web purchases from inside the iOS app vary by region and change often, so check them before launching web purchases.

---

## 5. Business Models

Below are three models, with a recommendation. All use **StoreKit 2** with server verification as described above. **RevenueCat** is a reasonable shortcut for receipts, paywall A/B tests, and analytics, at a revenue-share cost above about $2.5k MTR. Building on StoreKit 2 plus the App Store Server API directly is also very doable with this backend.

### Model A: Freemium subscription ("Season Ticket")

- **Free:** Tonight's Game only, streaming only. Every past game is paid.
- **Season Ticket ($3.99/mo or $29.99/yr, 7-day free trial):**
  - Full archive / calendar access
  - Offline downloads (auto-download tonight's game on Wi-Fi)
  - Full games when they launch, extended sleep timer options, "Endless" mode (auto-play the next archived game)
  - Possibly: pick-your-team favorite notifications
- **Why it fits:** the content library grows every night, so the value of the archive compounds. Sleep and wellness apps (Calm, Headspace, sleep-story apps) have trained users to pay a subscription for exactly this behavior. Recurring revenue also matches the recurring ElevenLabs and OpenAI generation costs.
- **Architecture impact:** entitlement checks in `/media-access` (subscribers get full-access cookies; free users get a per-episode signed URL for tonight's episode only), paywall screen, App Store Server Notifications for lifecycle.

### Model B: Pay-once "Season Pass" (one purchase per fictional season)

- **Free:** Tonight's Game every night, streaming only. This works as a nightly free sample.
- **Season Pass ($9.99–$14.99, a non-consumable in-app purchase per season, e.g. "1949 Season Pass"):**
  - Every game of that season, past and future, unlocked permanently, including downloads and Endless mode
  - Games from a season you've bought stay yours after the season ends, with no expiring access
  - The next fictional season ("1950") is a new purchase. Offer a discounted **"Season Pass + all past seasons" bundle**, and a **gift a Season Pass** option (good for the holidays and for helping people who can't sleep)
- **Why it fits:** baseball fans already think in seasons, so "buy the 1949 season" makes sense to them right away. It avoids subscription fatigue, and sleep apps get a lot of "I don't want another subscription" reviews. It also works well with a continuing storyline (standings, pennant race), because the pass makes buyers care about the whole season. An offseason between fictional seasons gives the pipeline time for improvements, and a new season launch is an obvious marketing moment.
- **Architecture impact:** add a `season` table (`season_id`, `year`, `starts_on`, `ends_on`, `app_store_product_id`) and `game.season_id`. Entitlements become "owns product X," with no expiry tracking. StoreKit 2 non-consumables restore automatically across devices on the same Apple ID, so an account is even less necessary. Server work comes down to verifying the transaction and handling `REFUND` notifications. `/media-access` checks "does the user own the season this episode belongs to?" and returns per-episode signed URLs for owned seasons.
- **Risks:** revenue comes in lumps around season launches, while generation costs (ElevenLabs/OpenAI) keep running every night. Season length needs careful pricing: a 154-game 1949 schedule is a lot of content for $9.99, but that's fine if per-game costs stay low. Fewer people will buy than with a free trial into a subscription. A launch-week discount can make up for that.

### Model C: Metered free listening ("20 minutes a night")

- **Free:** **20 minutes of listening per day** across any game, tonight's or the archive. Streaming only.
- **Monthly subscription ($3.99/mo, optional 7-day free trial):** unlimited listening and offline downloads.
- **Why it fits:** free users can try the whole product, including the archive, Endless mode, and any game, so the experience sells itself. Twenty minutes is roughly how long it takes many people to fall asleep, so light users really can stay free while loyal users run into the limit. People who hit the limit are the ones who want more, which makes them the best people to show an upgrade offer. Unlike Model A, it doesn't depend on how fast the archive grows, so it works from launch day.
- **How the meter behaves (sleep-friendly rules):**
  - Only **audible playback time** counts, not time paused, buffering, or after the sleep timer stops.
  - When the allowance runs out, **fade out gently** using the sleep-timer fade, never a hard cut. If the meter would run out in the middle of a half-inning, let that half-inning finish (a small grace period). Waking someone with an abrupt stop is the worst possible result for this product.
  - **Reset at a fixed local time in the afternoon** (e.g. 4 PM, or the nightly release time), *not* midnight. A midnight reset would hand out a fresh 20 minutes partway through someone's bedtime and make the rule confusing.
  - The paywall is shown **the next time the app is opened** after the limit is hit, not at the moment of the fade-out, because the listener is probably asleep. A small "Free listening: 12 min left tonight" indicator appears on Tonight and Now Playing, and the Now Playing indicator disappears in Dim mode.
  - The sleep timer picker shows the remaining allowance (e.g. 30 and 45 minute options show "Subscribe" for free users).
- **Architecture impact:**
  - **Metering on the device (recommended).** The app counts listened seconds per "listening day" and stores the count in the **Keychain**, which survives an app reinstall. Use **DeviceCheck** bits to flag a device that has suspicious resets. Most people won't try to get around the meter, and the cost of the few who do is a few MB of audio. Because free users can play any game, `/media-access` gives **every App Attest-verified install full `/media/*` cookies**. The audio stays private to genuine app installs, and the app enforces the 20-minute limit.
  - **Metering on the server (if abuse ever matters).** Free playback would use short-lived per-episode signed URLs issued per listening session by `/media-access`. The server would track minutes per device or account in Postgres, with a `listening_allowance(device_id/user_id, day, seconds_used)` table, and the app would report its listening time every 60 seconds. This is more accurate but adds an API call to the playback path and requires a stable device ID or an account. Defer it.
  - Downloads are gated by subscription status (`Transaction.currentEntitlements`), as in Model A. Downloaded files stop playing if the subscription lapses.
  - Subscription lifecycle is handled through App Store Server Notifications, the same as Model A.
- **Risks:**
  - The limit applies right when the user is trying to sleep, so a badly handled cutoff produces angry reviews. The fade and grace rules above are essential, not optional.
  - Short episodes (a single inning is about 6 minutes) mean 20 minutes is generous today. That's good for growth, but keep the allowance in **remote config** (part of the `/api/catalog` response) so it can be tuned without an app release. Revisit it once full games launch.
  - Bandwidth cost of free users goes up compared with Model A, because they can stream archive games too. This is still small given the 20-minute limit.

### Recommendation

| | A: Season Ticket | B: Season Pass | C: Metered |
|---|---|---|---|
| Free tier | Tonight only | Tonight only | 20 min/day, any game |
| Paid | Subscription | One-time per season | Subscription |
| Free listening per night today (single innings ≈ 6 min) | ~6 min | ~6 min | **20 min** |
| Free users can try the archive / Endless mode? | No | No | **Yes** |
| Revenue shape | Recurring | Bursts at season launches | Recurring |
| Client complexity | Low | Low | Medium (meter + fade rules) |

**Launch with Model C.** Model A (free = tonight only) is now just as workable at launch, and simpler to build because there's no meter. But while episodes are single innings, Model A's free tier is about **6 minutes a night**, which is probably not enough to fall asleep to, and free users never get to try the archive or Endless mode. Model C gives free users about 20 minutes of any game, which is enough to experience the product and still leaves a clear reason to subscribe.

**Revisit when full games launch.** At that point Model A's "tonight's full game free" becomes a generous free tier (2+ hours), while Model C's 20 minutes would cover only a fraction of a game. Model A may then be the better fit, or the two can be combined: tonight's game unlimited, plus 20 metered minutes of the archive. The `/media-access` design supports either without client or infrastructure changes beyond the access rules.

When continuing seasons arrive, adding a `season` table also makes it easy to sell **Model B's Season Pass alongside the subscription** as a hybrid: subscribers get everything, and people who don't want a subscription can buy a season outright.

*(Another option for later is B2B licensing: offering the nightly game feed to sleep/meditation apps, hotels, or airlines' in-flight audio. This would be a separate catalog API key on the same CloudFront/catalog setup.)*

---

## 6. iOS App: Screens & UX

### Design language

- **Dark by default, always.** Deep navy/charcoal, warm off-white type, amber accents (an old radio dial glow). No pure white anywhere, and brightness-safe at 11pm.
- **Big touch targets, minimal decisions.** The core job is "open app → press play → put phone down." That flow should take two taps or fewer.
- **Calm motion only.** Slow fades, no bouncy animations, haptics off by default.
- Typography with vintage character (a serif or slab for titles), but legible.
- Tech: SwiftUI, AVFoundation (`AVPlayer` / `AVQueuePlayer`), `MediaPlayer` (Now Playing + remote commands), StoreKit 2, `AuthenticationServices`, `CarPlay` framework, background `URLSession` for downloads. Minimum iOS 17.

### Information architecture

```
Tab bar:  [ Tonight ]   [ Schedule ]   [ Downloads ]   [ Settings ]
Persistent mini-player above tab bar → expands to full Now Playing
```

### 6.1 Onboarding (first launch only, ≤3 cards, skippable)

1. "Baseball on the radio, 1949. A new game every night." (radio-dial illustration)
2. "Set a sleep timer. We'll fade out gently." (shows the timer)
3. "Get a nudge when tonight's game is ready?" → notification permission. Pick a bedtime-ish time, or "when it's released."
→ Lands on **Tonight**. No account prompt.

### 6.2 Tonight (home)

```
┌──────────────────────────────────┐
│  TONIGHT · Wed, Dec 2            │
│                                  │
│      [ vintage radio art ]       │
│                                  │
│  Cedar Rapids Millers            │
│        at                        │
│  Fort Wayne Foundrymen           │
│  Foundry Park · Top of the 7th   │
│  WFWA 758 AM · 6 min             │
│                                  │
│      (   ▶  LISTEN   )           │
│                                  │
│  ⏾ Sleep timer: End of episode ▾ │
│  ↓ Downloaded ✓                  │
│                                  │
│  Last night ›  CRM @ FWF  ▶      │
└──────────────────────────────────┘
```
- If tonight isn't released yet: show "First pitch at 4:00 PM ET", a countdown, and last night's game as the primary action.
- The sleep timer default is shown inline so users set it *before* lying down.
- "Continue listening" appears if a resume point exists.

### 6.3 Schedule (calendar / archive)

- **Month calendar grid.** Each past night shows a small pennant or dot. Tapping a date opens that night's game. Only past nights and tonight are shown. No future schedule until continuing seasons arrive.
- A **list view** toggle (newest first) for scrolling.
- Under Model A, every past night is premium and shows a small ticket-stub icon. Tapping one opens the paywall. Under Model C, nothing is locked; the daily meter applies instead.
- Episode detail sheet: matchup, venue, inning(s), duration, chapter list, Play / Download / Favorite.

### 6.4 Now Playing (full screen)

```
┌──────────────────────────────────┐
│  ⌄                          ⋯    │
│                                  │
│   [ large slow-glowing radio ]   │
│                                  │
│   Top 7th · CRM 1, FWF 0         │
│   ─────────●──────────  3:12/6:04│
│                                  │
│      ⟲15     ▶ ❚❚     15⟳        │
│                                  │
│   ⏾ 30 min        ⚲ AirPlay      │
│                                  │
│   [ Dim screen ]                 │
└──────────────────────────────────┘
```
- **Chapters** (half-innings) as tick marks on the scrubber.
- **"Dim" button:** goes to an almost-black screen showing only a faint timer. Tapping anywhere restores the screen.
- **No spoilers option:** hide the score line (setting).
- **AirPlay** via `AVRoutePickerView` (HomePods and bedroom speakers are a big use case).

### 6.5 Sleep timer (core feature)

- Options: **15 / 30 / 45 / 60 / 90 min, End of inning, End of episode, Custom.**
- **Fade-out:** over the last 60 s (configurable 15 s to 3 min), ramp volume using an `AVAudioMix` volume ramp or a stepped `player.volume` animation, then pause. Don't stop abruptly.
- **Shake / tap to extend** (+10 min) while the fade is happening, in case the user is still awake.
- "Remember my timer" default in Settings.
- **"Endless" mode** (premium): when an episode ends before the timer, continue into another archived game, chosen randomly or chronologically. This matters a lot while episodes are a single inning.
- Record (locally, and to analytics if opted in) where the timer ended, as a proxy for "fell asleep at minute X." That's useful for tuning episode length.

### 6.6 Downloads (offline)

- **Auto-download tonight's game** when released (on Wi-Fi + charging by default; configurable), using `BGAppRefreshTask` / background `URLSession`, triggered by the push notification or the next app open.
- Manual download from any episode detail. A Downloads tab lists them with sizes and swipe-to-delete.
- **Auto-cleanup:** keep the last N nights or N MB (setting).
- Files are stored in the app's Application Support directory (excluded from iCloud backup), with protection class `completeUntilFirstUserAuthentication` so playback works while the phone is locked.
- **Premium downloads** are only playable while `Transaction.currentEntitlements` shows an active Season Ticket. This is checked locally, so it works offline.

### 6.7 Lock screen, Control Center, CarPlay

- `AVAudioSession` category `.playback` + Background Modes → Audio.
- `MPNowPlayingInfoCenter`: title, matchup, artwork (team pennant/radio art), elapsed time, chapter.
- `MPRemoteCommandCenter`: play/pause, skip ±15s, next/previous chapter, seek.
- Interruptions (calls, alarms) pause playback. Resume after the interruption only if it ended with `.shouldResume`.
- **CarPlay** (`CPTemplateApplicationScene`, audio app entitlement requested from Apple): tabs for *Tonight*, *Recent*, *Downloads* using `CPListTemplate` → `CPNowPlayingTemplate`. A sleep timer isn't needed in CarPlay.
- Later: **Apple Watch** remote + sleep timer, and an **App Intent / Siri Shortcut** ("Hey Siri, play tonight's ballgame") with Focus filter integration for a Sleep Focus.

### 6.8 Settings / Account

- Account: Sign in with Apple / email, or "Not signed in" plus benefits. Sign out, **Delete account**.
- Subscription: status, Manage (`showManageSubscriptions`), Restore purchases.
- Playback: default sleep timer, fade length, skip interval, hide scores, Endless mode.
- Downloads: auto-download toggle, Wi-Fi only, storage limit.
- Notifications: "Tonight's game is ready," with a chosen time.
- About, support email, privacy policy, terms.

### 6.9 Paywall (Models A & C)

- Shown only when the user taps a locked feature, or (Model C) the first time the app is opened after the daily allowance ran out. Never shown at launch or during playback.
- A single calm screen: vintage "Season Ticket" stub visual, 3 bullet benefits, annual plan pre-selected with monthly visible, free-trial copy, Restore link, and the required terms/privacy links.

---

## 7. Key Flows

**Nightly release**
1. You run the pipeline, then `sb publish games/20261203 --date 2026-12-03`. Done; this can be days ahead.
2. At 4:00 PM ET on Dec 3, `release_at` passes, so the episode appears in `/api/catalog` within a minute (cache expiry). No job runs to make that happen.
3. The daily job sends the push. Phones with auto-download fetch the episode.
4. At bedtime: open app → Tonight → Play (local file if downloaded, otherwise CloudFront) → sleep timer fades out → progress saved locally (synced if signed in).

**Playing audio**
1. First launch only: App Attest registration.
2. App calls `POST /api/media-access` → gets a signed cookie (full access) or signed URL (one episode), valid about 12h.
3. The audio streams straight from S3 via CloudFront. No Lambda or database is involved.

---

## 8. Environments, Deployment, Ops

- **One CDK stack**, deployed twice: `dev` (Aurora auto-pauses to zero, App Store sandbox) and `prod`. Deploy from your laptop with `cdk deploy`; add CI later if it's ever worth it. iOS builds go to TestFlight via Xcode Cloud.
- **DB migrations:** plain numbered SQL files, applied with `sb migrate`.
- **Monitoring:** CloudWatch logs for the one Lambda, an alarm on its errors, and the daily "tomorrow has no episode" email. Those cover what matters for a nightly product.
- **Backups:** Aurora automated backups; S3 versioning on the audio bucket.

### Rough monthly cost (early stage)

| Item | Estimate |
|---|---|
| Aurora Serverless v2 prod (0.5 ACU min) | ~$45 |
| CloudFront egress: 5 MB inning × 5k plays/night ≈ 750 GB/mo | ~$65 (first 1 TB free tier lowers this) |
| Lambda, API Gateway, EventBridge | < $5 |
| S3 storage | < $2 |
| Cognito (≤ 10k MAU on Lite/Essentials free tier) | ~$0 |
| **Total infra** | **~$50–$120/mo** |

Full games (about 110 MB each) multiply egress roughly 20×. Smaller files from the pipeline and offline downloads help. Content generation (ElevenLabs/OpenAI) will likely cost more than hosting.

---

## 9. Phased Roadmap

| Phase | Scope |
|---|---|
| **0: Foundations** | CDK stack (bucket, CloudFront, API + Lambda, Aurora), schema, `/api/catalog` + admin routes, `sb publish` / `list` / `move` / `pull`. |
| **1: MVP / TestFlight** | iOS: Tonight, Now Playing, sleep timer + fade, lock screen, AirPlay, Schedule (all free), downloads. Anonymous only. App Attest + signed cookies from day one (no public audio, ever). Daily push. |
| **2: Accounts & Money** | Cognito + Sign in with Apple, progress sync, StoreKit 2 subscription, entitlement-aware `/api/media-access`, paywall, account deletion. **App Store launch.** |
| **3: Polish** | CarPlay, Endless mode, Siri/App Intents, Watch. |
| **4: Growth** | Full games (HLS if needed), continuing seasons (`game`/`season` tables, season schedule, standings), Season Pass option, pipeline in the cloud. |
| **5: Other platforms** | Android app (Play Billing, Play Integrity, Sign in with Google), web player (sign-in required, Stripe), using the same API, accounts and entitlements. |

---

## 10. Decisions & Remaining Questions

**Resolved**

| Question | Decision | Where it's reflected |
|---|---|---|
| Release time | One global time, 4:00 PM ET | §0, §2, §6.2 |
| Continuing seasons | Later. For now, Tonight + calendar of past games | §2 (tables added later), §6.3, Phase 4 |
| Model A free window | Tonight only | §5 Model A, Recommendation, §6.3 |
| In-app transcripts | Not needed | Removed from §6.3. Scripts stay internal |
| Mandatory approval step | Not needed | §3.1 (`sb publish --date`) |
| Android / web | Later | §3.3, §4, Phase 5 |

**Still open**

1. **Business model: Model A vs Model C (undecided).**
   - **This doesn't block early work.** Phases 0 and 1 (infrastructure, `sb`, the free iOS MVP on TestFlight) are the same under either model. The decision is needed before Phase 2 (paywall and App Store launch).
   - **What's shared regardless:** StoreKit 2 monthly subscription, App Store Server Notifications, entitlement table, App Attest + `/media-access`, paywall screen, downloads gated by subscription.
   - **What differs:**
     - Model A: `/media-access` gives free users a signed URL for tonight's episode only, and past nights show the lock icon.
     - Model C: every verified install gets full `/media/*` cookies, and the app needs the listening meter, its fade/grace rules, and the "minutes left" indicator.
   - **Keep it switchable:** put the access rules in one server-side policy (in `/media-access`) and the free-tier settings (`model`, `free_minutes_per_day`) in the app config returned by `/api/catalog`. That way changing models, or running the A+C hybrid, is a config change plus an app feature flag, not a redesign.
   - **Ways to decide:**
     - Use TestFlight (Phase 1) to measure how long people actually listen before falling asleep, using sleep-timer and stop-position data. If most fall asleep in under ~10 minutes, Model C's 20 minutes is too generous. If they listen longer than one inning, Model A's free tier feels thin.
     - Consider the timing of full games. If they're close, Model A's "tonight's full game free" becomes strong soon after launch.
