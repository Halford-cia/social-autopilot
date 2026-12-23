import argparse
import json
import os
import sys
from datetime import date
from pathlib import Path
from urllib.parse import quote

from .api import Blotato, secret
from .claude import Claude
from .issues import Issues
from .mail import flush
from .planner import BRANDS, plan, render
from .runtime import Cycle, State, validate_config
from .writing import write_week

ROOT = Path(__file__).resolve().parents[1]
DATA = Path.home() / "Library/Application Support/social-autopilot"
CONFIG = DATA / "config.json"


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


def main():
    parser = argparse.ArgumentParser(description="Weekly social drafts for Blotato")
    subs = parser.add_subparsers(dest="command", required=True)
    demo_cmd = subs.add_parser("demo", help="render a preview, offline")
    demo_cmd.add_argument("--week", type=date.fromisoformat, default=date(2026, 11, 30))
    for name, text in [("tick", "run one cycle"), ("sweep", "run the photo permission sweep now")]:
        subs.add_parser(name, help=text).add_argument("--config", type=Path, default=CONFIG)
    subs.add_parser("accounts", help="read connected destination IDs for setup")
    args = parser.parse_args()
    os.umask(0o077)
    if args.command == "demo":
        print(demo(args.week))
        return 0
    if args.command == "accounts":
        accounts()
        return 0
    cfg = json.loads(args.config.expanduser().read_text())
    validate_config(cfg)
    with State(DATA / "ledger") as store:
        cycle = Cycle(
            cfg, store, Blotato(secret("BLOTATO_API_KEY")), lambda: approvals_repo(cfg), Claude(cfg["claude"], store)
        )
        if args.command == "tick":
            return 0 if cycle.run() else 1
        cycle.permissions(force=True)
        flush(store, cfg["notificationEmail"])
        print("Permission sweep " + ("not finished: see the email." if cycle.failed else "finished."))
        return int(cycle.failed)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BlockingIOError:
        sys.exit(0)  # another cycle holds the lock
    except Exception as exc:
        print(
            f"Cycle unavailable ({type(exc).__name__}). Check setup and the local ledger.", file=sys.stderr
        )
        sys.exit(1)
