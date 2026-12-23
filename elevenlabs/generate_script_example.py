import json
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

client = OpenAI()

BROADCAST_PROMPT = Path(
    "prompts/broadcast_prompt.txt"
).read_text()

CEDAR_RAPIDS = Path(
    "teams/cedar_rapids.json"
).read_text()

FORT_WAYNE = Path(
    "teams/fort_wayne.json"
).read_text()

STATIC_PROMPT = f"""
{BROADCAST_PROMPT}

TEAM ROSTERS

{CEDAR_RAPIDS}

{FORT_WAYNE}
"""


def generate_broadcast(csv_data, game_state):

    dynamic_prompt = f"""
CURRENT GAME STATE

{json.dumps(game_state, indent=2)}

HALF-INNING CSV

{csv_data}
"""

    response = client.responses.create(
        model="gpt-5-mini",
        instructions=STATIC_PROMPT,
        input=dynamic_prompt,
        prompt_cache_key="baseball-broadcast-v1",
    )

    usage = response.usage

    print(f"Input tokens:  {usage.input_tokens}")
    print(
        f"Cached tokens: "
        f"{usage.input_tokens_details.cached_tokens}"
    )
    print(f"Output tokens: {usage.output_tokens}")

    return response.output_text


game_state = json.loads(
    Path("games/game_state.json").read_text()
)

csv_data = Path("innings/top_7.csv").read_text()

script = generate_broadcast(csv_data, game_state)

Path("scripts/top_7.txt").write_text(script)    