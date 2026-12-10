"""
Confirm watchlist matches with Claude (Haiku, the cheapest model that does this well).

The free pre-filter (watchlist.py) only looks at words, so "dagger" also
catches dagger rings and "trucker" catches every trucker hat. Claude reads
each candidate's title and first photo and says which watchlist piece it
really is, if any.

For hats and clothing Claude also names the color/colorway it sees in the
photo ("variant"), since titles often leave it out; it shows in the alert's
Match line.

Cheap by design:
  - only listings that passed the pre-filter are sent, all in ONE request per run
  - no request at all when there are no candidates
  - low effort, and a fixed JSON answer format (structured output)

What is sent: title, price, shipping, size, category and photo link of each
candidate, plus the watchlist rows (name, category, typical price, notes).
Never seller names or IDs (CLAUDE.md: send only what the task needs).

The API key comes from the ANTHROPIC_API_KEY environment variable (a GitHub
repository secret), never from the code.
"""

import json

import anthropic

import config

INSTRUCTIONS = """You check Grailed listings of Chrome Hearts against a watchlist of specific pieces.

For each listing, decide which watchlist piece it is, using the title and photo.
- Answer with the exact watchlist name, or "none" if it is a different piece (for example a dagger ring instead of a Dagger Pendant, or a different trucker hat design).
- Follow each watchlist row's notes. A note that says other versions are different items (for example gold or stone versions) means those versions are "none".
- confidence: "high" when title and photo clearly show the piece, "medium" when likely but something is unclear, "low" when it is a guess.
- reason: one short sentence.
- flag: anything a buyer should check before offering that the notes ask about (for example chain length, ring size, a different color or version), or "" if nothing.
- variant: for hats and clothing, the color or colorway you see in the photo, in a few words (for example "black with white mesh", "grey", "navy/white mesh", "cream"), even when the title doesn't say it. Use "" for jewelry and eyewear, when there is no photo, or when you can't tell.
You do not judge authenticity. Answer for every listing given."""


def build_request(candidates, rows):
    """
    Build the message content: the watchlist, then each candidate with its photo.
    candidates: [(listing, [rows it might be])] from watchlist.prefilter
    """
    watch_lines = [
        f"- {r['name']} | category: {r['category']} | typical sold price: ${r['typical']:.0f}"
        + (f" | notes: {r['notes']}" if r["notes"] else "")
        for r in rows
    ]
    content = [{"type": "text", "text": "WATCHLIST\n" + "\n".join(watch_lines) + "\n\nLISTINGS"}]
    for listing, maybe in candidates:
        text = (
            f"listing_id: {listing['listing_id']}\n"
            f"title: {listing['title']}\n"
            f"price: ${listing['price']:.0f} + ${listing.get('shipping') or 0:.0f} shipping\n"
            f"size: {listing.get('size') or 'unknown'} | category: {listing['category']}\n"
            f"pre-filter guess: {', '.join(r['name'] for r in maybe)}"
        )
        content.append({"type": "text", "text": text})
        if listing.get("photo_url"):
            content.append({"type": "image", "source": {"type": "url", "url": listing["photo_url"]}})
    return content


def answer_schema(rows):
    """The exact JSON shape Claude must answer in (structured output)."""
    return {
        "type": "object",
        "properties": {
            "matches": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "listing_id": {"type": "string"},
                        "watchlist_name": {"type": "string", "enum": [r["name"] for r in rows] + ["none"]},
                        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                        "reason": {"type": "string"},
                        "flag": {"type": "string"},
                        "variant": {"type": "string"},
                    },
                    "required": ["listing_id", "watchlist_name", "confidence", "reason", "flag", "variant"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["matches"],
        "additionalProperties": False,
    }


def _ask(client, content, rows):
    response = client.messages.create(
        model=config.MATCH_MODEL,
        max_tokens=8000,  # room for brief thinking plus the JSON answer
        system=INSTRUCTIONS,
        messages=[{"role": "user", "content": content}],
        output_config={
            "effort": "low",
            "format": {"type": "json_schema", "schema": answer_schema(rows)},
        },
    )
    if response.stop_reason != "end_turn":
        # "refusal" or "max_tokens": no usable answer this run.
        print(f"  Claude stopped early ({response.stop_reason}); no matches this run")
        return [], response.usage
    text = next(b.text for b in response.content if b.type == "text")
    return json.loads(text)["matches"], response.usage


def match(candidates, rows, client=None):
    """
    Ask Claude which watchlist piece each candidate is.
    Returns {listing_id: {"watchlist_name", "confidence", "reason", "flag", "variant"}}, one
    per answered candidate. watchlist_name is "none" when Claude says it's a
    different piece (kept, so the hunter can log the reason). Listings Claude
    skipped, or IDs we didn't ask about, are left out.
    """
    if not candidates:
        return {}  # nothing to ask: no request, no cost
    client = client or anthropic.Anthropic()
    content = build_request(candidates, rows)
    try:
        answers, usage = _ask(client, content, rows)
    except anthropic.BadRequestError as e:
        # Most likely a photo link Claude couldn't open. Try once more with text only.
        print(f"  request rejected ({e.message}); retrying without photos")
        content = [block for block in content if block["type"] == "text"]
        answers, usage = _ask(client, content, rows)
    print(f"  Claude: {usage.input_tokens} input tokens, {usage.output_tokens} output tokens")

    asked = {listing["listing_id"] for listing, _ in candidates}
    results = {}
    for a in answers:
        if a["listing_id"] in asked:
            results[a["listing_id"]] = a
    return results
