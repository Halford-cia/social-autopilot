"""Compose public text through Claude. Validate the full answer before it can leave the Mini."""

import json

from .claude import SONNET
from .editorial import BRANDS, PATTERNS, material, validate_caption

VOICE = {
    "eden": "Write as a warm Hill Country host. Start from a concrete detail, let guests picture a choice, and leave some space.",
    "acacia": "Write as an Austin roofer speaking with a homeowner. Use plain English, practical questions and the exact qualifications supplied.",
}


def write_week(brand, start, cards, writer):
    system = (
        f"Write seven {BRANDS[brand]} social captions. {VOICE[brand]} "
        "For each day use its complete fact verbatim. Compose an optional opening or closing line "
        "using one of the supplied patterns verbatim, filling a and b with different topics from "
        "that day. Vary the order, rhythm and focus across the week. Use a single space between "
        "sentences. Omit links, hashtags, prices, testimonials and other claims. "
        "Return just a JSON array of seven complete caption strings in day order."
    )
    prompt = {
        "week": start.isoformat(),
        "patterns": PATTERNS[brand],
        "days": [material(brand, card) for card in cards],
    }
    texts = json.loads(writer.generate(SONNET, system, json.dumps(prompt), 1536))
    if not isinstance(texts, list) or len(texts) != 7 or len(cards) != 7:
        raise ValueError("Incomplete caption batch")
    for card, text in zip(cards, texts):
        validate_caption(brand, card, text)
    return texts
