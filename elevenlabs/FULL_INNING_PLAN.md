# Plan: from half-innings to full innings and games

Status: proposal for review. Nothing here is implemented yet.

## Goal

Process a Baseball Reference play-by-play export covering a full inning, several
innings, or a whole game, and produce one continuous mixed broadcast. Keep the
half-inning as the unit of generation so the existing scripts keep working on their own,
and add deterministic steps around them for splitting, carrying state forward, and
joining the result.

## Input: the raw export

The export has three kinds of rows:

| Row type | How to recognise it | Example |
|----------|--------------------|---------|
| Banner | First cell does not match `^[tb]\d+$` and contains "of the"; same text repeated across all columns | `Top of the 1st Red Sox Batting Tied 0-0 Tigers' Phil Regan facing 1-2-3` |
| Play | First cell matches `^[tb]\d+$` | `t1,0-0,0,---,,O,BOS,Chuck Schilling,Phil Regan,-2%,48%,Strikeout` |
| Summary | Empty `Inn` cell, text in the trailing columns | `0 runs 0 hits 0 errors 1 LOB. Red Sox 0 Tigers 0.` |

Only play rows go to the translator and the LLM. Banner and summary rows are not noise:
they carry the inning, batting team, score before and after, pitcher, lineup slots due
up, and the runs/hits/errors/LOB line. They supply nearly all the "game state" we
otherwise would have to derive.

Older games (pre-1988) have an empty `Pit(cnt)` column. The template's pitch-by-pitch
rules assume a sequence is present. Decide early whether to support the no-sequence
case in the prompt or restrict to games with full pitch data.

## Pipeline

```
game.csv
  │  1. split_game.py            (new)
  ├─ half_00_t1.csv, half_01_b1.csv, ...      play rows only
  ├─ half_00_t1.json, half_01_b1.json, ...    sidecar metadata from banner + summary
  └─ manifest.json                             ordered halves, away/home abbreviations
  │  2. translate_inning.py      (per half; reads and updates per-team state)
  ├─ half_NN_*_translated.csv, half_NN_*_mapping.json
  └─ team_CRM.json, team_FWF.json              batter mapping, next slot, pitchers
  │  3. build_prompt.py          (per half; previous script as context, changeover flags)
  └─ half_NN_*_prompt.md
  │  4. build_script.py          (per half)
  └─ broadcast_NN.txt
  │  5. tts_dialogue.py          (unchanged)
  └─ broadcast_NN.mp3, broadcast_NN.cues.json
  │  6. stitch_segments.py       (new)
  └─ game.mp3, game.cues.json                  cues and lines offset, inning-break gaps
  │  7. mix_effects.py           (runs on the stitched sheet)
  └─ game_mixed.mp3
```

Steps 2 through 4 repeat per half. A driver script (`run_game.py` or similar) loops over
the manifest and issues the per-half commands so the alternation of batting and defense
is never done by hand.

## Step details

### 1. split_game.py (new)

- Arguments: `--directory`, `--game CSV`, optional `--innings 7` or `--innings 7-9` to
  limit the range.
- Walk the file once. Start a new half whenever the `Inn` value changes. Write the
  original header plus play rows to `half_NN_<inn>.csv`, zero-padded so files sort in
  order.
- Parse the banner and summary into `half_NN_<inn>.json`: inning number, top/bottom,
  batting abbreviation, score before, pitcher, due-up slots, and after the half the
  runs, hits, errors, LOB, and score after.
- Write `manifest.json`: the ordered list of halves, and the away and home abbreviations
  (away is whatever appears in top-half rows).

### 2. translate_inning.py (extend)

- Today it starts fresh each run. Add per-team persistence so a team batting again in a
  later inning keeps its name assignments and resumes its lineup at the right slot.
- Read `team_<ID>.json` from the game directory if present; write it back after each
  half. Contents are what the mapping file already holds: batter mapping, pitcher
  mapping, `next_slot`.
- Take `--first-slot` from the sidecar's due-up slots when the driver supplies it. The
  flag stays for manual use.
