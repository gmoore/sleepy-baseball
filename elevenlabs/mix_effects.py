#!/usr/bin/env python3
"""Overlay sound effects onto generated broadcasts using the cue sheets from tts_dialogue.py.

Usage:
    python mix_effects.py GAME_DIR [options]

Processes every broadcast_N.cues.json in GAME_DIR in numeric order and writes
broadcast_N_mixed.mp3 alongside it.

Options:
    --effects DIR        Directory of effect clips named <tag>.mp3
                         (default: the effects/ directory next to this script)
    --gain DB            Gain applied to every effect, in dB (default: -3)
    --tag-gain TAG=DB    Per-tag gain override, repeatable (e.g. --tag-gain baseball_crowd_cheer=-8)
    --offset-ms MS       Shift every cue by this many ms; negative plays effects earlier (default: -600)
    --bed FILE[=DB]      Ambient bed (crowd murmur, wind, PA hum) looped under each track.
                         Repeatable; each bed is looped and layered independently. An
                         optional =DB sets that bed's gain, otherwise --bed-gain applies.
    --bed-gain DB        Default gain for beds without their own =DB (default: -20)
    --fade-ms MS         Fade in/out applied to effects longer than 2s and to the bed (default: 400)
    --radio              Apply a 1940s AM-radio treatment to the finished mix: band-limit to
                         roughly 300 Hz - 3.8 kHz, midrange presence bump, heavy compression,
                         mild saturation, mono. Off by default so clean and treated mixes can
                         be compared. Tweak the chain in RADIO_FILTER_CHAIN.

Each cue's tag maps to a file by name: [baseball_glove_pop] -> effects/baseball_glove_pop.mp3
(.wav is accepted as a fallback). Missing effects are reported and skipped, so you can mix
before the whole library exists.
"""

import json
import re
import sys
from pathlib import Path

from pydub import AudioSegment

LONG_EFFECT_MS = 2000

# ffmpeg audio filter chain used by --radio. Applied to the whole mix at export time so the
# voices, effects, and crowd all sound like they came through the same transmitter.
RADIO_FILTER_CHAIN = ",".join([
    "highpass=f=300:poles=2",                              # roll off the lows
    "acompressor=threshold=-18dB:ratio=6:attack=5:release=80:makeup=2",  # broadcast limiter
    "asoftclip=type=tanh:threshold=0.8",                   # mild tube-style saturation
    "equalizer=f=2000:width_type=o:width=1:g=4",           # midrange presence bump
    "lowpass=f=3800:poles=2",                              # AM bandwidth / small speaker,
    "lowpass=f=3800:poles=2",                              # doubled for a steeper roll-off
    "aformat=channel_layouts=mono",
    "alimiter=limit=0.891:level=false",                    # keep peaks under -1 dBFS
])
DEFAULT_EFFECTS_DIR = Path(__file__).resolve().parent / "effects"
CUES_RE = re.compile(r"^broadcast_(\d+)\.cues\.json$")


def parse_args(argv):
    opts = {
        "effects": DEFAULT_EFFECTS_DIR,
        "gain": -3.0,
        "tag_gain": {},
        "offset_ms": -600,
        "beds": [],          # list of (path, gain_or_None)
        "bed_gain": -20.0,
        "fade_ms": 400,
        "radio": False,
    }
    flags = {"--radio": "radio"}
    positional = []
    i = 1
    while i < len(argv):
        a = argv[i]
        if a in flags:
            opts[flags[a]] = True
            i += 1
        elif a.startswith("--"):
            if i + 1 >= len(argv):
                print(f"error: {a} needs a value", file=sys.stderr)
                return None, None
            v = argv[i + 1]
            i += 2
            if a == "--effects":
                opts["effects"] = Path(v)
            elif a == "--gain":
                opts["gain"] = float(v)
            elif a == "--tag-gain":
                tag, _, db = v.partition("=")
                opts["tag_gain"][tag.strip("[]")] = float(db)
            elif a == "--offset-ms":
                opts["offset_ms"] = int(v)
            elif a == "--bed":
                path_str, sep, db = v.rpartition("=")
                if sep and path_str:
                    opts["beds"].append((Path(path_str), float(db)))
                else:
                    opts["beds"].append((Path(v), None))
            elif a == "--bed-gain":
                opts["bed_gain"] = float(v)
            elif a == "--fade-ms":
                opts["fade_ms"] = int(v)
            else:
                print(f"error: unknown option {a}", file=sys.stderr)
                return None, None
        else:
            positional.append(a)
            i += 1
    return positional, opts


def find_cue_sheets(game_dir):
    """Return [(n, path), ...] for every broadcast_N.cues.json in game_dir, sorted by N."""
    found = []
    for p in game_dir.iterdir():
        m = CUES_RE.match(p.name)
        if m and p.is_file():
            found.append((int(m.group(1)), p))
    return sorted(found)


