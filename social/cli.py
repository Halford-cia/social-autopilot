import argparse
import json
import os
import sys
from datetime import date, datetime
from pathlib import Path
from urllib.parse import quote

from .api import Blotato, MissingKey, RemoteError, secret
from .claude import Claude
from .issues import Issues
from .mail import flush
from .media import job_photos
from .planner import BRANDS, CT, FEEDS, LABELS, place, plan, render
from .runtime import Cycle, State, check_destinations, read_settings, request_preview
from .sweep import Unclear, describe, doubt, find_photos, listed, look, remove, settle, strangers, unprovable, waiting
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


def check_accounts(cfg, api):
    """Compare config.json with Blotato. It reads only, and needs neither the ledger nor an answer."""
    complete = True
    for brand in BRANDS:
        found, problems = check_destinations(brand, cfg, api)
        why = dict(problems)
        for platform in FEEDS[brand]:
            target = cfg["brands"][brand]["targets"][platform]
            line = f"{BRANDS[brand]} · {LABELS[platform]} · “{target['name']}” · ID {place(target)}"
            print(f"OK      {line}" if platform in found else f"NOT OK  {line}: {why[platform]}")
        complete = complete and not problems
    print("Every account is right." if complete else
          "Nothing is posted to an account that is NOT OK. If its name in config.json is what the profile shows on "
          "your phone, the ID is wrong: correct it. Two places with the same name must be renamed first.")
    return 0 if complete else 1


def compare_calendar(api):
    """Hank decides about the waiting posts the ledger cannot place."""
    ledger = DATA / "ledger"
    with State(ledger) as store:
        calendar = look(store, api, now())
        found = strangers(store.data, calendar)
        text, unnamed = doubt(store.data, calendar, now()), unprovable(store.data, found, now())
    if not found:
        print("COMPARED: the Mini knows every post that waits in Blotato.")
        return 0
    print(text)
    if unnamed:
        print("The Mini cannot tell which customer's photo the posts marked PHOTO UNKNOWN carry, so it could never withdraw "
              "them, and they cannot be kept. Delete them in Blotato's calendar, then run this again.")
        return 1
    print("A post that fills an approved slot is not made again. If another one is a post of the week that you reworded, "
          "delete it in Blotato's calendar first. The Mini makes the approved one again, and you can reword that. "
          "Otherwise the Mini posts it a second time.")
    # The ledger is free while the question waits.
    if input("Did you make, copy or move ALL of these by hand, and do you want to keep them? Type yes: ").strip().lower() != "yes":
        print("NOT CONFIRMED: nothing was changed. Delete these posts in Blotato's calendar, then run this again.")
        return 1
    with State(ledger) as store:
        if strangers(store.data, waiting(api)) != found:
            print("NOT CONFIRMED: the calendar changed in the meantime. Run this again.")
            return 1
        settle(store, api, now(), found)
    print("COMPARED: these posts stay, and the Mini goes on at its next cycle. Closing a week's issue does not delete them.")
    return 0


def remove_photo(what, post):
    """Show what goes, ask once, then do it. It needs the ledger and the Blotato key, and no settings."""
    ledger, filed, unsure = DATA / "ledger", set(), ""
    if post is None and what.isascii() and what.isdecimal():
        try:
            filed = job_photos(secret("COMPANYCAM_API_KEY"), what)
        except Exception:  # noqa: BLE001 - a job is also removed while CompanyCam is down
            unsure = (f"CompanyCam did not say which photos are in job {what} now. If one was moved there after its "
                      "approval, take it out with its preview's code and post number, or run this again later.")
            print(unsure)
    with State(ledger) as store:
        try:
            photos = find_photos(store.data, what, post, filed)
        except Unclear as exc:
            print(f"NOT DONE: nothing was changed. {exc}")
            return 1
        print("\n".join(describe(store.data, photos, now())))
    # The ledger is free while the question waits, so a forgotten window never stops the permission check.
    if input("Delete every waiting post with this photo, copies too, and never use it again? Type yes: ").strip().lower() != "yes":
        print("NOT DONE: nothing was changed.")
        return 1
    with State(ledger) as store:
        try:
            api = Blotato(lambda: secret("BLOTATO_API_KEY"))
            lines, finished = remove(store, api, now(), photos)
            calendar = look(store, api, now())
            text = doubt(store.data, calendar, now())
            kept = [w for w in calendar if w.id in store.data["kept"] and w.urls - store.data["ties"].keys()]
            kept = listed(store.data, kept, now())
        except MissingKey as exc:
            print(f"NOT CONFIRMED: {exc}. Until it is, delete the posts in Blotato's calendar by hand.")
            return 1
        except Exception:  # noqa: BLE001 - whatever failed, nothing is confirmed
            print("NOT CONFIRMED: Blotato did not give a usable answer. Run this again, or delete the posts in its "
                  "calendar by hand.")
            return 1
    print("\n".join(lines or ["The Mini knows of no post with this photo that waits in Blotato."]))
    if text:
        print("The photo is never used again, but a post below may carry it.\n" + text)
        return 1
    if kept:
        print("\n".join(["NOT CONFIRMED: you kept these posts yourself, and the Mini cannot tell which photo they carry. "
                         "Look at them in Blotato's calendar, and delete those with this photo:", *kept]))
        return 1
    if not finished:
        print("NOT CONFIRMED: do what the lines above say in Blotato's calendar, or run this again.")
        return 1
    if unsure:
        print(f"NOT CONFIRMED: the posts above are done, but there may be more. {unsure}")
        return 1
    print("CONFIRMED: no post with this photo is left in Blotato's calendar, and the photo is never used again.")
    if any("PUBLISHED" in line for line in lines):
        print("STILL TO DO: the posts marked PUBLISHED are, or may be, public. Remove them on the platform yourself.")
    return 0


