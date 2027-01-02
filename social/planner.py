"""The week's draft and the one preview Hank approves. Only reviewed cards can reach a caption."""

import hashlib
import json
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from .editorial import BOOK, BRANDS, CARDS, material, validate_caption

CT = ZoneInfo("America/Chicago")
TIMES = {
    "eden": [(19, 30), (12, 15), (12, 15), (19, 30), (19, 30), (9, 30), (19, 30)],
    "acacia": [(8, 15), (12, 15), (10, 0), (12, 15), (10, 0), (9, 30), (12, 15)],
}
ANCHOR = date(2026, 11, 30)
LABELS = {"instagram": "Instagram", "facebook": "Facebook Page", "googlebusiness": "Google Business Profile"}
FEEDS = {"eden": ("instagram", "facebook"), "acacia": ("instagram", "facebook", "googlebusiness")}
PREFIX = {"acacia": "A", "eden": "E"}


def place(target):
    """The one ID that says where a post goes: a Page, a Google location or an Instagram account."""
    return target.get("pageId") or target.get("locationId") or target.get("accountId")


def account(platform, target):
    """Where a post goes, for every comparison. Two platforms can use the same number."""
    return f"{platform} {place(target)}"


def number(slot):
    """The post number of a ledger row or slot (brand/date…), as Hank knows it: A2."""
    brand, day = slot.split("/")[:2]
    return f"{PREFIX[brand]}{date.fromisoformat(day).weekday() + 1}"


def named(slot):
    return f"{BRANDS[slot.split('/')[0]]} {number(slot)}"


def slots(brand, start):
    return [datetime.combine(start + timedelta(days=i), time(*TIMES[brand][i]), CT) for i in range(7)]


def week_cards(brand, start):
    """The week's seven cards. No fact comes twice, and so no Stay Eden property and none of its photos: a day whose own
    card would repeat one takes the card whose fact comes again last after this week. A card twice means none was left."""
    facts = [material(brand, card)["fact"] for card in range(len(CARDS[brand]))]
    ahead = [((start - ANCHOR).days + day) % len(facts) for day in range(7 + len(facts))]
    later, cards = [facts[card] for card in ahead[7:]], []
    for own in ahead[:7]:
        free = [card for card in range(len(facts)) if facts[card] not in [facts[used] for used in cards]]
        cards.append(own if own in free else max(free, key=lambda card: later.index(facts[card]), default=cards[0]))
    return cards


def plan(brand, start, media, destinations, *, compose=None, taken=lambda *_: False):
    """Seven days for one brand. `media(card source)` returns {"sha", "link", "source"} for a cleared
    photo kept on the Mini, or None. Only destinations Blotato verified are listed. `taken` leaves out what an earlier
    preview already sent, slots that have passed, and words or a photo that the account has in this week."""
    if start.weekday() != 0 or brand not in CARDS:
        raise ValueError("Expected a brand and a Monday in Central Time")
    cards = week_cards(brand, start)
    texts = compose(brand, start, cards) if compose else [CARDS[brand][n][1] for n in cards]
    if len(texts) != 7:
        raise ValueError("Expected seven captions")
    days = []
    for i, (card, text, when) in enumerate(zip(cards, texts, slots(brand, start), strict=True)):
        validate_caption(brand, card, text)
        feeds = [p for p in FEEDS[brand] if p in destinations and card not in cards[:i]
                 and not taken(when, p, caption(brand, {"text": text}, p))]
        photo = media(CARDS[brand][card][0], feeds) if feeds else None
        days.append(
            dict(
                id=f"{PREFIX[brand]}{i + 1}",
                card=card,
                text=text,
                photo=photo,
                # Instagram has no text-only post.
                platforms=[p for p in feeds if (not taken(when, p, photo["sha"]) if photo else p != "instagram")],
                time=when.isoformat(),
                repeat=card in cards[:i],
            )
        )
    return dict(brand=brand, week=start.isoformat(), destinations=json.loads(json.dumps(destinations)), days=days)