class EffectLibrary:
    """Loads effect clips by tag on demand and remembers which tags have no file."""

    def __init__(self, effects_dir, fade_ms):
        self.effects_dir = effects_dir
        self.fade_ms = fade_ms
        self.cache = {}

    def get(self, tag):
        if tag not in self.cache:
            clip = None
            for ext in (".mp3", ".wav"):
                p = self.effects_dir / f"{tag}{ext}"
                if p.is_file():
                    clip = AudioSegment.from_file(p)
                    if len(clip) > LONG_EFFECT_MS:
                        clip = clip.fade_in(self.fade_ms).fade_out(self.fade_ms)
                    break
            self.cache[tag] = clip
        return self.cache[tag]


def mix_one(cues_path, library, beds, opts):
    """Mix one cue sheet. Returns (output_path, placed_count, {missing_tag: count})."""
    with open(cues_path, "r", encoding="utf-8") as f:
        sheet = json.load(f)

    audio_path = cues_path.parent / sheet["audio"]
    if not audio_path.is_file():
        print(f"error: audio file from cue sheet not found: {audio_path}", file=sys.stderr)
        return None, 0, {}

    out_path = audio_path.with_name(audio_path.stem + "_mixed.mp3")
    fade_ms = opts["fade_ms"]

    print(f"{cues_path.name}: loading {audio_path.name}...")
    mix = AudioSegment.from_file(audio_path)
    base_len = len(mix)

    for name, bed, gain in beds:
        loops = AudioSegment.empty()
        while len(loops) < base_len:
            loops += bed
        loops = loops[:base_len].fade_in(fade_ms).fade_out(fade_ms) + gain
        mix = mix.overlay(loops)
        print(f"  Bed: {name} looped {-(-base_len // len(bed))}x at {gain:+.1f} dB")

    missing = {}
    placed = 0
    for cue in sheet["cues"]:
        tag = cue["tag"]
        clip = library.get(tag)
        if clip is None:
            missing[tag] = missing.get(tag, 0) + 1
            continue

        t = max(0, cue["time_ms"] + opts["offset_ms"])
        gain = opts["tag_gain"].get(tag, opts["gain"])
        clip = clip + gain

        # Extend with silence if the clip runs past the end, so overlay doesn't truncate it.
        end = t + len(clip)
        if end > len(mix):
            mix += AudioSegment.silent(duration=end - len(mix))

        mix = mix.overlay(clip, position=t)
        placed += 1
        print(f"    {t / 1000:8.2f}s  [{tag}]  {gain:+.1f} dB  line {cue.get('line', '?')}")

    if opts["radio"]:
        mix.export(out_path, format="mp3", parameters=["-af", RADIO_FILTER_CHAIN])
    else:
        mix.export(out_path, format="mp3")
    treatment = ", radio treatment" if opts["radio"] else ""
    print(f"  Wrote {out_path} ({len(mix) / 1000:.1f}s, {placed} effect(s) placed{treatment})")
    return out_path, placed, missing


def main(argv):
    positional, opts = parse_args(argv)
    if positional is None:
        return 2
    if len(positional) != 1:
        print(__doc__, file=sys.stderr)
        return 2

    game_dir = Path(positional[0])
    if not game_dir.is_dir():
        print(f"error: not a directory: {game_dir}", file=sys.stderr)
        return 1

    if not opts["effects"].is_dir():
        print(f"error: effects directory not found: {opts['effects']}", file=sys.stderr)
        return 1

    sheets = find_cue_sheets(game_dir)
    if not sheets:
        print(f"error: no broadcast_N.cues.json files found in {game_dir} (run tts_dialogue.py first)",
              file=sys.stderr)
        return 1

    beds = []
    for path, gain in opts["beds"]:
        if not path.is_file():
            print(f"error: bed file not found: {path}", file=sys.stderr)
            return 1
        clip = AudioSegment.from_file(path)
        if len(clip) == 0:
            print(f"error: bed file is empty: {path}", file=sys.stderr)
            return 1
        beds.append((path.name, clip, opts["bed_gain"] if gain is None else gain))

    library = EffectLibrary(opts["effects"], opts["fade_ms"])
    all_missing = {}
    failures = 0
    for _, cues_path in sheets:
        out_path, _, missing = mix_one(cues_path, library, beds, opts)
        if out_path is None:
            failures += 1
        for tag, n in missing.items():
            all_missing[tag] = all_missing.get(tag, 0) + n

    print(f"Done: {len(sheets) - failures} mixed, {failures} failed")

    if all_missing:
        print("Missing effect files (cues skipped):", file=sys.stderr)
        for tag, n in sorted(all_missing.items()):
            print(f"  {opts['effects'] / (tag + '.mp3')}  ({n} cue(s))", file=sys.stderr)
        return 3
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
