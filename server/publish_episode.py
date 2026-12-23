#!/usr/bin/env python3
"""Publish Sleepy Baseball episodes to S3/CloudFront and maintain schedule.json.

Usage:
    python publish_episode.py publish PATH/TO/episode.mp3 "Tuesday Night Millers" PATH/TO/art.png --date 2026-12-15
    python publish_episode.py publish PATH/TO/episode.mp3 "Tuesday Night Millers" PATH/TO/art.png --date 2026-12-15 --replace
    python publish_episode.py list
    python publish_episode.py remove --date 2026-12-15

Add --dry-run to publish/remove to see what would happen without changing anything.

Settings come from config.json next to this script (see config.example.json),
and can be overridden with environment variables (SB_BUCKET, SB_CLOUDFRONT_DOMAIN,
SB_DISTRIBUTION_ID, SB_AWS_PROFILE, SB_AWS_REGION).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

SCHEDULE_KEY = "schedule.json"
EPISODE_PREFIX = "episodes/"
IMAGE_PREFIX = "images/"
SCHEDULE_VERSION = 1

# Image types the iOS app can display, recognized by their first bytes (not the file extension).
IMAGE_TYPES = {
    "png": ("image/png", lambda head: head.startswith(b"\x89PNG\r\n\x1a\n")),
    "jpg": ("image/jpeg", lambda head: head.startswith(b"\xff\xd8\xff")),
    "webp": ("image/webp", lambda head: head[:4] == b"RIFF" and head[8:12] == b"WEBP"),
}
LARGE_IMAGE_BYTES = 2_000_000

# Episode and image files never change once uploaded (new content gets a new key), so cache them forever.
EPISODE_CACHE_CONTROL = "public, max-age=31536000, immutable"
# schedule.json changes nightly; keep edge/device caches short. It's also invalidated after every write.
SCHEDULE_CACHE_CONTROL = "public, max-age=60"

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent / "config.json"

ENV_OVERRIDES = {
    "bucket": "SB_BUCKET",
    "cloudfront_domain": "SB_CLOUDFRONT_DOMAIN",
    "distribution_id": "SB_DISTRIBUTION_ID",
    "aws_profile": "SB_AWS_PROFILE",
    "aws_region": "SB_AWS_REGION",
}


class PublishError(Exception):
    """A problem the user can fix (bad input, date taken, missing config, ...)."""


# --------------------------------------------------------------------------- config


@dataclass
class Config:
    bucket: str
    cloudfront_domain: str
    distribution_id: str
    aws_profile: str = "sleepy-baseball"
    aws_region: str = "us-east-1"
    release_time: str = "16:00"  # local time in release_timezone
    release_timezone: str = "America/New_York"

    @classmethod
    def load(cls, path: Path, environ: dict[str, str] | None = None) -> "Config":
        environ = os.environ if environ is None else environ
        values: dict[str, str] = {}
        if path.exists():
            try:
                with path.open() as f:
                    values.update(json.load(f))
            except json.JSONDecodeError as exc:
                raise PublishError(f"{path} is not valid JSON: {exc}") from None
        for field, env_name in ENV_OVERRIDES.items():
            if environ.get(env_name):
                values[field] = environ[env_name]

        missing = [f for f in ("bucket", "cloudfront_domain", "distribution_id") if not values.get(f)]
        if missing:
            raise PublishError(
                f"Missing setting(s): {', '.join(missing)}. "
                f"Create {path} (copy config.example.json) or set "
                + ", ".join(ENV_OVERRIDES[m] for m in missing)
                + "."
            )
        known = set(cls.__dataclass_fields__)
        unknown = set(values) - known
        if unknown:
            raise PublishError(f"Unknown setting(s) in config: {', '.join(sorted(unknown))}")
        config = cls(**values)
        config.cloudfront_domain = config.cloudfront_domain.removeprefix("https://").rstrip("/")
        return config


# --------------------------------------------------------------------------- helpers


def parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise PublishError(f"Invalid date {value!r}; expected YYYY-MM-DD.") from None


def release_at_for(day: date, config: Config) -> str:
    """The moment an episode for `day` becomes available, as an ISO-8601 timestamp with offset."""
    try:
        hour, minute = (int(part) for part in config.release_time.split(":"))
        local = datetime.combine(day, time(hour, minute), tzinfo=ZoneInfo(config.release_timezone))
    except (ValueError, KeyError) as exc:
        raise PublishError(f"Bad release_time/release_timezone in config: {exc}") from None
    return local.isoformat()


def probe_mp3(path: Path) -> float:
    """Return the duration in seconds, failing if the file isn't a readable MP3."""
    try:
        result = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "format=format_name,duration",
                "-of", "json", str(path),
            ],
            capture_output=True, text=True, check=False,
        )
    except FileNotFoundError:
        raise PublishError("ffprobe not found. Install ffmpeg (brew install ffmpeg).") from None
    if result.returncode != 0:
        raise PublishError(f"ffprobe could not read {path}: {result.stderr.strip()}")
    fmt = json.loads(result.stdout).get("format", {})
    if "mp3" not in fmt.get("format_name", ""):
        raise PublishError(f"{path} is not an MP3 (ffprobe says {fmt.get('format_name')!r}).")
    try:
        return round(float(fmt["duration"]), 1)
    except (KeyError, ValueError):
        raise PublishError(f"Could not determine the duration of {path}.") from None


