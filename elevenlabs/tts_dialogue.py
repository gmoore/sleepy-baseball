#!/usr/bin/env python3
"""Convert WALT/FRITZ dialogue scripts into MP3s plus sound-effect cue sheets.

Usage:
    python tts_dialogue.py GAME_DIR [--dry-run] [--force]

Processes every broadcast_N.txt in GAME_DIR (N = 0, 1, 2, ...) in numeric order and writes
broadcast_N.mp3 and broadcast_N.cues.json alongside it. Files whose outputs already exist and
are newer than the script are skipped unless --force is given, so re-running the command
only costs credits for new or edited segments.

Input format: one line per utterance, prefixed with the speaker name, e.g.

    WALT: Here's the pitch. [baseball_glove_pop] Fastball, a little outside.
    FRITZ: [chuckles] He's got some zip on it today, Walt.

Blank lines are ignored. Lines without a known speaker prefix are skipped with a warning.

Sound-effect cue tags look like [baseball_<name>]. They are removed from the text before it is
sent to ElevenLabs, and their positions are resolved to timestamps in the generated audio using
the character alignment the API returns. The cues are written to broadcast_N.cues.json for
mix_effects.py to consume. Any other bracket tag (e.g. [laughs]) is passed through to the voice
model as a delivery direction.

The API key is read from ELEVENLABS_API_KEY (a .env file in this or a parent directory is loaded).
"""

import base64
import io
import json
import re
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

VOICES = {
    "WALT": "a4BsmeT8RITKlxlCY9PO",
    "FRITZ": "CwhRBWXzGAHq8TQ4Fs17",
}

MODEL_ID = "eleven_v4"

# Text to Dialogue has a per-request character budget. Long scripts are split into
# multiple requests at this limit and the resulting audio is concatenated.
MAX_CHARS_PER_REQUEST = 4500

CUE_TAG_PREFIX = "baseball_"
CUE_TAG_RE = re.compile(r"\s*\[(" + re.escape(CUE_TAG_PREFIX) + r"[A-Za-z0-9_]+)\]\s*")


class Line:
    """One utterance: speaker, text to synthesize, and cue tags with offsets into that text."""

    def __init__(self, lineno, speaker, raw_text):
        self.lineno = lineno
        self.speaker = speaker
        self.text, self.cues = strip_cue_tags(raw_text)


def strip_cue_tags(raw):
    """Remove [baseball_*] tags, returning (clean_text, [(tag, char_offset), ...]).

    The offset is the index in clean_text of the first character spoken *after* the tag,
    or len(clean_text) if the tag ends the line.
    """
    clean = []
    cues = []
    pos = 0
    for m in CUE_TAG_RE.finditer(raw):
        before = raw[pos:m.start()]
        clean.append(before)
        current = "".join(clean)
        # Keep a single space between the words either side of the tag.
        if current and not current.endswith(" ") and m.end() < len(raw):
            clean.append(" ")
            current += " "
        cues.append((m.group(1), len(current)))
        pos = m.end()
    clean.append(raw[pos:])
    text = "".join(clean).strip()
    # Clamp offsets in case stripping trailing whitespace shortened the text.
    cues = [(tag, min(off, len(text))) for tag, off in cues]
    return text, cues


def parse_script(path):
    """Return a list of Line objects from the dialogue file."""
    lines = []
    with open(path, "r", encoding="utf-8") as f:
        for lineno, raw in enumerate(f, start=1):
            stripped = raw.strip()
            if not stripped:
                continue
            speaker, sep, text = stripped.partition(":")
            speaker = speaker.strip().upper()
            if not sep or speaker not in VOICES:
                print(f"warning: line {lineno} has no known speaker prefix, skipping: {stripped[:60]}", file=sys.stderr)
                continue
            line = Line(lineno, speaker, text.strip())
            if not line.text:
                print(f"warning: line {lineno} has no spoken text, skipping", file=sys.stderr)
                continue
            lines.append(line)
    return lines


def batch_lines(lines, max_chars):
    """Group consecutive lines into batches whose total text length stays under max_chars."""
    batches, current, size = [], [], 0
    for line in lines:
        if current and size + len(line.text) > max_chars:
            batches.append(current)
            current, size = [], 0
        current.append(line)
        size += len(line.text)
    if current:
        batches.append(current)
    return batches


