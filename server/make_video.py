#!/usr/bin/env python3
"""Make a YouTube-ready MP4: a still image card with the broadcast audio.

Usage:
    python make_video.py images/wfwa.png ../elevenlabs/games/20261201/broadcast_0_mixed.mp3 out/episode.mp4

The image is scaled to fit a 1920x1080 frame (black bars fill the rest), shown at 1 frame per
second since it never changes. Audio is encoded as AAC 192 kbps / 48 kHz, as YouTube recommends.
Requires ffmpeg and ffprobe.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

WIDTH, HEIGHT = 1920, 1080

VIDEO_FILTER = (
    f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease,"
    f"pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2:color=black,"
    "format=yuv420p"  # the pixel format all players (QuickTime, phones, YouTube) expect
)


class VideoError(Exception):
    """A problem the user can fix (missing file, unreadable input, ...)."""


def run(cmd: list[str], timeout: float = 60) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, check=False,
                              stdin=subprocess.DEVNULL, timeout=timeout)
    except FileNotFoundError:
        raise VideoError(f"{cmd[0]} not found. Install ffmpeg (brew install ffmpeg).") from None
    except subprocess.TimeoutExpired:
        raise VideoError(f"{cmd[0]} took longer than {timeout:.0f}s and was stopped.") from None


def audio_duration(path: Path) -> float:
    result = run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                  "-of", "json", str(path)])
    if result.returncode != 0:
        raise VideoError(f"Could not read audio {path}: {result.stderr.strip()}")
    try:
        return float(json.loads(result.stdout)["format"]["duration"])
    except (KeyError, ValueError):
        raise VideoError(f"Could not determine the duration of {path}.") from None


def check_image(path: Path) -> None:
    """Decode one frame. ffprobe alone isn't enough: it guesses the format from the file extension
    and only warns on bad data, and ffmpeg would then retry a looped broken image forever."""
    result = run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-frames:v", "1", "-f", "null", "-"])
    if result.returncode != 0 or result.stderr.strip():
        raise VideoError(f"Could not read image {path}: {result.stderr.strip() or 'no picture found'}")


def make_video(image: Path, audio: Path, output: Path, force: bool = False) -> Path:
    for path in (image, audio):
        if not path.is_file():
            raise VideoError(f"File not found: {path}")
    if output.suffix.lower() != ".mp4":
        raise VideoError(f"Output should end in .mp4: {output}")
    if output.exists() and not force:
        raise VideoError(f"{output} already exists. Use --force to overwrite it.")

    check_image(image)
    duration = audio_duration(audio)
    output.parent.mkdir(parents=True, exist_ok=True)

    cmd = [
        "ffmpeg", "-nostdin", "-v", "error", "-y",
        "-loop", "1", "-framerate", "1", "-i", str(image),
        "-i", str(audio),
        "-map", "0:v", "-map", "1:a",
        "-vf", VIDEO_FILTER,
        "-c:v", "libx264", "-tune", "stillimage", "-crf", "18", "-r", "1",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
        "-t", f"{duration:.3f}",  # exact audio length (a looped image never ends by itself)
        "-movflags", "+faststart",
        str(output),
    ]
    print(f"Making {output} ({int(duration // 60)}m{int(duration % 60):02d}s) ...")
    # A still image encodes far faster than real time, so the audio length is a generous upper bound.
    try:
        result = run(cmd, timeout=max(300, duration))
    except VideoError:
        output.unlink(missing_ok=True)
        raise
    if result.returncode != 0:
        output.unlink(missing_ok=True)
        raise VideoError(f"ffmpeg failed:\n{result.stderr.strip()}")
    print(f"Done. {output} ({output.stat().st_size / 1_000_000:.1f} MB)")
    return output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Make a still-image MP4 from artwork and audio, for YouTube.")
    parser.add_argument("image", type=Path, help="artwork (PNG, JPEG, ...)")
    parser.add_argument("audio", type=Path, help="broadcast audio (mp3, ...)")
    parser.add_argument("output", type=Path, help="output path, ending in .mp4")
    parser.add_argument("--force", action="store_true", help="overwrite the output file if it exists")
    args = parser.parse_args(argv)
    try:
        make_video(args.image, args.audio, args.output, force=args.force)
    except VideoError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
