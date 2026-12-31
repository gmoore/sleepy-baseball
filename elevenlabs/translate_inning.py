#!/usr/bin/env python3
"""Translate a real play-by-play CSV into the fictional teams' players.

Usage:
    python translate_inning.py --directory GAME_DIR --inning CSV --batting TEAM.json --defense TEAM.json
                               [--first-slot N] [--pitcher NAME] [--batting-pitcher NAME] [--output NAME]

Rewrites the half-inning CSV so that:

  * @Bat holds the batting team's team_id.
  * Batter names are replaced by the batting team's default batting order, assigned in order
    of first appearance starting at --first-slot (default 1) and wrapping after the ninth.
  * Pitcher names are replaced by the defensive team's pitchers. The first pitcher seen becomes
    --pitcher (default: the team's first starting pitcher); any later pitcher takes the next
    relief pitcher in roster order.
  * Abbreviated names inside Play Description ("V. Coleman to 2B") are rewritten to match.
  * Baserunning rows (caught stealing, pickoffs, wild pitches, and any row whose batter is
    the same as the next row's) get an explicit "BASERUNNING EVENT" prefix stating the out
    number and that the at-bat continues, so the script LLM cannot mistake them for
    duplicates of the plate appearance that follows.

Writes <csv stem>_translated.csv and <csv stem>_mapping.json into GAME_DIR.
"""

import argparse
import csv
import io
import json
import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
TEAMS_DIR = SCRIPT_DIR / "teams"

COL_AT_BAT = "@Bat"
COL_BATTER = "Batter"
COL_PITCHER = "Pitcher"
COL_DESC = "Play Description"
COL_OUT = "Out"
COL_RO = "R/O"

# Play descriptions that are baserunning events rather than the batter's plate appearance.
BASERUNNING_RE = re.compile(
    r"caught stealing|picked off|pickoff|stolen base|steals|wild pitch|passed ball|balk"
    r"|defensive indifference",
    re.IGNORECASE,
)

# "V. Coleman", "J. DeLeón", "D. Van Horn"
ABBREV_RE = re.compile(r"\b[A-Z]\. [A-Z][\w'’-]+(?: [A-Z][\w'’-]+)?")


def resolve_team(arg):
    p = Path(arg)
    if p.is_file():
        return p
    for cand in (TEAMS_DIR / arg, TEAMS_DIR / f"{arg}.json"):
        if cand.is_file():
            return cand
    raise FileNotFoundError(f"team file not found: {arg} (looked in {TEAMS_DIR})")


def abbreviate(full_name):
    """'Vince Coleman' -> 'V. Coleman'; 'Dutch Van Horn' -> 'D. Van Horn'."""
    first, _, rest = full_name.strip().partition(" ")
    return f"{first[0]}. {rest}" if rest else full_name


def find_col(header, name):
    for i, h in enumerate(header):
        if h.strip().lower() == name.lower():
            return i
    return None


class Roster:
    """Hands out fictional players from a team definition."""

    def __init__(self, team, first_slot, pitcher_name, own_pitcher_name):
        self.team = team
        self.team_id = team["team_id"]
        order = sorted(team.get("default_batting_order") or [], key=lambda p: p.get("order", 0))
        if len(order) != 9:
            raise ValueError(f"{self.team_id}: default_batting_order must have 9 entries, has {len(order)}")
        self.order = order
        self.next_slot = first_slot
        self.own_pitcher = own_pitcher_name  # fills the pitcher's slot when this team bats
        starters = [p["name"] for p in team.get("starting_pitchers") or []]
        relievers = [p["name"] for p in team.get("relief_pitchers") or []]
        self.pitcher_pool = [pitcher_name or (starters[0] if starters else None)] + relievers
        self.pitcher_pool = [p for p in self.pitcher_pool if p]
        self.pitchers_used = 0

    def all_names(self):
        names = {p["name"] for p in self.order if p.get("name")}
        for key in ("starting_pitchers", "relief_pitchers", "reserve_players"):
            names.update(p["name"] for p in self.team.get(key) or [] if p.get("name"))
        return names

    def next_batter(self):
        slot = self.next_slot
        self.next_slot = slot % 9 + 1
        entry = self.order[slot - 1]
        name = entry.get("name") or self.own_pitcher
        if not name:
            raise ValueError(f"{self.team_id}: slot {slot} has no name and no pitcher is assigned; use --batting-pitcher")
        return slot, name, entry.get("position")

    def next_pitcher(self):
        if self.pitchers_used >= len(self.pitcher_pool):
            raise ValueError(f"{self.team_id}: ran out of pitchers after {self.pitchers_used}")
        name = self.pitcher_pool[self.pitchers_used]
        self.pitchers_used += 1
        return name


