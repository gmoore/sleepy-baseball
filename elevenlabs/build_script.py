#!/usr/bin/env python3
"""Send a built prompt to OpenAI and save the generated broadcast script.

Usage:
    python build_script.py --directory GAME_DIR --prompt PROMPT_FILE [--output NAME] [--model MODEL] [--force]

Reads PROMPT_FILE (normally the output of build_prompt.py), sends it to the OpenAI Responses
API, and writes the returned script to GAME_DIR/broadcast_0.txt. Prints token usage.

The API key is read from OPENAI_API_KEY. A .env file next to this script, or in any parent
directory, is loaded first.
"""

import argparse
import os
import re
import sys
from pathlib import Path

from dotenv import load_dotenv

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_MODEL = "gpt-5.4-mini"
DEFAULT_OUTPUT = "broadcast_0.txt"
PROMPT_CACHE_KEY = "baseball-broadcast-v1"
SPEAKER_RE = re.compile(r"^(WALT|FRITZ):")


def load_env():
    """Load .env from the script directory upward; nearer files take precedence."""
    for d in (SCRIPT_DIR, *SCRIPT_DIR.parents):
        env = d / ".env"
        if env.is_file():
            load_dotenv(env, override=False)


def check_script(text):
    """Return a list of nonempty lines that don't start with WALT: or FRITZ:."""
    return [line for line in text.splitlines() if line.strip() and not SPEAKER_RE.match(line)]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--directory", required=True, help="game directory to write the script into")
    ap.add_argument("--prompt", required=True, help="prompt file to send (e.g. half_inning_prompt.md)")
    ap.add_argument("--output", default=DEFAULT_OUTPUT, help=f"output file name (default: {DEFAULT_OUTPUT})")
    ap.add_argument("--model", default=DEFAULT_MODEL, help=f"OpenAI model (default: {DEFAULT_MODEL})")
    ap.add_argument("--force", action="store_true", help="overwrite the output file if it exists")
    args = ap.parse_args(argv)

    game_dir = Path(args.directory)
    if not game_dir.is_dir():
        ap.error(f"not a directory: {game_dir}")
    prompt_path = Path(args.prompt)
    if not prompt_path.is_file():
        ap.error(f"prompt file not found: {prompt_path}")
    out_path = game_dir / args.output
    if out_path.exists() and not args.force:
        ap.error(f"{out_path} already exists (use --force to overwrite)")

    load_env()
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        print("error: OPENAI_API_KEY is not set (put it in .env or the environment)", file=sys.stderr)
        return 1

    from openai import OpenAI

    prompt = prompt_path.read_text(encoding="utf-8")
    print(f"Sending {prompt_path} ({len(prompt):,} chars) to {args.model}...")

    # Ask for gzip only. Some environments have an old brotlipy package shadowing
    # the brotli module, which breaks response decoding in the bundled HTTP client.
    client = OpenAI(api_key=api_key, default_headers={"Accept-Encoding": "gzip, deflate"})
    response = client.responses.create(
        model=args.model,
        input=prompt,
        prompt_cache_key=PROMPT_CACHE_KEY,
    )

    usage = response.usage
    if usage is not None:
        cached = getattr(getattr(usage, "input_tokens_details", None), "cached_tokens", 0) or 0
        print(f"Input tokens:  {usage.input_tokens:,}  (cached: {cached:,})")
        print(f"Output tokens: {usage.output_tokens:,}")

    script = (response.output_text or "").strip() + "\n"
    if not script.strip():
        print("error: model returned an empty response; nothing written", file=sys.stderr)
        return 1

    out_path.write_text(script, encoding="utf-8")
    lines = [l for l in script.splitlines() if l.strip()]
    print(f"Wrote {out_path} ({len(lines)} speaking turns)")

    bad = check_script(script)
    if bad:
        print(f"warning: {len(bad)} nonempty line(s) do not start with WALT: or FRITZ:", file=sys.stderr)
        for line in bad[:5]:
            print(f"  {line[:80]}", file=sys.stderr)
        if len(bad) > 5:
            print(f"  ... and {len(bad) - 5} more", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