def new_preview(week, api):
    with State(DATA / "ledger") as store:
        if text := doubt(store.data, look(store, api, now()), now()):
            print(f"NOT DONE: no new preview was asked for.\n{text}")
            return 1
        week = request_preview(store, now().date(), week and week.isoformat())
    print(f"The preview for the week of {week} is replaced. The new one comes by email after the next cycle. If "
          "the Mini is paused, resume it first. Until then the old issue stays open: closing it still stops the "
          "week." if week else "There is no preview of a coming week to replace.")
    return 0 if week else 1


def check_permissions(cycle, store):
    lines, finished = [], False
    if cycle.problem:
        cycle.broken_settings()
        print(f"config.json needs attention: {cycle.problem}.\n{cycle.check_goes_on()}.")
    try:
        lines, finished = cycle.permissions(manual=True)
    except Exception as exc:  # noqa: BLE001 - the type only: messages can carry private text
        finished = False
        print(f"The check stopped ({type(exc).__name__}).")
    print("\n".join(lines or ["No post was deleted."]))
    if text := cycle.doubt():
        print(text)
    print("NOT FINISHED: the posts the Mini knows were checked, and the ones above were not." if finished and text else
          "Finished: every job behind a waiting Acacia photo of the Mini was checked." if finished else
          "NOT FINISHED: some posts could not be checked or removed. This command does not repeat by itself: run it "
          "again, or delete the posts in Blotato's calendar by hand.")
    try:
        flush(store, cycle.mailbox)
    except Exception:  # noqa: BLE001 - the ledger keeps the email
        print("The email could not be sent. It waits for the next cycle.")
    return 0 if finished and not text else 1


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
        ("check-accounts", "check the account IDs and names in config.json"),
    ]:
        subs.add_parser(name, help=text).add_argument("--config", type=Path, default=CONFIG)
    subs.add_parser("accounts", help="read connected destination IDs for setup")
    subs.add_parser("compare", help="list the waiting posts the Mini cannot place, and keep your own")
    out = subs.add_parser("remove", help="delete a photo's posts from Blotato's calendar now")
    out.add_argument("what", help="a CompanyCam job number, or the code of a preview")
    out.add_argument("post", nargs="?", help="with a code: the post number in that preview (A4, E2)")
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
    if args.command == "remove":
        return remove_photo(args.what, args.post)
    api = Blotato(lambda: secret("BLOTATO_API_KEY"))
    if args.command in ("compare", "new-preview"):
        try:
            return compare_calendar(api) if args.command == "compare" else new_preview(args.week, api)
        except (RemoteError, MissingKey) as exc:
            print(f"NOT DONE: Blotato's calendar could not be read ({exc}). Run this again.")
            return 1
    cfg, problem = read_settings(args.config)
    if args.command == "check-accounts":
        if problem:
            print(f"NOT DONE: config.json needs attention: {problem}")
            return 1
        return check_accounts(cfg, api)
    with State(DATA / "ledger") as store:
        writer = None if problem else Claude(cfg["claude"], store)
        cycle = Cycle(cfg, store, api, Issues, writer, clock=now, problem=problem)
        if args.command == "tick":
            return 0 if cycle.run() else 1
        return check_permissions(cycle, store)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(
            f"Cycle unavailable ({type(exc).__name__}). Check setup and the local ledger.", file=sys.stderr
        )
        sys.exit(1)
