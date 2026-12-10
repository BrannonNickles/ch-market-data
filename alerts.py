"""
Discord alerts.

The webhook link is a secret (anyone with it can post in your channel), so it
is never in the code. It comes from the DISCORD_WEBHOOK_URL environment
variable, which GitHub Actions fills in from the repository secret.
If it isn't set (e.g. running on your laptop), alerts are just printed.
"""

import os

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


def send_deals(message):
    """
    Post one message with several embeds to the deals channel (DEALS_WEBHOOK_URL).
    message: {"content": text line on top, "embeds": [up to 10 embeds]}. Used by
    the one-time backlog scan. Returns True if it was sent.
    """
    print(f"[DEALS] {message.get('content')} ({len(message.get('embeds', []))} sections)")
    url = os.environ.get("DEALS_WEBHOOK_URL")
    if not url:
        print("  (DEALS_WEBHOOK_URL not set, so this was only printed)")
        return False
    try:
        r = requests.post(url, json=message, timeout=30)
        r.raise_for_status()
        return True
    except requests.RequestException as e:
        print(f"  could not send backlog post: {e}")
        return False
