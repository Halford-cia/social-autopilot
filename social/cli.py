import argparse
import json
import os
import sys
from datetime import date, datetime
from pathlib import Path
from urllib.parse import quote

from .api import Blotato, secret
from .claude import Claude
from .issues import Issues
from .mail import flush
from .planner import BRANDS, CT, FEEDS, LABELS, plan, render
from .runtime import Cycle, State, reported_destinations, request_preview, validate_config
from .sweep import WhichWeek, remove
from .writing import write_week

ROOT = Path(__file__).resolve().parents[1]
DATA = Path.home() / "Library/Application Support/social-autopilot"
CONFIG = DATA / "config.json"


def now():
    return datetime.now(CT)


def load_example():
    return json.loads((ROOT / "config.example.json").read_text())


class DemoWriter:
    """Simulated Claude output, used only by the demo and offline tests."""

    def generate(self, model, system, prompt, max_tokens):
        brief = json.loads(prompt)
        captions = []
        for i, day in enumerate(brief["days"]):
            terms = day["topics"]
            pattern = brief["patterns"][i % len(brief["patterns"])]
            hook = pattern.format(a=terms[0], b=terms[-1])
            parts = (hook, day["fact"]) if i % 2 == 0 else (day["fact"], hook)
            captions.append(" ".join(parts))
        return json.dumps(captions)


DEMO_DESTINATIONS = {
    "eden": {"instagram": "@fixture_stay_eden", "facebook": "Stay Eden (fixture Page)"},
    "acacia": {
        "instagram": "@fixture_acacia_roofing",
        "facebook": "Acacia Roofing (fixture Page)",
        "googlebusiness": "Acacia Roofing (fixture location)",
    },
}


def demo(start):
    batches = []
    targets = load_example()["brands"]
    for brand in BRANDS:
        numbers = iter(range(1, 8))
        batches.append(
            plan(
                brand,
                start,
                lambda _, brand=brand, numbers=numbers: dict(
                    sha="0" * 64, link=f"https://example.invalid/mock-{brand}-{next(numbers)}.jpg", source={}
                ),
                {p: dict(targets[brand]["targets"][p], name=n) for p, n in DEMO_DESTINATIONS[brand].items()},
                compose=lambda b, w, cards: write_week(b, w, cards, DemoWriter()),
            )
        )
    return "# Mock week · offline preview\n\nEvery photo and account here is a fixture.\n\n" + render(batches)


def accounts():
    api = Blotato(secret("BLOTATO_API_KEY"))
    for item in api.get("/users/me/accounts")["items"]:
        platform = item["platform"]
        if platform not in ("instagram", "facebook", "googlebusiness"):
            continue
        print(platform, item["id"], item.get("username", ""))
        if platform != "instagram":
            for sub in api.get("/users/me/accounts/" + quote(item["id"], safe="") + "/subaccounts")["items"]:
                print("  ", sub["id"], sub["name"])


def approvals_repo(cfg):
    issues = Issues(cfg["operationsRepo"])
    if issues.actor == cfg["approverId"]:
        raise ValueError("Use a distinct bot identity for the Mini")
    return issues


def confirm_accounts(cfg, store, api):
    """Hank types what each brand's own profile says. It must be the account behind the ID in config.json.

    What Blotato reports is shown only after he has typed, so a swapped ID cannot be waved through.
    """
    def plain(name):
        return " ".join(name.split()).removeprefix("@").casefold()

    complete = True
    print("Open each profile on your phone and type its name exactly as the profile shows it.")
    for brand in BRANDS:
        reported, problems = reported_destinations(brand, cfg, api)
        why, confirmed = dict(problems), {}
        for platform in FEEDS[brand]:
            feed = f"{BRANDS[brand]} · {LABELS[platform]}"
            if platform not in reported:
                print(f"NOT CONFIRMED: {feed} is {why[platform]} in Blotato.")
                continue
            dest = reported[platform]
            ref = dest.get("pageId") or dest.get("locationId") or dest["accountId"]
            if plain(input(f"{feed} ({'handle' if platform == 'instagram' else 'name'}): ")) == plain(dest["name"]):
                confirmed[platform] = dest
                print(f"  Confirmed: “{dest['name']}”, ID {ref}")
            else:
                print(f"NOT CONFIRMED: the ID in config.json ({ref}) belongs to “{dest['name']}”.")
        store.data["accounts"][brand] = confirmed
        store.save()
        complete = complete and set(confirmed) == set(FEEDS[brand])
    print("Every account is confirmed." if complete else
          "Nothing is posted to an account that is not confirmed. Fix config.json or Blotato and run this again.")
    return 0 if complete else 1


