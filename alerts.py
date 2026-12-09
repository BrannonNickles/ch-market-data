"""
Discord alerts.

The webhook link is a secret (anyone with it can post in your channel), so it
is never in the code. It comes from the DISCORD_WEBHOOK_URL environment
variable, which GitHub Actions fills in from the repository secret.
If it isn't set (e.g. running on your laptop), alerts are just printed.
"""

import os

import requests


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
