#!/usr/bin/env python3
"""Build a script-generation prompt for one half-inning.

Usage:
    python build_prompt.py --directory GAME_DIR --inning CSV --batting TEAM.json --defense TEAM.json

Takes script_generation_prompt.md (next to this script), fills in two sections, and writes the
result into GAME_DIR:

  * "## 21. TEAM DEFINITIONS" receives the batting and defensive team definitions rendered
    as markdown from the JSON files in teams/.
  * "## 22. PLAY BY PLAY CSV" receives the contents of the half-inning CSV verbatim. The CSV
    should already be translated by translate_inning.py; a warning is printed if the @Bat
    column does not match the batting team's team_id.

The output file is named after the CSV, minus a "_translated" suffix:
half_inning_translated.csv -> half_inning_prompt.md. Use --output to choose a different name.
"""

import argparse
import csv
import io
import json
import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_TEMPLATE = SCRIPT_DIR / "script_generation_prompt.md"
TEAMS_DIR = SCRIPT_DIR / "teams"

TEAM_HEADING = "## 21. TEAM DEFINITIONS"
CSV_HEADING = "## 22. PLAY BY PLAY CSV"
AT_BAT_COLUMN = "@Bat"


# --------------------------------------------------------------------------- team markdown

def player_name(p):
    """'Frank Donnelly' + nickname 'Red' -> 'Frank "Red" Donnelly'."""
    name = p.get("name")
    nick = p.get("nickname")
    if not name:
        return "*(pitcher's slot)*"
    if nick:
        first, _, rest = name.partition(" ")
        return f'{first} "{nick}" {rest}'.strip() if rest else f'{name} "{nick}"'
    return name


def player_line(p):
    pos = p.get("position")
    return f"- {player_name(p)}" + (f" ({pos})" if pos else "")


def title_case_key(key):
    return key.replace("_", " ").capitalize()


def render_value(value, indent=0):
    """Generic JSON -> markdown for keys the renderer doesn't know specifically."""
    pad = "  " * indent
    lines = []
    if isinstance(value, dict):
        for k, v in value.items():
            if isinstance(v, (dict, list)):
                lines.append(f"{pad}- {title_case_key(k)}:")
                lines.extend(render_value(v, indent + 1))
            elif v is not None:
                lines.append(f"{pad}- {title_case_key(k)}: {v}")
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, (dict, list)):
                lines.extend(render_value(item, indent))
            else:
                lines.append(f"{pad}- {item}")
    else:
        lines.append(f"{pad}{value}")
    return lines


KNOWN_KEYS = {
    "team_id", "name", "short_name", "city", "state",
    "default_batting_order", "starting_pitchers", "relief_pitchers", "reserve_players",
    "home_ballpark", "radio_station",
}


def render_team(team, role):
    out = []
    team_id = team.get("team_id", "?")
    out.append(f"### {team.get('name', team_id)} ({team_id}) — {role}")
    out.append("")
    if team.get("short_name"):
        out.append(f"- Short name: {team['short_name']}")
    if team.get("city") or team.get("state"):
        out.append(f"- Home: {', '.join(x for x in (team.get('city'), team.get('state')) if x)}")
    out.append(f"- Team ID: {team_id}")
    out.append("")

    order = team.get("default_batting_order") or []
    if order:
        out.append("#### Default batting order")
        out.append("")
        out.append("| Order | Player | Position |")
        out.append("|-------|--------|----------|")
        for p in sorted(order, key=lambda x: x.get("order", 0)):
            out.append(f"| {p.get('order', '')} | {player_name(p)} | {p.get('position', '')} |")
        out.append("")

    for key, title in (("starting_pitchers", "Starting pitchers"),
                       ("relief_pitchers", "Relief pitchers"),
                       ("reserve_players", "Reserve players")):
        players = team.get(key) or []
        if players:
            out.append(f"#### {title}")
            out.append("")
            out.extend(player_line(p) for p in players)
            out.append("")

    park = team.get("home_ballpark")
    if park:
        out.append("#### Home ballpark")
        out.append("")
        out.append(f"- Name: {park.get('name', '')}")
        loc = ", ".join(x for x in (park.get("city"), park.get("state")) if x)
        if loc:
            out.append(f"- Location: {loc}")
        if park.get("features"):
            out.append("- Features:")
            out.extend(f"  - {f}" for f in park["features"])
        atmo = park.get("atmosphere")
        if atmo:
            out.append("- Atmosphere:")
            out.extend(render_value(atmo, 1))
        extra = {k: v for k, v in park.items()
                 if k not in {"name", "city", "state", "features", "atmosphere"} and v is not None}
        out.extend(render_value(extra))
        out.append("")

    station = team.get("radio_station")
    if station:
        out.append("#### Radio station")
        out.append("")
        out.append(f"- Call sign: {station.get('call_sign', '')}")
        freq = " ".join(str(x) for x in (station.get("frequency"), station.get("band")) if x)
        if freq:
            out.append(f"- Frequency: {freq}")
        if station.get("spoken_frequency"):
            out.append(f"- Spoken frequency: {station['spoken_frequency']}")
        if station.get("station_identification"):
            out.append(f"- Station identification: {station['station_identification']}")
        extra = {k: v for k, v in station.items()
                 if k not in {"call_sign", "frequency", "band", "spoken_frequency", "station_identification"}
                 and v is not None}
        out.extend(render_value(extra))
        out.append("")

    extra = {k: v for k, v in team.items() if k not in KNOWN_KEYS and v is not None}
    if extra:
        out.append("#### Additional information")
        out.append("")
        out.extend(render_value(extra))
        out.append("")

    return "\n".join(out).rstrip() + "\n"