- Pitching changes are already detected by a new name in the Pitcher column and keep
  working across halves because the pitcher mapping persists.

### 3. build_prompt.py (extend)

- Add `--previous FILE` to inject the preceding half's finished script as context, with
  an instruction to continue from it: no re-introduction of the game, no repeated recap.
- Add `--home TEAM` so the ballpark and radio station come from the home team rather
  than whichever team happens to have them in its JSON.
- Add changeover flags, set by the driver from the manifest and sidecars:
  `--begins-game`, `--station-id`, `--score-before A-B`, `--ends-inning`,
  `--ends-game`. Each injects a short line into a new "BROADCAST CONTEXT" section.
- Keep `--batting` and `--defense`. The per-half scripts still work alone for
  single-half testing.

### 4. build_script.py (small change)

- The driver passes `--output broadcast_NN.txt`. No other change.

### 5. tts_dialogue.py (no change)

Already processes every `broadcast_N.txt` in order and skips up-to-date segments.

### 6. stitch_segments.py (new)

- Concatenate `broadcast_NN.mp3` in order into `game.mp3`.
- Offset every cue and line record by the running length and write `game.cues.json`.
- Insert a configurable gap at each seam (`--break 8` seconds), longer at the end of an
  inning than between halves if wanted. The gap is a pause in the voice track, so the
  crowd bed and radio treatment run continuously through it.
- Optionally add an organ cue at each seam. This comes from the stitch step, not the LLM.

### 7. mix_effects.py (small change)

- Prefer `game.cues.json` when it exists, otherwise fall back to per-segment sheets as
  now. Alternatively fold the stitch into the mixer behind `--join`; the separate script
  is easier to inspect.

## Template changes (script_generation_prompt.md)

- Sections 16 and 17 (beginning and ending a half-inning) need variants: start of game
  versus mid-game pickup; end of a half that hands over to the other team versus end of
  an inning versus end of game.
- Station ID, sponsor mentions, and time-of-game recaps happen only when the context
  section asks for them.
- A rule for continuing from the previous script: do not re-introduce the game, the
  teams, or the announcers; do not repeat the previous half's summary.
- If supporting pre-1988 games: a rule for at-bats with no pitch sequence.

## Home/away versus batting/defense

- The driver takes `--home` and `--away` once per game and maps the export abbreviations
  to the two fictional teams.
- Batting side per half follows from the `t`/`b` prefix: away bats in the top, home in
  the bottom.
- The per-half scripts keep `--batting` and `--defense` because that is the question
  they actually answer. The prompt builder additionally needs `--home` for the venue.

## Known traps

- Score is written batting-team-first in the CSV, so the same situation reads `1-0` in
  the top and `0-1` in the bottom. The `--score-before` flag and the previous-script
  context are there to keep the model straight at the changeover.
- `build_script.py` refuses to overwrite without `--force`. The driver should respect
  that so a re-run after a failure regenerates only what is missing.
- Pinch hitters and mid-inning substitutions are assigned the next lineup slot like
  anyone else. Acceptable for now; revisit when full games expose it.
- Cue sheets generated before the `lines` data was added cannot be used with `--pause`.
  All games made under this plan will have it.

## Suggested build order

1. `split_game.py` with sidecars and manifest. Testable with no API calls.
2. Per-team persistence in `translate_inning.py`. Testable with no API calls.
3. `stitch_segments.py` and the mixer fallback. Testable on existing generated segments.
4. `build_prompt.py` flags and the template revision. First real LLM test: one full
   inning, two calls.
5. The driver script, once the per-half commands are stable.

## Example command sequence (one inning, after the above exists)

```
G=games/20270105
python split_game.py --directory $G --game $G/game.csv --innings 7
python run_game.py --directory $G --away cedar_rapids_millers.json --home fort_wayne_foundrymen.json
python tts_dialogue.py $G
python stitch_segments.py --directory $G --break 8
python mix_effects.py $G --pause 2-5 --radio --bed effects/baseball_crowd_murmur.mp3=-22
```

Where `run_game.py` performs, per half, the translate, build-prompt, and build-script
calls with the right batting/defense assignment and changeover flags.
