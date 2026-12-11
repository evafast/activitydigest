import os
import sys

import yaml
from dotenv import load_dotenv

from fetch_events import fetch_all, next_weekend_range
from score_events import score
from send_digest import send

# Environment variables that override config.yaml. Secrets live here rather
# than in the config file so CI never has to write them to disk.
ENV_OVERRIDES = {
    "TICKETMASTER_API_KEY": ("ticketmaster", "api_key"),
    "DIGEST_EMAIL_TO": ("email", "to"),
    "EVENT_CITY": ("location", "city"),
    "EVENT_STATE": ("location", "state"),
    "EVENT_RADIUS": ("location", "radius"),
    "CHILD_AGE_RANGE": ("child_age_range",),
}


def load_config(path="config.yaml"):
    try:
        with open(path) as f:
            config = yaml.safe_load(f) or {}
    except FileNotFoundError:
        print(f"{path} not found. Copy config.example.yaml to config.yaml and fill it in.")
        sys.exit(1)

    for var, keys in ENV_OVERRIDES.items():
        value = os.environ.get(var, "").strip()
        if not value:
            continue
        if var == "EVENT_RADIUS":
            value = int(value)
        target = config
        for key in keys[:-1]:
            target = target.setdefault(key, {})
        target[keys[-1]] = value

    to = (config.get("email") or {}).get("to", "")
    if not to or to.endswith("@example.com"):
        print("No digest recipient set: set email.to in config.yaml or DIGEST_EMAIL_TO.")
        sys.exit(1)
    return config


def main():
    load_dotenv()  # picks up a local .env if there is one; no-op in CI
    config = load_config()
    sat, sun = next_weekend_range()

    print(f"Fetching candidate events for {sat} to {sun}...")
    raw_events = fetch_all(config, sat, sun)
    print(f"Found {len(raw_events)} raw candidates.")

    print("Scoring/filtering with Claude...")
    curated = score(raw_events, config, sat, sun)
    print(f"{len(curated)} events made the digest.")

    print("Sending email digest...")
    send(curated, config)


if __name__ == "__main__":
    main()
