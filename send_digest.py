"""
Sends the final curated event list as an email digest via Gmail SMTP.
"""
import html
import os
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr


def _esc(value):
    return html.escape(str(value or ""))


def _safe_url(url):
    url = str(url or "")
    return url if url.startswith(("http://", "https://")) else ""


def _render_html(events, config):
    if not events:
        return "<p>No toddler-friendly events found for this weekend. Check back next week!</p>"

    rows = []
    for e in events:
        title = _esc(e.get("title") or "Untitled event")
        url = _safe_url(e.get("url"))
        heading = f'<a href="{_esc(url)}">{title}</a>' if url else title
        when = " ".join(part for part in (_esc(e.get("date")), _esc(e.get("time"))) if part)
        rows.append(
            f"""
        <div style="margin-bottom:20px;padding-bottom:16px;border-bottom:1px solid #eee;">
          <h3 style="margin:0 0 4px 0;">{heading}</h3>
          <p style="margin:0 0 4px 0;color:#555;">{when} &middot; {_esc(e.get('venue'))}</p>
          <p style="margin:0;">{_esc(e.get('blurb'))}</p>
        </div>
        """
        )

    location = f"{_esc(config['location']['city'])}, {_esc(config['location']['state'])}"
    return f"""
    <div style="font-family:sans-serif;max-width:600px;">
      <h2>This Weekend's Toddler-Friendly Events</h2>
      <p>Curated picks for {location}</p>
      {''.join(rows)}
      <p style="color:#888;font-size:12px;">Listings gathered from local library
      and city calendars, Ticketmaster and
      <a href="https://www.wickedbostonevents.com/">Wicked Boston Events</a>.</p>
    </div>
    """


def send(events, config):
    sender = os.environ["GMAIL_ADDRESS"]
    to = config["email"]["to"]
    from_name = config["email"].get("from_name")

    msg = MIMEMultipart("alternative")
    msg["From"] = formataddr((from_name, sender)) if from_name else sender
    msg["To"] = to
    msg["Subject"] = "This Weekend's Toddler-Friendly Events"
    msg.attach(MIMEText(_render_html(events, config), "html"))

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
        smtp.login(sender, os.environ["GMAIL_APP_PASSWORD"])
        smtp.send_message(msg)

    print(f"Digest sent to {to} with {len(events)} events.")
