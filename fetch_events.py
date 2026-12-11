"""
Fetches candidate weekend events from configured sources:
  1. Ticketmaster Discovery API (family/kids classification)
  2. Any RSS/iCal feeds listed in config.yaml (e.g. library, parks & rec)

Returns a flat list of raw event dicts for score_events.py to filter/rank.
"""
import datetime
import html
import json
import re
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

import feedparser
import recurring_ical_events
import requests
from icalendar import Calendar

DEFAULT_TIMEZONE = "America/New_York"
USER_AGENT = "activitydigest/1.0"


def _timezone(config):
    return ZoneInfo(config.get("location", {}).get("timezone") or DEFAULT_TIMEZONE)


def next_weekend_range(today=None):
    """Returns (saturday, sunday) datetime.date for the coming weekend.

    Run on a weekday, that's the upcoming Saturday/Sunday. Run on a Saturday
    or Sunday, it's the weekend in progress.
    """
    today = today or datetime.date.today()
    weekday = today.weekday()  # Mon=0 ... Sat=5, Sun=6
    if weekday == 5:
        saturday = today
    elif weekday == 6:
        saturday = today - datetime.timedelta(days=1)
    else:
        saturday = today + datetime.timedelta(days=5 - weekday)
    return saturday, saturday + datetime.timedelta(days=1)


def _weekend_bounds_utc(sat, sun, tz):
    """Local Saturday 00:00 -> Sunday 23:59:59, expressed in UTC."""
    start = datetime.datetime.combine(sat, datetime.time.min, tzinfo=tz)
    end = datetime.datetime.combine(sun, datetime.time(23, 59, 59), tzinfo=tz)
    utc = datetime.timezone.utc
    return start.astimezone(utc), end.astimezone(utc)


def fetch_ticketmaster(config, sat, sun):
    tm = config.get("ticketmaster", {})
    api_key = tm.get("api_key")
    if not api_key or api_key.startswith("YOUR_"):
        print("Ticketmaster API key not configured, skipping.")
        return []

    start_utc, end_utc = _weekend_bounds_utc(sat, sun, _timezone(config))
    params = {
        "apikey": api_key,
        "city": config["location"]["city"],
        "stateCode": config["location"]["state"],
        "radius": config["location"]["radius"],
        "unit": "miles",
        "classificationName": tm.get("classification", "Family"),
        "startDateTime": start_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "endDateTime": end_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "size": 50,
    }
    resp = requests.get(
        "https://app.ticketmaster.com/discovery/v2/events.json",
        params=params,
        timeout=20,
    )
    resp.raise_for_status()
    data = resp.json()
    events = data.get("_embedded", {}).get("events", [])

    results = []
    for e in events:
        venues = e.get("_embedded", {}).get("venues", [])
        venue = venues[0] if venues else {}
        venue_name = venue.get("name", "")
        venue_city = (venue.get("city") or {}).get("name", "")
        venue_state = (venue.get("state") or {}).get("stateCode", "")
        venue_location = ", ".join(
            part for part in (venue_name, venue_city, venue_state) if part
        )

        results.append(
            {
                "source": "Ticketmaster",
                "title": e.get("name"),
                "date": e.get("dates", {}).get("start", {}).get("localDate"),
                "time": e.get("dates", {}).get("start", {}).get("localTime"),
                "venue": venue_location,
                "url": e.get("url"),
                "description": e.get("info", "") or e.get("pleaseNote", ""),
            }
        )
    return results


def _feed_urls(template, sat, sun):
    """Fills in a feed URL's date placeholders (all YYYY-MM-DD).

    {saturday} and {sunday} ask the server for just this weekend. {date}
    means the server takes one day at a time, so the URL is fetched once for
    Saturday and once for Sunday.
    """
    days = (sat, sun) if "{date}" in template else (sat,)
    return [
        template.format(saturday=sat.isoformat(), sunday=sun.isoformat(), date=d.isoformat())
        for d in days
    ]


def fetch_feeds(config, sat, sun):
    """Pulls events from RSS/iCal feeds and event web pages (libraries, cities)."""
    results = []
    tz = _timezone(config)

    for feed in config.get("feeds") or []:
        name = feed["name"]
        try:
            if feed.get("type") == "events_connector":
                events = _fetch_events_connector(feed, sat, sun, tz)
                print(f"Feed '{name}': {len(events)} weekend events.")
                results.extend(events)
                continue
            events = []
            for url in _feed_urls(feed["url"], sat, sun):
                resp = requests.get(url, timeout=20, headers={"User-Agent": USER_AGENT})
                resp.raise_for_status()
                if feed.get("type") == "events_page":
                    events += _parse_events_page(name, resp.text, url, sat, sun, tz)
                elif url.endswith(".ics") or resp.content.lstrip().startswith(b"BEGIN:VCALENDAR"):
                    events += _parse_ical(name, resp.content, sat, sun, tz)
                else:
                    events += _parse_rss(
                        name, resp.content, sat, sun, tz, feed.get("time_tag_is_local", False)
                    )
            print(f"Feed '{name}': {len(events)} weekend events.")
            results.extend(events)
        except Exception as exc:
            print(f"WARNING: skipping feed '{name}' ({feed['url']}): {exc}")
    return results


