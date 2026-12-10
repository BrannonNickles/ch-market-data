"""
Discord alerts.

The webhook link is a secret (anyone with it can post in your channel), so it
is never in the code. It comes from the DISCORD_WEBHOOK_URL environment
variable, which GitHub Actions fills in from the repository secret.
If it isn't set (e.g. running on your laptop), alerts are just printed.
"""

import os
import time

import requests


def send_deal(embed):
    """
    Post one possible deal to the deals channel (DEALS_WEBHOOK_URL), as a Discord embed.
    Only ever one listing's public details plus our numbers, never collected data files.
    Returns True if it was sent.
    """
    print(f"[DEAL] {embed.get('title')} | {embed.get('url')}")
    url = os.environ.get("DEALS_WEBHOOK_URL")
    if not url:
        print("  (DEALS_WEBHOOK_URL not set, so this was only printed)")
        return False
    try:
        r = requests.post(url, json={"embeds": [embed]}, timeout=30)
        r.raise_for_status()
        return True
    except requests.RequestException as e:
        print(f"  could not send deal alert: {e}")
        return False


def send_discord(message):
    """Post a message to Discord. Returns True if it was sent."""
    print(f"[ALERT] {message}")
    url = os.environ.get("DISCORD_WEBHOOK_URL")
    if not url:
        print("  (DISCORD_WEBHOOK_URL not set, so this was only printed)")
        return False
    try:
        # Discord messages max out at 2000 characters.
        r = requests.post(url, json={"content": message[:1900]}, timeout=30)
        r.raise_for_status()
        return True
    except requests.RequestException as e:
        # An alert failing must never crash the run that's reporting a problem.
        print(f"  could not send Discord alert: {e}")
        return False



def backlog_webhook():
    """The backlog channel's webhook (BACKLOG_WEBHOOK_URL), or the deals channel's if that isn't set."""
    return os.environ.get("BACKLOG_WEBHOOK_URL") or os.environ.get("DEALS_WEBHOOK_URL")


# Discord limits how fast a webhook can post. Its responses say how many posts
# are left before a short wait (X-RateLimit-Remaining) and how long that wait
# is (X-RateLimit-Reset-After), and a 429 answer says how long to wait
# (retry_after). We follow those, and also leave a fixed gap between posts.
POST_GAP_SECONDS = 2.5
MAX_RATE_LIMIT_RETRIES = 3


def post_paced(url, payload, sleep=time.sleep, post=None):
    """
    Post one webhook message, waiting whenever Discord asks us to.
    Returns True if it was sent. Used when posting many alerts in a row (daily post, backlog scan).
    """
    post = post or requests.post
    for _ in range(MAX_RATE_LIMIT_RETRIES + 1):
        try:
            r = post(url, json=payload, timeout=30)
        except requests.RequestException as e:
            print(f"  could not send: {e}")
            return False
        if r.status_code == 429:  # too fast: wait as long as Discord says, then try again
            try:
                wait = float(r.json().get("retry_after", 5))
            except ValueError:
                wait = 5.0
            print(f"  Discord rate limit: waiting {wait:.1f}s")
            sleep(wait + 0.5)
            continue
        if not r.ok:
            print(f"  could not send: HTTP {r.status_code}")
            return False
        if r.headers.get("X-RateLimit-Remaining") == "0":
            sleep(float(r.headers.get("X-RateLimit-Reset-After", 2)) + 0.5)
        sleep(POST_GAP_SECONDS)
        return True
    print("  gave up after repeated rate limits")
    return False


def _send_paced(tag, url, payload, sleep, post):
    what = payload.get("content") or payload["embeds"][0].get("title")
    print(f"[{tag}] {what}")
    if not url:
        print("  (webhook not set, so this was only printed)")
        return False
    return post_paced(url, payload, sleep=sleep, post=post)


def send_daily(payload, sleep=time.sleep, post=None):
    """
    Post one daily-post message to the deals channel (DEALS_WEBHOOK_URL), paced:
    {"content": ...} for the header, or {"embeds": [one alert]}. Returns True if sent.
    """
    return _send_paced("DAILY", os.environ.get("DEALS_WEBHOOK_URL"), payload, sleep, post)


def send_backlog(payload, sleep=time.sleep, post=None):
    """
    Post one backlog message: {"content": ...} for the header, or {"embeds": [one alert]}.
    Goes to BACKLOG_WEBHOOK_URL (falls back to DEALS_WEBHOOK_URL). Returns True if sent.
    """
    return _send_paced("BACKLOG", backlog_webhook(), payload, sleep, post)