def remove_photo(store, api, what, week):
    try:
        answer = remove(store, api, now(), what, week)
    except WhichWeek as exc:
        print(exc)
        return 1
    except Exception:  # noqa: BLE001 - whatever failed, nothing is confirmed
        print("NOT CONFIRMED: Blotato did not give a usable answer. Run this again, or delete the posts in its calendar by hand.")
        return 1
    if answer is None:
        print(f"No photo is known for “{what}”. Use a post number from a preview (A4, E2) or a CompanyCam job number.")
        return 1
    lines, finished = answer
    print("\n".join(lines or ["No post with this photo was waiting in Blotato."]))
    if not finished:
        print("NOT CONFIRMED: do what the lines above say in Blotato's calendar, or run this again.")
        return 1
    print("CONFIRMED: no post with this photo is left in Blotato's calendar, and the photo is never used again.")
    return 0


def check_permissions(cycle, store, cfg):
    lines, finished = [], False
    try:
        lines, finished = cycle.permissions(manual=True)
    except Exception as exc:  # noqa: BLE001 - the type only: messages can carry private text
        print(f"The check stopped ({type(exc).__name__}).")
    print("\n".join(lines or ["No post was deleted."]))
    print("Finished: every job behind a waiting Acacia photo was checked." if finished else
          "NOT FINISHED: some posts could not be checked or removed. This command does not repeat by itself: run it "
          "again, or delete the posts in Blotato's calendar by hand.")
    try:
        flush(store, cfg["notificationEmail"])
    except Exception:  # noqa: BLE001 - the ledger keeps the email
        print("The email could not be sent. It waits for the next cycle.")
    return 0 if finished else 1


def main():
    args = arguments()
    os.umask(0o077)
    try:
        return run(args)
    except BlockingIOError:
        if args.command == "tick":
            return 0  # another cycle is at work, and the timer comes back in 15 minutes
        print("NOT DONE: the Mini is in the middle of a cycle, so nothing was checked or changed. Run this again in "
              "a few minutes. If a post cannot wait, delete it in Blotato's calendar now.")
        return 1


def arguments():
    parser = argparse.ArgumentParser(description="Weekly social drafts for Blotato")
    subs = parser.add_subparsers(dest="command", required=True)
    demo_cmd = subs.add_parser("demo", help="render a preview, offline")
    demo_cmd.add_argument("--week", type=date.fromisoformat, default=date(2026, 11, 30))
    for name, text in [
        ("tick", "run one cycle"),
        ("sweep", "check every waiting photo's permission now"),
        ("confirm-accounts", "confirm once which accounts belong to which brand"),
    ]:
        subs.add_parser(name, help=text).add_argument("--config", type=Path, default=CONFIG)
    subs.add_parser("accounts", help="read connected destination IDs for setup")
    out = subs.add_parser("remove", help="delete a photo's posts from Blotato's calendar now")
    out.add_argument("what", help="a post number from the preview (A4, E2) or a CompanyCam job number")
    out.add_argument("--week", type=date.fromisoformat, help="the Monday of the week, if the number is in two")
    again = subs.add_parser("new-preview", help="replace a week's preview with a new one")
    again.add_argument("--week", type=date.fromisoformat, help="the Monday of the week (default: the latest)")
    return parser.parse_args()


def run(args):
    if args.command == "demo":
        print(demo(args.week))
        return 0
    if args.command == "accounts":
        accounts()
        return 0
    if args.command in ("remove", "new-preview"):
        week = args.week and args.week.isoformat()
        with State(DATA / "ledger") as store:
            if args.command == "remove":
                return remove_photo(store, Blotato(secret("BLOTATO_API_KEY")), args.what, week)
            week = request_preview(store, now().date(), week)
        print(f"The preview for the week of {week} is replaced. The new one comes by email after the next cycle. If "
              "the Mini is paused, resume it first." if week else "There is no preview of a coming week to replace.")
        return 0 if week else 1
    cfg = json.loads(args.config.expanduser().read_text())
    validate_config(cfg)
    with State(DATA / "ledger") as store:
        if args.command == "confirm-accounts":
            return confirm_accounts(cfg, store, Blotato(secret("BLOTATO_API_KEY")))
        cycle = Cycle(
            cfg, store, Blotato(secret("BLOTATO_API_KEY")), lambda: approvals_repo(cfg), Claude(cfg["claude"], store)
        )
        if args.command == "tick":
            return 0 if cycle.run() else 1
        return check_permissions(cycle, store, cfg)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(
            f"Cycle unavailable ({type(exc).__name__}). Check setup and the local ledger.", file=sys.stderr
        )
        sys.exit(1)