def _clean_text(value):
    """Turns a bit of feed HTML (e.g. an address with <br />) into plain text."""
    text = re.sub(r"<br\s*/?>", ", ", str(value or ""), flags=re.I)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    return re.sub(r"\s*,\s*(,\s*)*", ", ", re.sub(r"\s+", " ", text)).strip(" ,")


# Drupal sites (boston.gov, somervillema.gov) mark event dates up as
# <time datetime="2026-12-12T15:00:00Z">Sat, December 12, 2026 - 10:00am</time>.
_TIME_TAG = re.compile(r'<time[^>]*\sdatetime="([^"]+)"')


def _parse_time_tag(value, tz, is_local=False):
    """Local datetime from a <time datetime> value.

    is_local: the site writes local wall-clock time but still appends "Z"
    (boston.gov's RSS does: 10:00:00Z next to the text "10:00am").
    """
    if is_local:
        return datetime.datetime.fromisoformat(value[:16]).replace(tzinfo=tz)
    dt = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    return dt.astimezone(tz) if dt.tzinfo else dt.replace(tzinfo=tz)


def _rss_event_start(entry, tz, time_tag_is_local=False):
    """Best guess at when an RSS item's event happens, as a local datetime.

    Tries, in order: explicit event-start fields (BiblioCommons "bc:", xCal,
    "ev:" extensions); a <time datetime> tag in the item body (boston.gov);
    then pubDate, which event-calendar feeds such as Assabet Interactive (the
    library feeds) set to the event start. Returns None if nothing usable.
    """
    for key in ("bc_start_date", "ev_startdate", "xcal_dtstart", "startdate"):
        raw = entry.get(key)
        if raw:
            try:
                dt = datetime.datetime.fromisoformat(raw.replace("Z", "+00:00"))
                return dt.astimezone(tz) if dt.tzinfo else dt.replace(tzinfo=tz)
            except ValueError:
                pass

    match = _TIME_TAG.search(entry.get("summary", ""))
    if match:
        try:
            return _parse_time_tag(match.group(1), tz, time_tag_is_local)
        except ValueError:
            pass

    parsed = entry.get("published_parsed")
    if parsed:
        # feedparser normalises *_parsed fields to UTC.
        utc = datetime.datetime(*parsed[:6], tzinfo=datetime.timezone.utc)
        return utc.astimezone(tz)
    return None


def _parse_rss(name, content, sat, sun, tz, time_tag_is_local=False):
    parsed = feedparser.parse(content)
    if not parsed.entries:
        reason = parsed.get("bozo_exception") or "no entries"
        raise ValueError(f"not a usable RSS feed ({reason})")

    results = []
    undated = 0
    for entry in parsed.entries:
        if str(entry.get("bc_is_cancelled", "")).lower() == "true":
            continue
        start = _rss_event_start(entry, tz, time_tag_is_local)
        if start is None:
            undated += 1
            continue
        if not (sat <= start.date() <= sun):
            continue
        results.append(
            {
                "source": name,
                "title": entry.get("title"),
                "date": start.date().isoformat(),
                "time": start.strftime("%H:%M") if start.time() != datetime.time.min else "",
                "venue": _rss_venue(entry) or name,
                "url": entry.get("link"),
                "description": entry.get("summary", ""),
            }
        )
    if undated:
        print(f"Feed '{name}': skipped {undated} entries with no date.")
    return results


def _parse_events_page(name, page, url, sat, sun, tz):
    """Scrapes a Drupal "Views" events listing page (e.g. somervillema.gov/events).

    Each event is a <div class="views-row"> holding a title link, a
    <time datetime> start and a short body. Used for sites with no feed.
    """
    rows = page.split('class="views-row"')[1:]
    if not rows:
        raise ValueError("no event rows found; the page layout may have changed")

    results = []
    for row in rows:
        link = re.search(r'<a href="([^"]+)"[^>]*>(.*?)</a>', row, re.S)
        when = _TIME_TAG.search(row)
        if not link or not when:
            continue
        start = _parse_time_tag(when.group(1), tz)
        if not (sat <= start.date() <= sun):
            continue
        body = re.search(r'views-field-body.*?<div class="field-content">(.*?)</div>', row, re.S)
        results.append(
            {
                "source": name,
                "title": _clean_text(link.group(2)),
                "date": start.date().isoformat(),
                "time": start.strftime("%H:%M"),
                "venue": name,
                "url": urljoin(url, link.group(1)),
                "description": _clean_text(body.group(1)) if body else "",
            }
        )
    return results


