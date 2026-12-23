import io
import json
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import publish_episode as pe  # noqa: E402

BUCKET = "test-bucket"


class FakeCloudFront:
    def __init__(self):
        self.invalidations = []

    def create_invalidation(self, DistributionId, InvalidationBatch):
        self.invalidations.append((DistributionId, InvalidationBatch["Paths"]["Items"]))


@pytest.fixture(scope="session")
def mp3(tmp_path_factory):
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")
    path = tmp_path_factory.mktemp("audio") / "episode.mp3"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=22050:cl=mono",
         "-t", "3", "-c:a", "libmp3lame", str(path)],
        check=True,
    )
    return path


@pytest.fixture(scope="session")
def png(tmp_path_factory):
    path = tmp_path_factory.mktemp("art") / "art.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
    return path


@pytest.fixture
def config():
    return pe.Config(bucket=BUCKET, cloudfront_domain="cdn.example.com", distribution_id="EDIST")


@pytest.fixture
def s3():
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket=BUCKET)
        yield client


@pytest.fixture
def publisher(config, s3):
    return pe.Publisher(config, s3, FakeCloudFront(), out=io.StringIO())


def stored_schedule(s3):
    return json.loads(s3.get_object(Bucket=BUCKET, Key="schedule.json")["Body"].read())


def test_publish_creates_schedule_and_uploads(publisher, s3, mp3, png):
    entry = publisher.publish(mp3, "Tuesday Night Millers", png, date(2026, 12, 15))

    schedule = stored_schedule(s3)
    assert schedule["version"] == 1
    assert schedule["episodes"] == [entry]
    assert entry["release_at"] == "2026-12-15T16:00:00-05:00"
    assert entry["url"] == f"https://cdn.example.com/episodes/{entry['id']}.mp3"
    assert 2.5 < entry["duration_sec"] < 3.5
    assert entry["bytes"] == mp3.stat().st_size

    head = s3.head_object(Bucket=BUCKET, Key=f"episodes/{entry['id']}.mp3")
    assert head["ContentType"] == "audio/mpeg"
    assert "immutable" in head["CacheControl"]
    sched_head = s3.head_object(Bucket=BUCKET, Key="schedule.json")
    assert sched_head["CacheControl"] == "public, max-age=60"
    assert publisher.cloudfront.invalidations == [("EDIST", ["/schedule.json"])]


def test_release_time_follows_daylight_saving(publisher, mp3, png):
    entry = publisher.publish(mp3, "Summer Game", png, date(2027, 7, 1))
    assert entry["release_at"] == "2027-07-01T16:00:00-04:00"


def test_episodes_sorted_by_date(publisher, s3, mp3, png):
    publisher.publish(mp3, "Later", png, date(2026, 12, 20))
    publisher.publish(mp3, "Earlier", png, date(2026, 12, 18))
    assert [e["name"] for e in stored_schedule(s3)["episodes"]] == ["Earlier", "Later"]


def test_taken_date_refused_without_replace(publisher, s3, mp3, png):
    publisher.publish(mp3, "First", png, date(2026, 12, 15))
    with pytest.raises(pe.PublishError, match="already has an episode"):
        publisher.publish(mp3, "Second", png, date(2026, 12, 15))
    assert [e["name"] for e in stored_schedule(s3)["episodes"]] == ["First"]


def test_replace_swaps_entry_and_keeps_old_audio(publisher, s3, mp3, png):
    first = publisher.publish(mp3, "First", png, date(2026, 12, 15))
    second = publisher.publish(mp3, "Second", png, date(2026, 12, 15), replace=True)

    assert stored_schedule(s3)["episodes"] == [second]
    assert first["id"] != second["id"]
    s3.head_object(Bucket=BUCKET, Key=f"episodes/{first['id']}.mp3")  # still there


def test_dry_run_changes_nothing(publisher, s3, mp3, png):
    publisher.publish(mp3, "Dry", png, date(2026, 12, 15), dry_run=True)
    assert s3.list_objects_v2(Bucket=BUCKET).get("KeyCount") == 0
    assert publisher.cloudfront.invalidations == []


def test_remove(publisher, s3, mp3, png):
    entry = publisher.publish(mp3, "Gone Soon", png, date(2026, 12, 15))
    publisher.remove(date(2026, 12, 15))
    assert stored_schedule(s3)["episodes"] == []
    s3.head_object(Bucket=BUCKET, Key=f"episodes/{entry['id']}.mp3")  # audio kept
    with pytest.raises(pe.PublishError, match="No episode"):
        publisher.remove(date(2026, 12, 15))


def test_remove_dry_run(publisher, s3, mp3, png):
    publisher.publish(mp3, "Stays", png, date(2026, 12, 15))
    publisher.remove(date(2026, 12, 15), dry_run=True)
    assert len(stored_schedule(s3)["episodes"]) == 1


def test_concurrent_change_is_not_overwritten(publisher, s3, mp3, png):
    publisher.publish(mp3, "Original", png, date(2026, 12, 15))
    schedule, stale_etag = publisher.read_schedule()

    # Someone else updates schedule.json after we read it.
    other = pe.Publisher(publisher.config, s3, FakeCloudFront(), out=io.StringIO())
    other.publish(mp3, "Other", png, date(2026, 12, 16))

    schedule["episodes"] = []
    with pytest.raises(pe.PublishError, match="changed while"):
        publisher.write_schedule(schedule, stale_etag)
    assert len(stored_schedule(s3)["episodes"]) == 2


