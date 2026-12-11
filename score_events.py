"""
Sends the raw event list to Claude to filter for toddler-appropriateness,
rank by quality, and write short parent-friendly blurbs.
"""
import json

import anthropic

MODEL = "claude-sonnet-5-5"

EVENT_SCHEMA = {
    "type": "object",
    "properties": {
        "events": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "date": {"type": "string"},
                    "time": {"type": "string"},
                    "venue": {"type": "string"},
                    "url": {"type": "string"},
                    "blurb": {"type": "string"},
                },
                "required": ["title", "date", "time", "venue", "url", "blurb"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["events"],
    "additionalProperties": False,
}


class ScoringError(RuntimeError):
    """Claude's response couldn't be turned into a digest."""


def build_prompt(events, config, sat, sun):
    age_range = config.get("child_age_range", "toddler")
    max_events = config.get("max_events", 8)
    city, state = config["location"]["city"], config["location"]["state"]

    return f"""You are helping a parent find weekend events suitable for a
child aged {age_range}, in the Greater Boston area near {city}, {state}.
The weekend is Saturday {sat.isoformat()} and Sunday {sun.isoformat()}.

Below is a raw list of candidate events pulled from public event feeds. Many
will be irrelevant (concerts, bar events, adults-only, sports games with no
kids programming, etc). Your job:

1. Include only events in the Greater Boston area, approximately within a
   2-hour drive of {city}, {state}. Use venue city/state when available;
   exclude events clearly outside this area. Ticketmaster candidates are
   limited to an approximately {config['location']['radius']}-mile radius,
   which is a distance estimate rather than an exact drive-time limit.
2. Include only events that take place on that Saturday or Sunday.
3. Filter to only events realistically enjoyable/appropriate for a {age_range}.
4. Rank the remaining events by likely quality (novelty, hands-on/interactive,
   short/flexible time commitment, weather contingency if outdoor).
5. Return at most {max_events} events, best first. Copy title, date, time,
   venue and url from the candidate; use an empty string when one is missing.
6. For each, write a 1-2 sentence parent-facing blurb: what it is, why it
   suits a toddler, and any practical note (stroller-friendly, timed entry,
   free/paid).

If nothing qualifies, return an empty events list.

Raw events:
{json.dumps(events, indent=2)}
"""


def score(events, config, sat, sun):
    if not events:
        return []

    client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY
    message = client.beta.messages.create(
        model=MODEL,
        max_tokens=16000,
        # If a safety classifier declines, retry on a fallback model in the
        # same call instead of failing the week's digest.
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={"format": {"type": "json_schema", "schema": EVENT_SCHEMA}},
        messages=[{"role": "user", "content": build_prompt(events, config, sat, sun)}],
    )

    if message.stop_reason != "end_turn":
        raise ScoringError(
            f"Claude stopped early (stop_reason={message.stop_reason!r}); "
            "not sending a partial digest."
        )

    text = next((b.text for b in message.content if b.type == "text"), "")
    try:
        return json.loads(text)["events"]
    except (json.JSONDecodeError, KeyError) as exc:
        raise ScoringError(f"Could not parse Claude's response: {exc}\n{text}") from exc