def line_boundaries(batch, response, offset_ms):
    """Return one record per line with its speaker and absolute start/end time in the final audio."""
    segments = {seg.dialogue_input_index: seg for seg in (response.voice_segments or [])}
    out = []
    for i, line in enumerate(batch):
        seg = segments.get(i)
        if seg is None:
            continue
        out.append({
            "line": line.lineno,
            "speaker": line.speaker,
            "start_ms": int(round(offset_ms + seg.start_time_seconds * 1000)),
            "end_ms": int(round(offset_ms + seg.end_time_seconds * 1000)),
        })
    return out


def resolve_cues(batch, response, offset_ms):
    """Map each cue in the batch to an absolute time in the final audio.

    Uses the per-input voice segments (character index ranges + times) and the
    character-level alignment returned by the API.
    """
    alignment = response.alignment
    segments = {seg.dialogue_input_index: seg for seg in (response.voice_segments or [])}
    cues = []
    for i, line in enumerate(batch):
        if not line.cues:
            continue
        seg = segments.get(i)
        if seg is None:
            print(f"warning: no voice segment for line {line.lineno}; cues placed at batch start", file=sys.stderr)
        for tag, char_off in line.cues:
            t_sec = None
            if seg is not None and alignment is not None:
                idx = seg.character_start_index + char_off
                if char_off >= len(line.text) or idx >= seg.character_end_index:
                    t_sec = seg.end_time_seconds
                elif idx < len(alignment.character_start_times_seconds):
                    aligned_char = alignment.characters[idx]
                    expected = line.text[char_off]
                    if aligned_char != expected:
                        print(f"warning: alignment mismatch on line {line.lineno} at offset {char_off} "
                              f"(expected {expected!r}, got {aligned_char!r}); timing may be slightly off",
                              file=sys.stderr)
                    t_sec = alignment.character_start_times_seconds[idx]
            if t_sec is None and seg is not None:
                frac = char_off / max(len(line.text), 1)
                t_sec = seg.start_time_seconds + frac * (seg.end_time_seconds - seg.start_time_seconds)
            if t_sec is None:
                t_sec = 0.0
            cues.append({
                "tag": tag,
                "time_ms": int(round(offset_ms + t_sec * 1000)),
                "line": line.lineno,
                "speaker": line.speaker,
                "context": line.text[max(0, char_off - 40):char_off + 40].strip(),
            })
    return cues


SCRIPT_RE = re.compile(r"^broadcast_(\d+)\.txt$")


def find_scripts(game_dir):
    """Return [(n, path), ...] for every broadcast_N.txt in game_dir, sorted by N."""
    found = []
    for p in game_dir.iterdir():
        m = SCRIPT_RE.match(p.name)
        if m and p.is_file():
            found.append((int(m.group(1)), p))
    return sorted(found)


def outputs_for(script_path):
    audio = script_path.with_suffix(".mp3")
    cues = script_path.with_suffix(".cues.json")
    return audio, cues


def is_up_to_date(script_path):
    audio, cues = outputs_for(script_path)
    if not (audio.is_file() and cues.is_file()):
        return False
    src_mtime = script_path.stat().st_mtime
    return audio.stat().st_mtime >= src_mtime and cues.stat().st_mtime >= src_mtime


class AuthError(Exception):
    """Raised when ElevenLabs rejects the API key; no point trying further files."""


def describe_api_error(err):
    """Turn an elevenlabs ApiError into a short human-readable line."""
    detail = err.body.get("detail") if isinstance(err.body, dict) else None
    if isinstance(detail, dict):
        message = detail.get("message") or detail.get("status") or str(detail)
    elif detail:
        message = str(detail)
    else:
        message = str(err.body) if err.body else "no details"
    return f"ElevenLabs API error {err.status_code}: {message}"


