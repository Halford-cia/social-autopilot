"""The week's draft and the one preview Hank approves. Only reviewed cards can reach a caption."""

import hashlib
import json
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from .editorial import BOOK, BRANDS, CARDS, validate_caption

CT = ZoneInfo("America/Chicago")
TIMES = {
    "eden": [(19, 30), (12, 15), (12, 15), (19, 30), (19, 30), (9, 30), (19, 30)],
    "acacia": [(8, 15), (12, 15), (10, 0), (12, 15), (10, 0), (9, 30), (12, 15)],
}
ANCHOR = date(2026, 11, 30)
LABELS = {"instagram": "Instagram", "facebook": "Facebook Page", "googlebusiness": "Google Business Profile"}
FEEDS = {"eden": ("instagram", "facebook"), "acacia": ("instagram", "facebook", "googlebusiness")}
# Post numbers and feed codes Hank types to drop something: A3 is a whole post, A3-gbp is one feed of it.
PREFIX = {"acacia": "A", "eden": "E"}
CODES = {"ig": "instagram", "fb": "facebook", "gbp": "googlebusiness"}


def plan(brand, start, media, destinations, *, compose=None):
    """Seven days for one brand. `media(card source)` returns {"sha", "link", "source"} for a cleared
    photo kept on the Mini, or None. Only destinations Blotato verified are listed."""
    if start.weekday() != 0 or brand not in CARDS:
        raise ValueError("Expected a brand and a Monday in Central Time")
    cards = [((start - ANCHOR).days + i) % len(CARDS[brand]) for i in range(7)]
    texts = compose(brand, start, cards) if compose else [CARDS[brand][n][1] for n in cards]
    if len(texts) != 7:
        raise ValueError("Expected seven captions")
    days = []
    for i, (card, text) in enumerate(zip(cards, texts, strict=True)):
        validate_caption(brand, card, text)
        photo = media(CARDS[brand][card][0])
        days.append(
            dict(
                id=f"{PREFIX[brand]}{i + 1}",
                card=card,
                text=text,
                photo=photo,
                # Instagram has no text-only post.
                platforms=[p for p in FEEDS[brand] if p in destinations and (photo or p != "instagram")],
                time=datetime.combine(start + timedelta(days=i), time(*TIMES[brand][i]), CT).isoformat(),
            )
        )
    return dict(brand=brand, week=start.isoformat(), destinations=json.loads(json.dumps(destinations)), days=days)


def last_slot(batch):
    return max(datetime.fromisoformat(day["time"]) for day in batch["days"])


def verify_copy(batch):
    for day in batch["days"]:
        validate_caption(batch["brand"], day["card"], day["text"])


def caption(brand, day, platform):
    if brand == "eden":
        cta = (
            "Find your stay in the link in our bio."
            if platform == "instagram"
            else "Explore the stays: " + BOOK
        )
    else:
        cta = "Learn more at acaciaroofs.com."
    return day["text"] + " " + cta


def captions(batch):
    return [caption(batch["brand"], day, p) for day in batch["days"] for p in day["platforms"]]


def identity(batches):
    """The approval code: a fingerprint of every caption, time, photo and destination in the preview."""
    encoded = json.dumps([batches, [captions(b) for b in batches]], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()[:12]


def destination_line(batch, platform):
    shown = batch["destinations"].get(platform)
    if not shown:
        return f"- {LABELS[platform]}: not verified in Blotato, so nothing is posted there this week"
    ref = {"facebook": ("Page ID", "pageId"), "googlebusiness": ("location", "locationId")}.get(platform)
    return f"- {LABELS[platform]}: “{shown['name']}”" + (f" ({ref[0]} `{shown[ref[1]]}`)" if ref else "")


def render(batches):
    """One issue body: every post of the week, for every brand drafted, with its exact captions."""
    token = identity(batches)
    first, last = batches[0]["days"][2]["id"], batches[-1]["days"][4]["id"]
    lines = [
        f"## Week of {batches[0]['week']}",
        "",
        "Nothing is in Blotato yet. Approve once and every post below is scheduled there. After that, "
        "edit or delete posts in Blotato’s calendar.",
        "",
        "To approve the week, comment this line:",
        "",
        "```",
        f"/approve {token}",
        "```",
        "",
        f"To leave posts out, add them to the end of that line. For example, ` drop {first} {last}-fb` leaves out "
        f"all of {first} and only the Facebook post of {last} (`-ig`, `-fb`, `-gbp`).",
        "",
    ]
    for batch in batches:
        brand = batch["brand"]
        lines += [f"## {BRANDS[brand]}", "", "Check that these are this brand’s accounts:", ""]
        lines += [destination_line(batch, p) for p in FEEDS[brand]] + [""]
        for day in batch["days"]:
            stamp = datetime.fromisoformat(day["time"]).strftime("%a %b %d, %I:%M %p CT")
            lines += [f"### {day['id']} · {stamp}", ""]
            if day["photo"]:
                link = day["photo"]["link"]
                lines += [f"![{day['id']}]({link}?raw=true)", "", f"[Open the photo]({link})", ""]
            else:
                lines += ["No cleared photo: text only, and no Instagram post.", ""]
            # The exact text per feed. Feeds that share a caption share a block.
            texts = {}
            for p in day["platforms"]:
                texts.setdefault(caption(brand, day, p), []).append(LABELS[p])
            for text, names in texts.items():
                lines += [f"**{', '.join(names)}:** {text}", ""]
            if not texts:
                lines += ["Nothing is posted: no verified destination.", ""]
    return "\n".join(lines).strip()