def validate_name(name, roster, what):
    if name and name not in roster.all_names():
        raise ValueError(f"{what} {name!r} is not on the {roster.team_id} roster")


def translate(csv_text, batting, defense, source_team_default=None):
    """Return (translated_csv_text, mapping_dict, warnings)."""
    rows = list(csv.reader(io.StringIO(csv_text)))
    if not rows:
        raise ValueError("CSV is empty")
    header = rows[0]
    cols = {name: find_col(header, name) for name in (COL_AT_BAT, COL_BATTER, COL_PITCHER, COL_DESC)}
    missing = [n for n, i in cols.items() if i is None]
    if missing:
        raise ValueError(f"CSV is missing column(s): {', '.join(missing)}")
    col_out = find_col(header, COL_OUT)
    col_ro = find_col(header, COL_RO)

    batters = {}    # source full name -> {"slot", "name", "position"}
    pitchers = {}   # source full name -> fictional name
    source_teams = set()
    warnings = []

    # Pass 1: assign players in order of first appearance.
    for row in rows[1:]:
        if len(row) <= max(cols.values()):
            continue
        source_teams.add(row[cols[COL_AT_BAT]].strip())
        b = row[cols[COL_BATTER]].strip()
        if b and b not in batters:
            slot, name, pos = batting.next_batter()
            batters[b] = {"slot": slot, "name": name, "position": pos}
        p = row[cols[COL_PITCHER]].strip()
        if p and p not in pitchers:
            pitchers[p] = defense.next_pitcher()

    # Build text replacements: full names and abbreviated forms, longest first.
    subs = {}
    for src, info in batters.items():
        subs[src] = info["name"]
        subs[abbreviate(src)] = abbreviate(info["name"])
    for src, dst in pitchers.items():
        subs[src] = dst
        subs[abbreviate(src)] = abbreviate(dst)
    pattern = re.compile("|".join(re.escape(k) for k in sorted(subs, key=len, reverse=True)))

    def substitute(text):
        return pattern.sub(lambda m: subs[m.group(0)], text) if subs else text

    # Fictional abbreviated names, used to blank out known names before scanning for leftovers.
    known_abbrevs = sorted({abbreviate(n) for n in subs.values()}, key=len, reverse=True)
    known_pattern = re.compile("|".join(re.escape(k) for k in known_abbrevs)) if known_abbrevs else None

    # Pass 2: rewrite cells.
    for lineno, row in enumerate(rows[1:], start=2):
        if len(row) <= max(cols.values()):
            warnings.append(f"line {lineno}: too few columns, left unchanged")
            continue
        row[cols[COL_AT_BAT]] = batting.team_id
        row[cols[COL_BATTER]] = substitute(row[cols[COL_BATTER]])
        row[cols[COL_PITCHER]] = substitute(row[cols[COL_PITCHER]])
        desc = substitute(row[cols[COL_DESC]])
        row[cols[COL_DESC]] = desc
        for m in ABBREV_RE.finditer(known_pattern.sub("", desc) if known_pattern else desc):
            warnings.append(f"line {lineno}: unmapped name {m.group(0)!r} in play description")

    # Pass 3: flag baserunning events so they cannot be read as duplicate plate appearances.
    data = [r for r in rows[1:] if len(r) > max(cols.values())]
    annotated = 0
    for i, row in enumerate(data):
        batter = row[cols[COL_BATTER]].strip()
        desc = row[cols[COL_DESC]].strip()
        same_batter_next = i + 1 < len(data) and data[i + 1][cols[COL_BATTER]].strip() == batter
        if not (same_batter_next or BASERUNNING_RE.search(desc)):
            continue
        outs_before = None
        if col_out is not None and len(row) > col_out:
            try:
                outs_before = int(row[col_out].strip())
            except ValueError:
                pass
        outs_made = row[col_ro].upper().count("O") if col_ro is not None and len(row) > col_ro else 0
        if outs_made and outs_before is not None:
            nums = [str(outs_before + k) for k in range(1, outs_made + 1)]
            out_text = f"Out number {' and '.join(nums)} of the half-inning."
        elif outs_made:
            out_text = "An out is recorded."
        else:
            out_text = "No out is recorded."
        continues = "the at-bat continues" if same_batter_next else "the at-bat does not resolve on this row"
        row[cols[COL_DESC]] = (f"BASERUNNING EVENT, not a plate appearance, during {batter}'s at-bat: "
                               f"{desc}. {out_text} {batter} remains at the plate; {continues}.")
        annotated += 1

    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows(rows)

    mapping = {
        "batting_team": batting.team_id,
        "defense_team": defense.team_id,
        "source_team": {t: batting.team_id for t in sorted(source_teams) if t},
        "batters": batters,
        "pitchers": pitchers,
        "next_slot": batting.next_slot,
        "baserunning_rows_annotated": annotated,
    }
    return buf.getvalue(), mapping, warnings


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--directory", required=True, help="game directory to write outputs into")
    ap.add_argument("--inning", required=True, help="half-inning CSV with real player names")
    ap.add_argument("--batting", required=True, help="batting team JSON (name in teams/ or a path)")
    ap.add_argument("--defense", required=True, help="defensive team JSON (name in teams/ or a path)")
    ap.add_argument("--first-slot", type=int, default=1, help="lineup slot of the first batter (default: 1)")
    ap.add_argument("--pitcher", help="defensive team's pitcher (default: first starting pitcher)")
    ap.add_argument("--batting-pitcher", help="batting team's pitcher, used if the ninth slot comes up "
                                              "(default: first starting pitcher)")
    ap.add_argument("--output", help="output CSV name (default: <csv stem>_translated.csv)")
    args = ap.parse_args(argv)

    game_dir = Path(args.directory)
    if not game_dir.is_dir():
        ap.error(f"not a directory: {game_dir}")
    inning_path = Path(args.inning)
    if not inning_path.is_file():
        ap.error(f"inning CSV not found: {inning_path}")
    if not 1 <= args.first_slot <= 9:
        ap.error("--first-slot must be between 1 and 9")
    try:
        batting_path = resolve_team(args.batting)
        defense_path = resolve_team(args.defense)
    except FileNotFoundError as e:
        ap.error(str(e))

    batting_team = json.loads(batting_path.read_text(encoding="utf-8"))
    defense_team = json.loads(defense_path.read_text(encoding="utf-8"))
    if batting_team.get("team_id") == defense_team.get("team_id"):
        ap.error("batting and defense are the same team")

    try:
        bat_starters = batting_team.get("starting_pitchers") or []
        batting = Roster(batting_team, args.first_slot, None,
                         args.batting_pitcher or (bat_starters[0]["name"] if bat_starters else None))
        defense = Roster(defense_team, 1, args.pitcher, None)
        if args.pitcher:
            validate_name(args.pitcher, defense, "--pitcher")
        if args.batting_pitcher:
            validate_name(args.batting_pitcher, batting, "--batting-pitcher")
        out_csv, mapping, warnings = translate(inning_path.read_text(encoding="utf-8"), batting, defense)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    out_name = args.output or f"{inning_path.stem}_translated.csv"
    out_path = game_dir / out_name
    map_path = game_dir / f"{inning_path.stem}_mapping.json"
    out_path.write_text(out_csv, encoding="utf-8")
    map_path.write_text(json.dumps(mapping, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(f"Batting: {batting_team.get('name')} ({batting.team_id}), first slot {args.first_slot}")
    for src, info in mapping["batters"].items():
        print(f"  {info['slot']}. {src:22s} -> {info['name']}")
    print(f"Defense: {defense_team.get('name')} ({defense.team_id})")
    for src, dst in mapping["pitchers"].items():
        print(f"  P  {src:22s} -> {dst}")
    if mapping["baserunning_rows_annotated"]:
        print(f"Baserunning events annotated: {mapping['baserunning_rows_annotated']}")
    for w in warnings:
        print(f"warning: {w}", file=sys.stderr)
    print(f"Wrote {out_path}")
    print(f"Wrote {map_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
