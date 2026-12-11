# activitydigest

Weekly email updates with toddler-friendly things to do on the weekend.

## What it does

- Fetches candidate events from the Ticketmaster Discovery API and Greater Boston
  city and library calendars (Boston, Cambridge, Somerville and the towns around them)
  and from [Wicked Boston Events](https://www.wickedbostonevents.com/), an
  aggregator of hundreds of venue calendars, through its free connector
- Filters and ranks them with Claude based on toddler appropriateness
- Sends a curated weekly digest by email
- Runs automatically via GitHub Actions on a cron schedule

## Files

- `main.py` — pipeline entry point
- `fetch_events.py` — gather raw event candidates
- `score_events.py` — filter and rank with Claude
- `send_digest.py` — send the HTML digest through Gmail SMTP (app password)
- `config.example.yaml` — template config for local testing
- `.github/workflows/weekly-digest.yml` — cron job configuration

## Setup

1. Copy the example config:

```bash
cp config.example.yaml config.yaml
```

2. Update the values in `config.yaml` with your search center and email. The
   default Ticketmaster radius is 100 miles around Somerville, a rough
   approximation of a 2-hour drive, not an actual driving-time calculation.
   Only add feeds for cities in Greater Boston. RSS feeds need an event date
   on each item; iCal (`.ics`) feeds also work, including recurring events.
   Sites with no feed (like somervillema.gov) can use `type: "events_page"`,
   which scrapes a Drupal events listing. See the comments in
   `config.example.yaml` for the date placeholders feed URLs can use.

3. Put your secrets in `.env` (it's gitignored and loaded automatically):

```bash
cp .env.example .env
```

   At minimum set `ANTHROPIC_API_KEY`, `GMAIL_ADDRESS` and `GMAIL_APP_PASSWORD`.
   `TICKETMASTER_API_KEY`, `DIGEST_EMAIL_TO`, `EVENT_CITY`, `EVENT_STATE`,
   `EVENT_RADIUS` and `CHILD_AGE_RANGE` are optional and override the matching
   values in `config.yaml` when set.

4. Install dependencies (Python 3.9+):

```bash
pip install -r requirements.txt
```

5. Run locally:

```bash
python main.py
```

## GitHub Actions

The workflow copies `config.example.yaml` (feeds, defaults) to `config.yaml`
and passes everything else as environment variables. Set these on the repo:

- Secrets: `ANTHROPIC_API_KEY`, `TICKETMASTER_API_KEY`, `GMAIL_ADDRESS`, `GMAIL_APP_PASSWORD`, `DIGEST_EMAIL_TO`
- Variables (optional): `EVENT_CITY`, `EVENT_STATE`, `EVENT_RADIUS`, `CHILD_AGE_RANGE`

Unset variables fall back to `config.example.yaml`: Somerville, MA, a 100-mile
radius and a 2–4-year-old. To change the feed list, edit `config.example.yaml`.

The workflow runs every Thursday at 22:00 UTC by default. It fails (and GitHub
emails you) if Claude's response can't be used, rather than sending an empty
digest. Run manually on a Saturday or Sunday, it covers the weekend in progress.