# --------------------------------------------------------------------------- csv

def check_at_bat(csv_text, team_id):
    """Return the set of @Bat values that differ from team_id (empty if the CSV is translated)."""
    rows = list(csv.reader(io.StringIO(csv_text)))
    if not rows:
        return set()
    header = [h.strip().lower() for h in rows[0]]
    if AT_BAT_COLUMN.lower() not in header:
        return set()
    col = header.index(AT_BAT_COLUMN.lower())
    return {row[col].strip() for row in rows[1:] if len(row) > col and row[col].strip() != team_id}


# --------------------------------------------------------------------------- template

def inject_section(template, heading, body):
    """Replace whatever follows `heading` (up to the next '## ' heading or EOF) with body."""
    pattern = re.compile(r"^" + re.escape(heading) + r"[ \t]*$", re.MULTILINE)
    m = pattern.search(template)
    if not m:
        raise ValueError(f"heading not found in template: {heading}")
    rest = template[m.end():]
    nxt = re.search(r"^## ", rest, re.MULTILINE)
    section_end = m.end() + (nxt.start() if nxt else len(rest))
    return template[:m.end()] + "\n\n" + body.rstrip("\n") + "\n\n" + template[section_end:]


def resolve_team(arg):
    """Accept a bare file name from teams/, or a path."""
    p = Path(arg)
    if p.is_file():
        return p
    candidate = TEAMS_DIR / arg
    if candidate.is_file():
        return candidate
    if not arg.endswith(".json") and (TEAMS_DIR / f"{arg}.json").is_file():
        return TEAMS_DIR / f"{arg}.json"
    raise FileNotFoundError(f"team file not found: {arg} (looked in {TEAMS_DIR})")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--directory", required=True, help="game directory to write the prompt into")
    ap.add_argument("--inning", required=True, help="half-inning CSV file")
    ap.add_argument("--batting", required=True, help="batting team JSON (name in teams/ or a path)")
    ap.add_argument("--defense", required=True, help="defensive team JSON (name in teams/ or a path)")
    ap.add_argument("--template", default=DEFAULT_TEMPLATE, type=Path,
                    help="prompt template (default: script_generation_prompt.md next to this script)")
    ap.add_argument("--output", help="output file name (default: <csv stem>_prompt.md in --directory)")
    args = ap.parse_args(argv)

    game_dir = Path(args.directory)
    if not game_dir.is_dir():
        ap.error(f"not a directory: {game_dir}")
    inning_path = Path(args.inning)
    if not inning_path.is_file():
        ap.error(f"inning CSV not found: {inning_path}")
    if not args.template.is_file():
        ap.error(f"template not found: {args.template}")
    try:
        batting_path = resolve_team(args.batting)
        defense_path = resolve_team(args.defense)
    except FileNotFoundError as e:
        ap.error(str(e))

    batting = json.loads(batting_path.read_text(encoding="utf-8"))
    defense = json.loads(defense_path.read_text(encoding="utf-8"))
    team_id = batting.get("team_id")
    if not team_id:
        ap.error(f"{batting_path} has no team_id")
    if team_id == defense.get("team_id"):
        ap.error("batting and defense are the same team")

    template = args.template.read_text(encoding="utf-8")

    team_md = render_team(batting, "Batting") + "\n" + render_team(defense, "Defense")
    csv_text = inning_path.read_text(encoding="utf-8")
    foreign = check_at_bat(csv_text, team_id)
    if foreign:
        print(f"warning: {AT_BAT_COLUMN} contains {', '.join(sorted(foreign))} rather than {team_id}; "
              f"did you run translate_inning.py first?", file=sys.stderr)

    try:
        result = inject_section(template, TEAM_HEADING, team_md)
        result = inject_section(result, CSV_HEADING, csv_text)
    except ValueError as e:
        ap.error(str(e))

    stem = re.sub(r"_translated$", "", inning_path.stem)
    out_name = args.output or f"{stem}_prompt.md"
    out_path = game_dir / out_name
    out_path.write_text(result, encoding="utf-8")

    row_count = max(0, len(csv_text.strip().splitlines()) - 1)
    print(f"Batting: {batting.get('name')} ({team_id})  from {batting_path.name}")
    print(f"Defense: {defense.get('name')} ({defense.get('team_id')})  from {defense_path.name}")
    print(f"CSV:     {inning_path} ({row_count} rows)")
    print(f"Wrote {out_path} ({out_path.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