def process_script(client, input_path, dry_run):
    """Generate audio + cue sheet for one broadcast_N.txt. Returns True on success.

    Raises AuthError if the API key is rejected.
    """
    output_path, cues_path = outputs_for(input_path)

    lines = parse_script(input_path)
    if not lines:
        print(f"error: no dialogue lines found in {input_path}", file=sys.stderr)
        return False

    batches = batch_lines(lines, MAX_CHARS_PER_REQUEST)
    total_chars = sum(len(l.text) for l in lines)
    total_cues = sum(len(l.cues) for l in lines)
    print(f"{input_path.name}: {len(lines)} lines, {total_chars} characters, {total_cues} cue(s), "
          f"{len(batches)} request(s) -> {output_path.name}")

    if dry_run:
        for i, batch in enumerate(batches, start=1):
            print(f"--- request {i} ({sum(len(l.text) for l in batch)} chars)")
            for line in batch:
                print(f"  {line.speaker}: {line.text[:70]}")
                for tag, off in line.cues:
                    print(f"      cue [{tag}] at char {off}: ...{line.text[max(0, off-25):off]}|{line.text[off:off+25]}...")
        return True

    from elevenlabs import DialogueInput
    from elevenlabs.core.api_error import ApiError
    from pydub import AudioSegment

    final_audio = AudioSegment.empty()
    cues = []
    line_records = []
    for i, batch in enumerate(batches, start=1):
        print(f"  Generating request {i}/{len(batches)} ({len(batch)} lines)...")
        try:
            response = client.text_to_dialogue.convert_with_timestamps(
                model_id=MODEL_ID,
                inputs=[DialogueInput(text=line.text, voice_id=VOICES[line.speaker]) for line in batch],
            )
        except ApiError as err:
            message = describe_api_error(err)
            if err.status_code == 401:
                raise AuthError(message) from None
            print(f"error: {message}", file=sys.stderr)
            if err.status_code == 402:
                print("  Your ElevenLabs plan appears to be out of credits.", file=sys.stderr)
            elif err.status_code == 429:
                print("  Rate limited or too many concurrent requests; wait a moment and re-run.", file=sys.stderr)
            print(f"  {input_path.name} not written; fix the problem and re-run.", file=sys.stderr)
            return False
        audio_bytes = base64.b64decode(response.audio_base_64)
        segment = AudioSegment.from_file(io.BytesIO(audio_bytes), format="mp3")
        cues.extend(resolve_cues(batch, response, offset_ms=len(final_audio)))
        line_records.extend(line_boundaries(batch, response, offset_ms=len(final_audio)))
        final_audio += segment

    final_audio.export(output_path, format="mp3")
    print(f"  Wrote {output_path} ({output_path.stat().st_size:,} bytes, {len(final_audio) / 1000:.1f}s)")

    cue_sheet = {
        "audio": output_path.name,
        "duration_ms": len(final_audio),
        "cues": cues,
        "lines": line_records,
    }
    with open(cues_path, "w", encoding="utf-8") as f:
        json.dump(cue_sheet, f, indent=2)
    print(f"  Wrote {cues_path} ({len(cues)} cue(s))")
    for cue in cues:
        print(f"    {cue['time_ms'] / 1000:8.2f}s  [{cue['tag']}]  line {cue['line']}")
    return True


def main(argv):
    args = [a for a in argv[1:] if not a.startswith("--")]
    flags = {a for a in argv[1:] if a.startswith("--")}
    dry_run = "--dry-run" in flags
    force = "--force" in flags
    unknown = flags - {"--dry-run", "--force"}
    if unknown:
        print(f"error: unknown option(s): {' '.join(sorted(unknown))}", file=sys.stderr)
        return 2

    if len(args) != 1:
        print(__doc__, file=sys.stderr)
        return 2

    game_dir = Path(args[0])
    if not game_dir.is_dir():
        print(f"error: not a directory: {game_dir}", file=sys.stderr)
        return 1

    scripts = find_scripts(game_dir)
    if not scripts:
        print(f"error: no broadcast_N.txt files found in {game_dir}", file=sys.stderr)
        return 1

    todo = []
    for n, path in scripts:
        if not force and not dry_run and is_up_to_date(path):
            print(f"{path.name}: up to date, skipping (use --force to regenerate)")
            continue
        todo.append(path)

    if not todo:
        print("Nothing to do.")
        return 0

    client = None
    if not dry_run:
        load_dotenv()
        api_key = os.environ.get("ELEVENLABS_API_KEY")
        if not api_key:
            print("error: ELEVENLABS_API_KEY is not set (put it in .env or the environment)", file=sys.stderr)
            return 1
        from elevenlabs import ElevenLabs
        client = ElevenLabs(api_key=api_key)

    failures = 0
    for path in todo:
        try:
            if not process_script(client, path, dry_run):
                failures += 1
        except AuthError as err:
            print(f"error: {err}", file=sys.stderr)
            print("  Your ELEVENLABS_API_KEY was rejected. It may have expired or been revoked.", file=sys.stderr)
            print("  Update it in .env (or the environment) and re-run; nothing was written.", file=sys.stderr)
            return 1

    print(f"Done: {len(todo) - failures} processed, {failures} failed, {len(scripts) - len(todo)} skipped")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
