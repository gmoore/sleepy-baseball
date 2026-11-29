# Sleepy Baseball – ElevenLabs broadcast generator

Turns two-announcer radio scripts into MP3s using the ElevenLabs Text to Dialogue API,
then layers baseball sound effects (glove pops, bat cracks, crowd) on top at the exact
moments the scripts call for them.

Each game lives in its own directory containing numbered script segments. Two scripts,
two steps, each run against that directory:

| Step | Script | Reads | Writes |
|------|--------|-------|--------|
| 1. Generate voices | `tts_dialogue.py GAME_DIR` | `broadcast_N.txt` | `broadcast_N.mp3`, `broadcast_N.cues.json` |
| 2. Mix effects | `mix_effects.py GAME_DIR` | `broadcast_N.cues.json`, `effects/` | `broadcast_N_mixed.mp3` |

All working files stay inside the game directory. The scripts and the `effects/`
library stay here at the top level.

## Layout

```
elevenlabs/
  tts_dialogue.py
  mix_effects.py
  effects/
    baseball_glove_pop.mp3
    baseball_bat_crack.mp3
    ...
  games/
    20261129/
      broadcast_0.txt
      broadcast_1.txt
      broadcast_0.mp3            (generated)
      broadcast_0.cues.json      (generated)
      broadcast_0_mixed.mp3      (generated)
      ...
```

Segments are named `broadcast_N.txt` where N is an integer starting at 0. They are
processed in numeric order (`broadcast_2` before `broadcast_10`). Any other file in the
directory is ignored.

## Setup

```
pip install -r requirements.txt
```

You also need `ffmpeg` on your PATH (pydub uses it to decode and encode MP3).
On macOS: `brew install ffmpeg`.

Put your API key in a `.env` file in this directory (or any parent directory):

```
ELEVENLABS_API_KEY=your_key_here
```

## Writing a script segment

One utterance per line, prefixed with the speaker name and a colon. Blank lines are
ignored. Lines without a recognised speaker are skipped with a warning.

```
WALT: Schultz winds and delivers. [baseball_glove_pop] Low. Ball two.

FRITZ: [chuckles] He's having trouble finding the bottom of the zone, Walt.

WALT: Here's the pitch. [baseball_bat_crack]
```

Speakers and their ElevenLabs voices are defined in the `VOICES` table at the top of
`tts_dialogue.py`. Currently `WALT` and `FRITZ`.

### Tags

There are two kinds of bracket tags, and they are handled differently:

- **Sound-effect cues** start with `baseball_`, e.g. `[baseball_glove_pop]`,
  `[baseball_bat_crack]`, `[baseball_crowd_cheer]`. These are removed before the text is
  sent to ElevenLabs. Their position is recorded so the matching effect can be placed at
  that moment in the audio. A tag at the end of a line fires when the line finishes.
- **Delivery tags** are anything else, e.g. `[laughs]`, `[sighs]`, `[excited]`. These are
  passed straight through to the voice model as performance direction.

You can invent new cue tags at any time. The only requirement is a matching file in the
effects directory (see below).

## Step 1: Generate the voices

```
python tts_dialogue.py games/20261129
```

For each `broadcast_N.txt` this writes `broadcast_N.mp3` and `broadcast_N.cues.json` in
the same directory.

Segments whose outputs already exist and are newer than the `.txt` are skipped, so
re-running the command after adding `broadcast_3.txt` only generates the new segment.
Edit a `.txt` and it will be regenerated on the next run. To regenerate everything
regardless:

```
python tts_dialogue.py games/20261129 --force
```

To check parsing without spending credits, add `--dry-run`. It prints each line, the
request batching, and every cue with the words on either side of it:

```
python tts_dialogue.py games/20261129 --dry-run
```

Long segments are split into multiple API requests (about 4,500 characters each) and
joined automatically. Cue times account for this.

### Cue sheet format

```json
{
  "audio": "broadcast_0.mp3",
  "duration_ms": 60880,
  "cues": [
    {
      "tag": "baseball_glove_pop",
      "time_ms": 24400,
      "line": 5,
      "speaker": "WALT",
      "context": "Here's the first pitch of the inning. Fastball a little outside."
    }
  ]
}
```

`audio` is resolved relative to the cue sheet's own location. You can hand-edit
`time_ms` values, or add and remove cues, before mixing. Note that editing the `.txt`
afterwards will regenerate both files and discard those edits.

## Step 2: Mix in the effects

Put one clip per tag in `effects/`, named after the tag:

```
effects/
  baseball_glove_pop.mp3
  baseball_bat_crack.mp3
  baseball_crowd_cheer.mp3
  baseball_crowd_boo.mp3
  baseball_crowd_ambience.mp3   (optional bed, see below)
```

`.wav` is accepted as a fallback if no `.mp3` exists. Then:

```
python mix_effects.py games/20261129
```

For each `broadcast_N.cues.json` this writes `broadcast_N_mixed.mp3`. Every segment is
re-mixed on each run; mixing is local and costs nothing. Cues whose effect file is
missing are listed at the end and skipped, so you can mix before the library is complete.

The effects directory defaults to the `effects/` folder next to `mix_effects.py`, no
matter where you run the command from.

### Options

| Option | Default | Meaning |
|--------|---------|---------|
| `--effects DIR` | `effects/` beside the script | Where to look for effect clips |
| `--gain DB` | `-3` | Gain applied to every effect |
| `--tag-gain TAG=DB` | | Override gain for one tag; repeatable |
| `--offset-ms MS` | `0` | Shift every cue; negative plays effects earlier |
| `--bed FILE` | | Ambient clip looped quietly under each segment |
| `--bed-gain DB` | `-20` | Gain for the bed |
| `--fade-ms MS` | `400` | Fade applied to the bed and to effects longer than 2 s |

Example with an ambient crowd bed, quieter cheering, and effects nudged slightly early:

```
python mix_effects.py games/20261129 \
  --bed effects/baseball_crowd_ambience.mp3 --bed-gain -22 \
  --tag-gain baseball_crowd_cheer=-8 \
  --offset-ms -150
```

## Tips

- **Timing feels late?** Announcers usually react just after the sound. Try
  `--offset-ms -100` to `-200` and adjust by ear.
- **Crowd reactions** work best as longer clips (3 to 6 s); the mixer fades them in and
  out automatically.
- **Generating effects with ElevenLabs.** The SDK's `text_to_sound_effects.convert`
  endpoint can produce clips from a text prompt such as "wooden baseball bat hitting a
  ball, outdoor stadium, 1940s AM radio". Save them into `effects/` with the tag name.
- **Re-mixing is free.** Only `tts_dialogue.py` calls the paid voice API, and it skips
  segments that are already up to date. Tweak gains, offsets, or swap clips and re-run
  `mix_effects.py` as often as you like.
