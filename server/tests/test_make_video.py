import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import make_video as mv  # noqa: E402

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *args], check=True, timeout=60)


@pytest.fixture(scope="module")
def inputs(tmp_path_factory):
    d = tmp_path_factory.mktemp("inputs")
    image, audio = d / "art.png", d / "audio.mp3"
    ffmpeg("-f", "lavfi", "-i", "color=c=navy:s=1024x1024", "-frames:v", "1", str(image))
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=440:sample_rate=22050", "-t", "4.5",
           "-c:a", "libmp3lame", str(audio))
    return image, audio


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                          "format=duration:stream=codec_type,codec_name,width,height,pix_fmt,sample_rate",
                          "-of", "json", str(path)], capture_output=True, text=True, check=True, timeout=60)
    return json.loads(out.stdout)


def test_makes_youtube_ready_mp4(inputs, tmp_path):
    image, audio = inputs
    out = mv.make_video(image, audio, tmp_path / "sub" / "episode.mp4")

    info = probe(out)
    streams = {s["codec_type"]: s for s in info["streams"]}
    assert streams["video"]["codec_name"] == "h264"
    assert (streams["video"]["width"], streams["video"]["height"]) == (1920, 1080)
    assert streams["video"]["pix_fmt"] == "yuv420p"
    assert streams["audio"]["codec_name"] == "aac"
    assert streams["audio"]["sample_rate"] == "48000"
    assert abs(float(info["format"]["duration"]) - 4.5) < 0.6


def test_refuses_to_overwrite_without_force(inputs, tmp_path):
    image, audio = inputs
    out = tmp_path / "episode.mp4"
    out.write_text("existing")
    with pytest.raises(mv.VideoError, match="already exists"):
        mv.make_video(image, audio, out)
    assert out.read_text() == "existing"
    mv.make_video(image, audio, out, force=True)
    assert probe(out)["streams"]


def test_input_errors(inputs, tmp_path):
    image, audio = inputs
    with pytest.raises(mv.VideoError, match="File not found"):
        mv.make_video(tmp_path / "missing.png", audio, tmp_path / "a.mp4")
    with pytest.raises(mv.VideoError, match=r"\.mp4"):
        mv.make_video(image, audio, tmp_path / "a.mov")
    bogus = tmp_path / "bogus.png"
    bogus.write_text("not an image")
    with pytest.raises(mv.VideoError, match="Could not read image"):
        mv.make_video(bogus, audio, tmp_path / "b.mp4")
    assert not (tmp_path / "b.mp4").exists()