def inspect_image(path: Path) -> tuple[str, str, str]:
    """Return (extension, content_type, content_hash) for a PNG/JPEG/WebP file."""
    data = path.read_bytes()
    for ext, (content_type, matches) in IMAGE_TYPES.items():
        if matches(data[:16]):
            return ext, content_type, hashlib.sha256(data).hexdigest()[:32]
    raise PublishError(f"{path} is not a PNG, JPEG, or WebP image.")


def empty_schedule() -> dict:
    return {"version": SCHEDULE_VERSION, "updated_at": None, "episodes": []}


def find_entry(schedule: dict, day: date) -> dict | None:
    return next((e for e in schedule["episodes"] if e["date"] == day.isoformat()), None)


def format_duration(seconds: float) -> str:
    minutes, secs = divmod(int(round(seconds)), 60)
    return f"{minutes}m{secs:02d}s"


# --------------------------------------------------------------------------- publisher


class Publisher:
    def __init__(self, config: Config, s3, cloudfront, out=sys.stdout):
        self.config = config
        self.s3 = s3
        self.cloudfront = cloudfront
        self.out = out

    def say(self, message: str) -> None:
        print(message, file=self.out)

    # ---- schedule.json I/O

    def read_schedule(self) -> tuple[dict, str | None]:
        """Return (schedule, etag). etag is None when schedule.json doesn't exist yet."""
        try:
            response = self.s3.get_object(Bucket=self.config.bucket, Key=SCHEDULE_KEY)
        except self.s3.exceptions.NoSuchKey:
            return empty_schedule(), None
        schedule = json.loads(response["Body"].read())
        if schedule.get("version") != SCHEDULE_VERSION:
            raise PublishError(
                f"schedule.json has version {schedule.get('version')!r}; this script understands "
                f"version {SCHEDULE_VERSION}."
            )
        # Entries published before images were supported get an explicit null image_url;
        # it's saved the next time schedule.json is written.
        for entry in schedule["episodes"]:
            entry.setdefault("image_url", None)
        return schedule, response["ETag"]

    def write_schedule(self, schedule: dict, etag: str | None) -> None:
        schedule["episodes"].sort(key=lambda e: e["date"])
        schedule["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        # Conditional write: fail instead of silently overwriting a change made since we read it.
        condition = {"IfMatch": etag} if etag else {"IfNoneMatch": "*"}
        try:
            self.s3.put_object(
                Bucket=self.config.bucket,
                Key=SCHEDULE_KEY,
                Body=json.dumps(schedule, indent=2).encode(),
                ContentType="application/json",
                CacheControl=SCHEDULE_CACHE_CONTROL,
                **condition,
            )
        except self.s3.exceptions.ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code in ("PreconditionFailed", "ConditionalRequestConflict"):
                raise PublishError(
                    "schedule.json changed while this script was running. Nothing in it was "
                    "overwritten; run the command again."
                ) from None
            raise
        self.invalidate_schedule()

    def invalidate_schedule(self) -> None:
        self.cloudfront.create_invalidation(
            DistributionId=self.config.distribution_id,
            InvalidationBatch={
                "Paths": {"Quantity": 1, "Items": [f"/{SCHEDULE_KEY}"]},
                "CallerReference": str(uuid.uuid4()),
            },
        )

    # ---- commands

    def publish(self, mp3: Path, name: str, image: Path, day: date,
                replace: bool = False, dry_run: bool = False) -> dict:
        name = name.strip()
        if not name:
            raise PublishError("Episode name can't be empty.")
        for path in (mp3, image):
            if not path.is_file():
                raise PublishError(f"File not found: {path}")
        image_ext, image_type, image_hash = inspect_image(image)

        schedule, etag = self.read_schedule()
        existing = find_entry(schedule, day)
        if existing and not replace:
            raise PublishError(
                f"{day} already has an episode: {existing['name']!r}. "
                "Use --replace to swap it out (the old mp3 and image stay in S3)."
            )

        duration = probe_mp3(mp3)
        episode_id = uuid.uuid4().hex
        key = f"{EPISODE_PREFIX}{episode_id}.mp3"
        # Keyed by content, so reusing the same artwork for many episodes stores (and caches) it once.
        image_key = f"{IMAGE_PREFIX}{image_hash}.{image_ext}"
        entry = {
            "id": episode_id,
            "date": day.isoformat(),
            "release_at": release_at_for(day, self.config),
            "name": name,
            "url": f"https://{self.config.cloudfront_domain}/{key}",
            "duration_sec": duration,
            "bytes": mp3.stat().st_size,
            "image_url": f"https://{self.config.cloudfront_domain}/{image_key}",
        }

        if day < date.today():
            self.say(f"Note: {day} is in the past; the episode will be available immediately.")
        action = "Replace" if existing else "Publish"
        self.say(f"{action} {name!r} on {day} (releases {entry['release_at']}), "
                 f"{format_duration(duration)}, {entry['bytes'] / 1_000_000:.1f} MB")
        if existing:
            self.say(f"  replacing {existing['name']!r} ({existing['url']})")
        if image.stat().st_size > LARGE_IMAGE_BYTES:
            self.say(f"Note: {image} is {image.stat().st_size / 1_000_000:.1f} MB; "
                     "artwork under ~1 MB loads faster on phones.")
        if dry_run:
            self.say(f"Dry run: would upload {mp3} to s3://{self.config.bucket}/{key}, "
                     f"{image} to s3://{self.config.bucket}/{image_key}, "
                     "and update schedule.json. Nothing was changed.")
            return entry

        self.say(f"Uploading image to s3://{self.config.bucket}/{image_key} ...")
        self.s3.upload_file(
            str(image), self.config.bucket, image_key,
            ExtraArgs={"ContentType": image_type, "CacheControl": EPISODE_CACHE_CONTROL},
        )
        self.say(f"Uploading audio to s3://{self.config.bucket}/{key} ...")
        self.s3.upload_file(
            str(mp3), self.config.bucket, key,
            ExtraArgs={"ContentType": "audio/mpeg", "CacheControl": EPISODE_CACHE_CONTROL},
        )
        if existing:
            schedule["episodes"].remove(existing)
        schedule["episodes"].append(entry)
        self.write_schedule(schedule, etag)
        self.say(f"Done. {entry['url']}")
        return entry

    def remove(self, day: date, dry_run: bool = False) -> dict:
        schedule, etag = self.read_schedule()
        existing = find_entry(schedule, day)
        if not existing:
            raise PublishError(f"No episode scheduled on {day}.")
        self.say(f"Remove {existing['name']!r} from {day} (its mp3 and image stay in S3).")
        if dry_run:
            self.say("Dry run: schedule.json was not changed.")
            return existing
        schedule["episodes"].remove(existing)
        self.write_schedule(schedule, etag)
        self.say("Done.")
        return existing

    def list(self) -> list[dict]:
        schedule, _ = self.read_schedule()
        episodes = sorted(schedule["episodes"], key=lambda e: e["date"])
        if not episodes:
            self.say("No episodes scheduled.")
            return episodes
        today = date.today().isoformat()
        for e in episodes:
            marker = "  " if e["date"] < today else ("> " if e["date"] == today else "+ ")
            self.say(f"{marker}{e['date']}  {format_duration(e['duration_sec']):>8}  {e['name']}  {e['url']}")
        self.say("(> today, + upcoming)")
        return episodes


# --------------------------------------------------------------------------- CLI


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Publish Sleepy Baseball episodes.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH,
                        help=f"settings file (default: {DEFAULT_CONFIG_PATH.name} next to this script)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("publish", help="upload an mp3 + image and schedule it on a date")
    p.add_argument("mp3", type=Path, help="path to the episode mp3")
    p.add_argument("name", help='episode name, e.g. "Tuesday Night Millers"')
    p.add_argument("image", type=Path, help="path to the episode artwork (PNG, JPEG, or WebP)")
    p.add_argument("--date", required=True, help="release date, YYYY-MM-DD")
    p.add_argument("--replace", action="store_true", help="replace the episode already on that date")
    p.add_argument("--dry-run", action="store_true", help="show what would happen without changing anything")

    r = sub.add_parser("remove", help="take an episode off the schedule")
    r.add_argument("--date", required=True, help="date to clear, YYYY-MM-DD")
    r.add_argument("--dry-run", action="store_true", help="show what would happen without changing anything")

    sub.add_parser("list", help="show the schedule")
    return parser


def make_clients(config: Config):
    import boto3

    session = boto3.Session(profile_name=config.aws_profile, region_name=config.aws_region)
    return session.client("s3"), session.client("cloudfront")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config = Config.load(args.config)
        s3, cloudfront = make_clients(config)
        publisher = Publisher(config, s3, cloudfront)
        if args.command == "publish":
            publisher.publish(args.mp3, args.name, args.image, parse_date(args.date),
                              replace=args.replace, dry_run=args.dry_run)
        elif args.command == "remove":
            publisher.remove(parse_date(args.date), dry_run=args.dry_run)
        else:
            publisher.list()
    except PublishError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # AWS/credential problems: show a short message, not a traceback
        from botocore.exceptions import BotoCoreError, ClientError, ProfileNotFound

        if isinstance(exc, ProfileNotFound):
            print(f"Error: AWS profile not found: {exc}", file=sys.stderr)
            return 1
        if isinstance(exc, (BotoCoreError, ClientError)):
            print(f"AWS error: {exc}\n(Are the [{config.aws_profile}] credentials in "
                  "~/.aws/credentials current?)", file=sys.stderr)
            return 1
        raise
    return 0


if __name__ == "__main__":
    sys.exit(main())