CONNECTOR_PAGE_LIMIT = 50  # the server returns at most this many per query


def _connector_call(url, request_id, tool, arguments):
    """One MCP tools/call over plain HTTP (JSON-RPC; the server is stateless)."""
    resp = requests.post(
        url,
        json={
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments},
        },
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json, text/event-stream",
            "Mcp-Protocol-Version": "2025-06-18",
        },
        timeout=40,
    )
    resp.raise_for_status()
    # The reply is either plain JSON or a server-sent event ("data: {...}").
    body = resp.text.strip()
    if not body.startswith("{"):
        body = next(
            line[len("data:"):].strip()
            for line in body.splitlines()
            if line.startswith("data:")
        )
    reply = json.loads(body)
    if "error" in reply:
        raise ValueError(f"connector error: {reply['error']}")
    result = reply["result"]
    if result.get("isError"):
        raise ValueError(f"connector error: {result['content'][0]['text'][:200]}")
    return result["structuredContent"]


def _fetch_events_connector(feed, sat, sun, tz):
    """Events from an MCP events connector (Wicked Boston Events).

    Asks search_events for each weekend day and area separately, because one
    query returns at most 50 events and a busy Saturday has more than that.
    """
    results = []
    request_id = 0
    for day in (sat, sun):
        for area in feed.get("areas") or [None]:
            request_id += 1
            args = {
                "city": feed.get("city", "boston"),
                "start_date": day.isoformat(),
                "end_date": day.isoformat(),
                "limit": CONNECTOR_PAGE_LIMIT,
            }
            if area:
                args["area"] = area
            if feed.get("category"):
                args["category"] = feed["category"]
            data = _connector_call(feed["url"], request_id, "search_events", args)
            events = data.get("events") or []
            if data.get("total", len(events)) > len(events):
                print(
                    f"WARNING: '{feed['name']}' {day} {area or ''}: got {len(events)} "
                    f"of {data['total']} events; add a narrower area to the config."
                )
            for e in events:
                start = datetime.datetime.fromisoformat(e["start"]).astimezone(tz)
                if not (sat <= start.date() <= sun):
                    continue
                venue = ", ".join(
                    part for part in (e.get("venue"), e.get("address")) if part
                )
                results.append(
                    {
                        "source": feed["name"],
                        "title": e.get("title"),
                        "date": start.date().isoformat(),
                        "time": start.strftime("%H:%M") if e.get("time_known", True) else "",
                        "venue": venue or e.get("neighborhood", ""),
                        "url": e.get("url"),
                        "description": f"Price: {e['price']}" if e.get("price") else "",
                    }
                )
    return results


def _rss_venue(entry):
    """Street address from BiblioCommons location fields, if present."""
    street = " ".join(
        part for part in (entry.get("bc_number"), entry.get("bc_street")) if part
    )
    return ", ".join(part for part in (street, entry.get("bc_city")) if part)


def _parse_ical(name, content, sat, sun, tz):
    cal = Calendar.from_ical(content)
    # Drop malformed events with no start time, which would otherwise make the
    # recurrence expansion below fail for the whole feed.
    cal.subcomponents = [
        c for c in cal.subcomponents if c.name != "VEVENT" or c.get("dtstart") is not None
    ]
    # Expands recurring events (RRULE) into the individual weekend occurrences.
    window_start = datetime.datetime.combine(sat, datetime.time.min, tzinfo=tz)
    window_end = window_start + datetime.timedelta(days=2)
    occurrences = recurring_ical_events.of(cal, skip_bad_series=True).between(
        window_start, window_end
    )
    results = []
    for component in occurrences:
        dtstart_prop = component.get("dtstart")
        if dtstart_prop is None:
            continue
        dtstart = dtstart_prop.dt
        if isinstance(dtstart, datetime.datetime):
            local = dtstart.astimezone(tz) if dtstart.tzinfo else dtstart
            event_date, event_time = local.date(), local.strftime("%H:%M")
        else:  # all-day event
            event_date, event_time = dtstart, ""
        if not (sat <= event_date <= sun):
            continue
        results.append(
            {
                "source": name,
                "title": str(component.get("summary", "")),
                "date": event_date.isoformat(),
                "time": event_time,
                "venue": _clean_text(component.get("location", "")) or name,
                "url": str(component.get("url", "")),
                "description": str(component.get("description", "")),
            }
        )
    return results


def fetch_all(config, sat, sun):
    events = []
    events.extend(fetch_ticketmaster(config, sat, sun))
    events.extend(fetch_feeds(config, sat, sun))

    # Same event listed twice (within a feed, or by two sources): keep the first.
    seen, unique = set(), []
    for e in events:
        key = (" ".join(str(e.get("title") or "").lower().split()), e.get("date"), e.get("time"))
        if key not in seen:
            seen.add(key)
            unique.append(e)
    if len(unique) < len(events):
        print(f"Dropped {len(events) - len(unique)} duplicate events.")
    return unique