def test_rejects_non_mp3(publisher, s3, tmp_path, png):
    bogus = tmp_path / "notes.mp3"
    bogus.write_text("not audio")
    with pytest.raises(pe.PublishError):
        publisher.publish(bogus, "Bogus", png, date(2026, 12, 15))
    assert s3.list_objects_v2(Bucket=BUCKET).get("KeyCount") == 0


def test_rejects_missing_file_and_empty_name(publisher, mp3, tmp_path, png):
    with pytest.raises(pe.PublishError, match="File not found"):
        publisher.publish(tmp_path / "missing.mp3", "X", png, date(2026, 12, 15))
    with pytest.raises(pe.PublishError, match="name"):
        publisher.publish(mp3, "   ", png, date(2026, 12, 15))


def test_list(publisher, mp3, png):
    publisher.publish(mp3, "Listed Game", png, date(2026, 12, 15))
    publisher.out = io.StringIO()
    episodes = publisher.list()
    assert [e["name"] for e in episodes] == ["Listed Game"]
    assert "Listed Game" in publisher.out.getvalue()


def test_parse_date():
    assert pe.parse_date("2026-12-15") == date(2026, 12, 15)
    with pytest.raises(pe.PublishError):
        pe.parse_date("12/15/2026")


def test_config_load(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"bucket": "b", "cloudfront_domain": "https://cdn.example.com/",
                                "distribution_id": "E1"}))
    config = pe.Config.load(path, environ={})
    assert config.cloudfront_domain == "cdn.example.com"
    assert config.aws_profile == "sleepy-baseball"

    overridden = pe.Config.load(path, environ={"SB_BUCKET": "other"})
    assert overridden.bucket == "other"


def test_config_missing_settings(tmp_path):
    with pytest.raises(pe.PublishError, match="bucket"):
        pe.Config.load(tmp_path / "nope.json", environ={})


def test_config_unknown_setting(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"bucket": "b", "cloudfront_domain": "c", "distribution_id": "d",
                                "buckt": "typo"}))
    with pytest.raises(pe.PublishError, match="buckt"):
        pe.Config.load(path, environ={})


def test_image_uploaded_and_url_recorded(publisher, s3, mp3, png):
    entry = publisher.publish(mp3, "With Art", png, date(2026, 12, 15))
    key = entry["image_url"].removeprefix("https://cdn.example.com/")
    assert key.startswith("images/") and key.endswith(".png")
    head = s3.head_object(Bucket=BUCKET, Key=key)
    assert head["ContentType"] == "image/png"
    assert "immutable" in head["CacheControl"]
    assert stored_schedule(s3)["episodes"][0]["image_url"] == entry["image_url"]


def test_same_image_reuses_key(publisher, s3, mp3, png):
    first = publisher.publish(mp3, "One", png, date(2026, 12, 15))
    second = publisher.publish(mp3, "Two", png, date(2026, 12, 16))
    assert first["image_url"] == second["image_url"]
    images = s3.list_objects_v2(Bucket=BUCKET, Prefix="images/")["Contents"]
    assert len(images) == 1


def test_jpeg_and_webp_content_types(publisher, s3, mp3, tmp_path):
    jpg = tmp_path / "art.jpeg"
    jpg.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 32)
    webp = tmp_path / "art.webp"
    webp.write_bytes(b"RIFF\x10\x00\x00\x00WEBPVP8 " + b"\x00" * 32)
    for path, ext, ctype, day in ((jpg, "jpg", "image/jpeg", 15), (webp, "webp", "image/webp", 16)):
        entry = publisher.publish(mp3, f"Art {ext}", path, date(2026, 12, day))
        key = entry["image_url"].removeprefix("https://cdn.example.com/")
        assert key.endswith(f".{ext}")
        assert s3.head_object(Bucket=BUCKET, Key=key)["ContentType"] == ctype


def test_rejects_non_image(publisher, s3, mp3, tmp_path):
    bogus = tmp_path / "art.png"
    bogus.write_text("not an image")
    with pytest.raises(pe.PublishError, match="not a PNG"):
        publisher.publish(mp3, "Bad Art", bogus, date(2026, 12, 15))
    assert s3.list_objects_v2(Bucket=BUCKET).get("KeyCount") == 0


def test_rejects_missing_image(publisher, mp3, tmp_path):
    with pytest.raises(pe.PublishError, match="File not found"):
        publisher.publish(mp3, "No Art", tmp_path / "missing.png", date(2026, 12, 15))


def test_existing_entries_get_null_image_url(publisher, s3, mp3, png):
    old_entry = {
        "id": "old", "date": "2026-12-14", "release_at": "2026-12-14T16:00:00-05:00",
        "name": "Before Images", "url": "https://cdn.example.com/episodes/old.mp3",
        "duration_sec": 10.0, "bytes": 1000,
    }
    s3.put_object(Bucket=BUCKET, Key="schedule.json",
                  Body=json.dumps({"version": 1, "updated_at": None, "episodes": [old_entry]}))

    publisher.publish(mp3, "After Images", png, date(2026, 12, 15))

    episodes = stored_schedule(s3)["episodes"]
    assert episodes[0]["name"] == "Before Images"
    assert "image_url" in episodes[0] and episodes[0]["image_url"] is None
    assert episodes[1]["image_url"].startswith("https://cdn.example.com/images/")
