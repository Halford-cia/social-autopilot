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
from .media import job_photos
from .planner import BRANDS, CT, FEEDS, LABELS, place, plan, render
from .runtime import Cycle, State, check_destinations, read_settings, request_preview, start_clean
from .sweep import CLI, LOOK, Unclear, find_photos, listed, message, name, remove, told, waiting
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


def yes(question):
    return input(question + " Type yes: ").strip().lower() == "yes"


def show(store, api):
    """Print the same message the timer emails, from the calendar as it is now."""
    text = message(store, api)
    print(text or LOOK + ".")
    if text:
        told(store, now())
    return 0 if text else 1


def remove_photo(what, post, api):
    """Name the photos, ask once, then do it. It needs the ledger and the Blotato key, and no settings."""
    ledger, filed, unsure = DATA / "ledger", set(), False
    if post is None and what.isascii() and what.isdecimal():
        try:
            filed = job_photos(secret("COMPANYCAM_API_KEY"), what)
        except Exception:  # noqa: BLE001 - a job is also removed while CompanyCam is down
            unsure = True
            print(f"NOT CHECKED: CompanyCam did not say which photos are in job {what} now. If one was moved there after its "
                  "approval, take it out with its preview's code and post number, or run this again later.")
    with State(ledger) as store:
        try:
            photos = find_photos(store.data, what, post, filed)
        except Unclear as exc:
            print(f"NOT DONE: nothing was changed. {exc}\nIf a customer withdrew: {LOOK[0].lower() + LOOK[1:]}.")
            return 1
    print("\n".join(name(*photo) for photo in photos.items()))
    # The ledger is free while the question waits, so a forgotten window never stops the permission check.
    if not yes("Delete the waiting posts with this photo, copies too, and never use it again?"):
        print("NOT DONE: nothing was changed.")
        return 1
    with State(ledger) as store:
        try:
            remove(store, api, now(), photos)
        except Exception:  # noqa: BLE001 - it is saved, the next cycle goes on, and the message below says to look
            print(LOOK + ".")
            return 1
        return show(store, api) or int(unsure)


def new_preview(week):
    with State(DATA / "ledger") as store:
        if store.data["restored"]:
            print(f"NOT DONE: the Mini's records are from a backup. Start a clean week first:\n{CLI} start-clean")
            return 1
        week = request_preview(store, now().date(), week and week.isoformat())
    print(f"The preview for the week of {week} is replaced. The new one comes by email after the next cycle. If "
          "the Mini is paused, resume it first. Until then the old issue stays open: closing it still stops the "
          "week." if week else "There is no preview of a coming week to replace.")
    return 0 if week else 1


def clean_week(api):
    try:
        with State(DATA / "ledger") as store:
            lines = listed(store.data, waiting(api))
    except (RemoteError, MissingKey):
        lines = []
    print("\n".join([f"{LOOK}: https://my.blotato.com", *lines]))
    print("Every post there still goes out. The Mini may not know it, so it may not be able to delete it later: delete now "
          "what must not go out. If you took out photos since the backup, run `remove` for them again after this.")
    if not yes("Start clean? Earlier previews can then approve nothing more, and their weeks are never offered again."):
        print("NOT DONE: nothing was changed.")
        return 1
    with State(DATA / "ledger") as store:
        start = date.fromisoformat(start_clean(store, now().date()))
    print(f"The next preview is made on {start:%A, %B %d}, for the week after it. Nothing is scheduled before you approve it.")
    return 0


def check_permissions(cycle, store):
    if cycle.problem:
        print(f"config.json needs attention: {cycle.problem}.\n{cycle.check_goes_on()}.")
    try:
        unchecked = cycle.permissions()
    except Exception as exc:  # noqa: BLE001 - the type only: messages can carry private text
        print(f"The check stopped ({type(exc).__name__}). {LOOK}.")
        return 1
    if unchecked:
        print("NOT CHECKED, because CompanyCam gave no usable answer:\n" + "\n".join(unchecked))
    return show(store, cycle.api) or int(bool(unchecked))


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
        ("sweep", "check the permission of the Mini's waiting photos now"),
        ("check-accounts", "check the account IDs and names in config.json"),
    ]:
        subs.add_parser(name, help=text).add_argument("--config", type=Path, default=CONFIG)
    subs.add_parser("accounts", help="read connected destination IDs for setup")
    subs.add_parser("start-clean", help="after a restored backup: start again with a clean week")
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
        return remove_photo(args.what, args.post, Blotato(lambda: secret("BLOTATO_API_KEY")))
    if args.command == "new-preview":
        return new_preview(args.week)
    api = Blotato(lambda: secret("BLOTATO_API_KEY"))
    if args.command == "start-clean":
        return clean_week(api)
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