def has_posts(batch):
    return any(day["platforms"] for day in batch["days"])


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
        return f"- {LABELS[platform]}: not verified in Blotato, so this approval posts nothing there"
    ref = {"facebook": ("Page ID", "pageId"), "googlebusiness": ("location", "locationId")}.get(platform)
    return f"- {LABELS[platform]}: “{shown['name']}”" + (f" ({ref[0]} `{shown[ref[1]]}`)" if ref else "")


def render(batches, earlier=()):
    """One issue body: every post of the week, for every brand drafted, with its exact captions.
    earlier: lines about this week's posts that an earlier preview already handled."""
    token = identity(batches)
    posts = [day for batch in batches for day in batch["days"] if day["platforms"]]
    first, last = posts[len(posts) // 4]["id"], posts[-(len(posts) // 4) - 1]["id"]
    lines = [
        f"## Week of {batches[0]['week']}",
        "",
        "**An earlier preview already handled posts of this week.** They are not part of this approval:"
        if earlier else "The Mini has no earlier post of this week on record.",
        "",
        *([f"- {line}" for line in earlier] + [""] if earlier else []),
        "To schedule every post below in Blotato, comment exactly this line:",
        "",
        "```",
        f"/approve {token}",
        "```",
        "",
        f"To leave posts out, add them to the end of that line before you comment it. For example, ` drop {first} {last}` "
        "leaves out these two on every feed. With any other character, spelling or feed name nothing is scheduled, and "
        "an email shows the exact line.",
        "",
        "**An approval is used once and is final.** No later comment changes it, and deleting or editing a comment stops "
        "nothing. To change the words or time of one post, or to delete it, use Blotato's calendar.",
        "",
        "**To stop the week, close this issue.** At the Mini's next check, nothing more of this week is scheduled, and "
        "the Mini deletes its posts with a photo: both brands, also from an earlier preview. Only you can delete one without a "
        "photo or one you made by hand. An email lists every post that Blotato still shows. In any case, open Blotato's calendar "
        "and check both brands: the Mini can miss a post. If no email comes within 30 minutes, delete the posts there. "
        "Leave the issue open as long as the posts should go out. Editing its text stops nothing, but an edited preview "
        "cannot be approved any more. For another version, ask for a new preview.",
        "",
    ]
    for batch in batches:
        brand = batch["brand"]
        lines += [f"## {BRANDS[brand]}", "", "Check that these are this brand’s accounts:", ""]
        lines += [destination_line(batch, p) for p in FEEDS[brand]] + [""]
        for day in batch["days"]:
            stamp = datetime.fromisoformat(day["time"]).strftime("%a %b %d, %I:%M %p CT")
            lines += [f"### {day['id']} · {stamp}", ""]
            if day.get("repeat"):
                lines += ["No post: every card would repeat words or a photo of this week.", ""]
            elif left := [LABELS[p] for p in FEEDS[brand] if p in batch["destinations"] and p not in day["platforms"]]:
                lines += [f"Not offered: {', '.join(left)}. Already handled, its time has passed, another post waits there "
                          "then, the account has these words or this photo in that week, or no photo was cleared for Instagram.", ""]
            if not day["platforms"]:
                continue
            if day["photo"]:
                link = day["photo"]["link"]
                lines += [f"![{day['id']}]({link}?raw=true)", "", f"[Open the photo]({link})", ""]
            else:
                lines += ["No cleared photo: text only, and no Instagram post. **Only you can delete this post later.**", ""]
            # The exact text per feed. Feeds that share a caption share a block.
            texts = {}
            for p in day["platforms"]:
                texts.setdefault(caption(brand, day, p), []).append(LABELS[p])
            for text, names in texts.items():
                lines += [f"**{', '.join(names)}:** {text}", ""]
    return "\n".join(lines).strip()
