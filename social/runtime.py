import fcntl
import json
import os
import subprocess
from datetime import date, datetime, time, timedelta
from itertools import combinations, product
from urllib.parse import quote

from .api import RemoteError, pages, secret
from .claude import RunLimit, validate_limits
from .digest import bounds, digest
from .inbox import inbox_key, process_inbox
from .media import media_picker, photo_permission_tag, recheck_company, recheck_repo
from .planner import (
    BRANDS,
    CT,
    LABELS,
    TIMES,
    b98b864_preview,
    caption,
    current_format,
    identity,
    plan,
    preview,
    replacement,
    verify_copy,
)
from .sources import check, refresh_repo
from .workflow import LATE_GRACE, bound, publish
from .writing import write_week


class State:
    """Run one tick at a time and fsync each write intent before contacting the API."""

    def __init__(self, root):
        self.root = root
        self.file = root / "state.json"

    def __enter__(self):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.lock = (self.root / "lock").open("a")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.data = (
                json.loads(self.file.read_text())
                if self.file.exists()
                else {
                    "batches": {},
                    "approvals": {},
                    "writes": {},
                    "inboxSince": {},
                    "inboxSeen": {},
                    "digests": {},
                }
            )
            if "events" in self.data or "threads" in self.data or "blotatoContacts" in self.data:
                # Keep overlap deduplication on upgrade. No thread ownership, contact budget or
                # reply receipt has a role in the read-only inbox.
                seen = self.data.setdefault("inboxSeen", {})
                for ref, row in self.data.pop("events", {}).items():
                    if row.get("time"):
                        seen[ref] = row["time"]
                self.data.pop("threads", None)
                self.data.pop("blotatoContacts", None)
                self.save()
        except BaseException:
            self.lock.close()
            raise
        return self

    def save(self):
        tmp = self.root / "state.tmp"
        with tmp.open("w") as out:
            json.dump(self.data, out, sort_keys=True)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, self.file)
        fd = os.open(self.root, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def __exit__(self, *_):
        self.lock.close()


def validate_config(cfg):
    validate_limits(cfg["claude"])
    owners = cfg["approverId"]
    if type(owners) is not int or owners < 1:
        raise ValueError("Set the GitHub numeric ID of the approver")
    if set(cfg["brands"]) != set(BRANDS):
        raise ValueError("Configure both brands")
    used = set()
    for brand, block in cfg["brands"].items():
        targets = block["targets"]
        required = {"instagram", "facebook"} | ({"googlebusiness"} if brand == "acacia" else set())
        if set(targets) != required or type(block["autoPublish"]) is not bool:
            raise ValueError("Check brand channels and autoPublish")
        for platform, dest in targets.items():
            fields = {"accountId"} | {"facebook": {"pageId"}, "googlebusiness": {"locationId"}}.get(
                platform, set()
            )
            if set(dest) != fields or not all(
                isinstance(v, str) and v.strip() and not v.startswith("<") for v in dest.values()
            ):
                raise ValueError("Set the account and destination IDs")
            identity = (platform, dest.get("pageId") or dest.get("locationId") or dest["accountId"])
            if identity in used:
                raise ValueError("A social destination belongs to only one brand")
            used.add(identity)


BRAND_WORDS = {"acacia": "acacia", "eden": "eden"}


def check_destinations(brand, cfg, api):
    """Resolve each configured destination to the name Blotato reports for it.

    Returns ({platform: {**configured IDs, "name": name}}, [(platform, reason)]). The IDs travel with
    the name so an approval binds the exact account and Page or location, not just a display name.
    A destination that is missing, on the wrong platform, unnamed, or named for the other brand is
    left out (held), and the rest keep working. A failure to list accounts at all raises.
    """
    targets = cfg["brands"][brand]["targets"]
    accounts = {item["id"]: item for item in api.get("/users/me/accounts")["items"]}
    other = next(word for b, word in BRAND_WORDS.items() if b != brand)
    resolved, problems = {}, []
    for platform, target in targets.items():
        aid = target["accountId"]
        account = accounts.get(aid) or {}
        if account.get("platform") != platform:
            problems.append((platform, "not connected on this platform"))
            continue
        if platform == "instagram":
            handle = account.get("username")
            name = "@" + handle.strip() if isinstance(handle, str) and handle.strip() else None
        else:
            try:
                subs = api.get("/users/me/accounts/" + quote(aid, safe="") + "/subaccounts")["items"]
            except (RemoteError, KeyError, TypeError):
                problems.append((platform, "destinations could not be read"))
                continue
            want = target.get("pageId") or target.get("locationId")
            match = [s for s in subs if s.get("accountId") == aid and s.get("id") == want]
            name = match[0].get("name") if len(match) == 1 else None
            if not match:
                problems.append((platform, "not connected"))
                continue
            name = name.strip() if isinstance(name, str) and name.strip() else None
        if not name:
            problems.append((platform, "no name reported"))
        elif other in name.casefold():
            problems.append((platform, "named for the other brand"))
        else:
            resolved[platform] = dict(target, name=name)
    return resolved, problems


def notice(issues, title, message):
    return issues.ensure("Social · " + title, message)


def adopt_legacy_cursors(brand, store):
    """Bind each cursor from a ledger that kept one cursor per platform (before 449r3) to its owner.

    The owner is the destination Hank had confirmed, with its IDs, when the previous version ran.
    This runs at the start of the first cycle on this version, before any approval in that cycle
    can change the confirmation. Without IDs that establish the owner (round-two ledgers stored
    names only), the old cursor is dropped and each destination starts at its first eligible cycle.
    """
    state = store.data
    cursors, starts = state["inboxSince"], state.setdefault("activated", {})
    confirmed = state.get("approvedDestinations", {}).get(brand, {})
    changed = False
    for platform in ("instagram", "facebook"):
        legacy = brand + "/" + platform
        if legacy not in cursors and legacy not in starts:
            continue
        owner = confirmed.get(platform)
        needed = ("accountId", "pageId") if platform == "facebook" else ("accountId",)
        if isinstance(owner, dict) and all(isinstance(owner.get(k), str) and owner[k] for k in needed):
            key = inbox_key(brand, platform, owner)
            if key not in cursors and legacy in cursors:
                cursors[key] = cursors[legacy]
                starts[key] = starts.get(legacy, cursors[key])
        cursors.pop(legacy, None)
        starts.pop(legacy, None)
        changed = True
    if changed:
        store.save()


# Blotato documents that an unmatched submission reads `in-progress` and that a polling deadline
# is not proof of failure. Past this deadline the row stops polling and needs a person.
POLL_DEADLINE = timedelta(hours=24)
DELIVERY_NOTES = {
    "held": {
        "source": "Not submitted: the photo's source was withdrawn or changed after the preview. "
        "Prepare any replacement in a new preview.",
        "destination": "Not submitted: the destination Blotato reports differs from the approved preview. "
        "Check the connected accounts before posting anything by hand.",
    },
    "unresolved": "Blotato still had not confirmed this post a day after its slot. Check it in Blotato's "
    "calendar and reconcile by hand. The Mini has stopped polling it.",
}


def audit_delivery(brand, store, now, api, issues):
    for key, row in store.data["writes"].items():
        if not key.startswith(brand + "/") or row["status"] in ("published", "expired"):
            continue
        if row["status"] in ("accepted", "scheduled") and (
            row["status"] != "scheduled" or datetime.fromisoformat(row["due"]) < now
        ):
            response = api.get("/posts/" + quote(row["id"], safe=""))
            status = response["status"]
            if status in ("scheduled", "published", "failed"):
                row["status"] = status
                if status == "published" and response.get("publicUrl"):
                    row["publicUrl"] = response["publicUrl"]
                store.save()
            if row["status"] in ("accepted", "scheduled") and datetime.fromisoformat(row["due"]) + POLL_DEADLINE < now:
                row["status"] = "unresolved"
                store.save()
        if row["status"] in ("uncertain", "failed", "held", "unresolved") and not row.get("issue"):
            note = DELIVERY_NOTES.get(row["status"])
            if isinstance(note, dict):
                note = note.get(row.get("reason"), "Not submitted. Check this row in Blotato.")
                if brand == "acacia" and row.get("reason") == "source":
                    note = (
                        "The Mini held this post because it could not verify the original photo, job or "
                        "customer permission. Check the photo tags and the project label in CompanyCam. "
                        "Prepare any replacement in a new preview."
                    )
            row["issue"] = notice(
                issues,
                key + " · check delivery",
                note or "Check the scheduled time and publication status in Blotato before any manual retry.",
            )
            store.save()


def source_checker(brand, cfg):
    """recheck(day) for publish: the photo's source must still be eligible and unchanged.

    The Stay Eden checkout is fetched from upstream once per cycle before any photo is checked, so a
    photo the owner removed on GitHub is held. If the fetch fails, no photo is cleared this cycle
    ("retry") and recheck.failed records why, for the caller's alert.
    """
    keys = {}

    def recheck(day):
        origin = day.get("source")
        if not isinstance(origin, dict):
            return "held"  # media with no recorded source cannot be rechecked
        try:
            if brand == "acacia" and origin.get("kind") == "companycam":
                if "k" not in keys:
                    keys["k"] = secret("COMPANYCAM_API_KEY")
                verdict = recheck_company(origin, keys["k"], permission_tag=photo_permission_tag(cfg))
                if verdict == "retry":
                    recheck.failed.append("CompanyCam")
                return verdict
            if brand == "eden" and origin.get("kind") == "repo":
                if "fetched" not in keys:
                    keys["fetched"] = False
                    refresh_repo(cfg["edenRepo"])
                    keys["fetched"] = True
                if not keys["fetched"]:
                    return "retry"
                return recheck_repo(origin, cfg["edenRepo"])
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            recheck.failed.append(type(exc).__name__)
            return "retry"
        return "held"

    recheck.failed = []
    return recheck


def weekly(brand, cfg, store, now, api, issues, writer, resolved=None):
    local = now.astimezone(CT).date()
    monday = local - timedelta(days=local.weekday())
    records = store.data["batches"]
    current_key = brand + "/" + monday.isoformat()
    established = any(k.startswith(brand + "/") and k < current_key and "batch" in r for k, r in records.items())
    last_slot = datetime.combine(monday + timedelta(days=6), time(*TIMES[brand][-1]), CT)
    current = local.weekday() == 0 or current_key in records or (established and now <= last_slot + LATE_GRACE)
    weeks = [monday] if current else []
    if local.weekday() == 6 or not current:
        weeks.append(monday + timedelta(days=7))
    targets = cfg["brands"][brand]["targets"]
    check(brand, cfg, live=True)
    drafting = None
    for start in weeks:
        record_key = brand + "/" + start.isoformat()
        draft = records.get(record_key, {})
        if "batch" in draft:
            continue

        def compose(brand, week, cards):
            if "captions" not in draft:
                draft["captions"] = write_week(brand, week, cards, writer)
                records[record_key] = draft
                store.save()
            return draft["captions"]

        try:
            pick = media_picker(brand, cfg, api, secret("COMPANYCAM_API_KEY") if brand == "acacia" else None)
            batch = plan(brand, start, pick, targets, compose=compose, destinations=resolved)
            records[record_key] = {"batch": batch}
            store.save()
        except RunLimit:
            raise
        except (RuntimeError, ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
            drafting = exc  # Existing approvals can still dispatch if another week's draft failed.
    applied = store.data.setdefault("appliedApprovals", {}).setdefault(brand, [])
    for week in weeks:
        record = records.get(brand + "/" + week.isoformat())
        if not record or "batch" not in record:
            continue
        # An approval applied in this pass can take over feeds from an earlier approval (a joint
        # correction that repeats an approved feed): one more pass lets it send at this slot.
        for _ in range(3):
            count = len(applied)
            for batch, holder, title, owned in list(
                previews(brand, week.isoformat(), record, targets, resolved, store, issues)
            ):
                publish_preview(brand, cfg, store, now, api, issues, batch, holder, title, resolved, owned)
            if len(applied) == count:
                break
    if drafting is not None:
        raise drafting


def earlier_render(record, issues, store):
    """True when the saved preview's issue holds the b98b864 rendering of its batch (names with no
    Page or location ID). That approval cannot match today's preview, so the week would otherwise
    stall with no error. The answer is kept once known; an issue body matching neither rendering
    (an edited preview) is not, and stays held by the exact-body check."""
    if record.get("render") in ("current", "b98b864"):
        return record["render"] == "b98b864"
    if issues is None or "issue" not in record:
        return False
    body, _ = issues.read(record["issue"])
    if body == preview(record["batch"]):
        record["render"] = "current"
    elif body == b98b864_preview(record["batch"]):
        record["render"] = "b98b864"
    else:
        return False
    store.save()
    return record["render"] == "b98b864"


def corrected_title(batch, token=None):
    token = token or identity(batch)
    return f"{BRANDS[batch['brand']]} · approve {batch['week']} · corrected destinations {token[:8]}"


def token_of(holder):
    """A saved preview's approval token. A correction recovered from its issue keeps the token Hank
    applied: it covered a held ID that the issue never showed and no ledger kept."""
    return holder.get("token") or identity(holder["batch"])


def title_of(brand, week, holder, record):
    if holder is record:
        return BRANDS[brand] + " · approve " + week
    feed = holder["batch"].get("reapproval")
    if feed:  # offered only by cfa3be6; still honored if Hank approved one
        return f"{BRANDS[brand]} · {LABELS[feed]} needs reapproval · {week} · {identity(holder['batch'])[:8]}"
    return corrected_title(holder["batch"], holder.get("token"))


def chain(record, legacy=False):
    """The week's previews, oldest first: the weekly preview (unless it bound names only), the
    corrections round six overwrote (recovered in the order Hank applied them; one that could not be
    established stays as `withdrawn`, naming its feeds with unknown IDs), then every saved correction.
    Each preview names some feeds, with the configured IDs and a verified destination or held."""
    out = ([] if legacy else [record]) + list(record.get("recovered", []))
    for holder in saved_corrections(record):
        out.append(holder)
        out += [holder["reapprovals"][p] for p in sorted(holder.get("reapprovals", {}))]
    return out


def named(holder):
    """{feed: configured IDs} for the feeds a preview names."""
    scope = holder.get("scope")
    return {p: t for p, t in holder["batch"]["targets"].items() if scope is None or p in scope}


def changes(later, earlier, platform):
    """A later preview changes a feed for an earlier one when it carries other configured IDs or
    verifies another destination. Naming the feed as held with the same IDs is no change: a joint
    correction made while Blotato could not read that feed never takes its approval away."""
    shown = later["batch"].get("destinations", {}).get(platform)
    return named(later).get(platform) != earlier["batch"]["targets"].get(platform) or (
        shown is not None and shown != earlier["batch"].get("destinations", {}).get(platform)
    )


def grants(holders, applied):
    """{feed: the preview whose approval covers that feed this week}.

    Approval is per destination. For each feed it is the most recently applied approval of a preview
    that verified the feed and is still current for it: no later preview changed that feed. A change
    to one feed therefore never takes approval from another, a changed feed needs a new approval
    (also when it changes back), and an older preview approved after a correction covers only the
    feeds it is still current for. Derived from the ledger alone, so an upgrade gives the same answer.
    """
    position = {}
    for i, holder in enumerate(holders):
        position.setdefault(token_of(holder), i)
    out = {}
    for token in applied:
        i = position.get(token)
        if i is None:
            continue
        holder = holders[i]
        shown = holder["batch"].get("destinations") or {}
        for platform, target in named(holder).items():
            if not bound(shown.get(platform), target):
                continue
            if any(platform in named(later) and changes(later, holder, platform) for later in holders[i + 1:]):
                continue
            out[platform] = holder
    return out


def destination_options(brand, state):
    """Every verified destination this brand's ledger has seen, for rebuilding a lost correction."""
    seen = {}
    for key, record in state["batches"].items():
        if key.startswith(brand + "/") and "batch" in record:
            for holder in chain(record):
                for p, d in (holder["batch"].get("destinations") or {}).items():
                    if isinstance(d, dict) and d not in seen.setdefault(p, []):
                        seen[p].append(d)
    for p, entries in confirmation_history(brand, state).items():
        for entry in entries:
            if isinstance(entry["destination"], dict) and entry["destination"] not in seen.setdefault(p, []):
                seen[p].append(entry["destination"])
    return seen


def ids(d):
    return {k: v for k, v in d.items() if k != "name"}


def target_options(brand, state):
    """Every configured destination (IDs only) this brand's ledger has saved or confirmed, for the
    configured IDs of a feed a lost correction showed as held."""
    seen = {}

    def add(p, t):
        if isinstance(t, dict) and t and t not in seen.setdefault(p, []):
            seen[p].append(t)

    for key, record in state["batches"].items():
        if key.startswith(brand + "/") and "batch" in record:
            for holder in chain(record):
                for p, t in (holder["batch"].get("targets") or {}).items():
                    add(p, t)
    for p, entries in confirmation_history(brand, state).items():
        for entry in entries:
            if isinstance(entry["destination"], dict):
                add(p, ids(entry["destination"]))
    return seen


def confirmed_options(brand, state):
    """{feed: destinations Hank's applied approvals confirmed}, as the ledger recorded them."""
    return {p: [e["destination"] for e in entries if isinstance(e["destination"], dict)]
            for p, entries in confirmation_history(brand, state).items()}


def approved_batch(original, token, confirmed, configured):
    """The correction whose token is exactly the one Hank applied, rebuilt from the ledger alone.

    Every applied approval recorded the destinations it verified, and a feed it showed as held kept
    configured IDs some saved preview or confirmation also carries. The token hashes the whole
    preview, so a match proves the feeds named, the destinations verified and every configured ID,
    held ones included. The issue text is not used: it is checked at every slot like any other."""
    feeds = [p for p in LABELS if p in original["targets"]]
    for size in range(1, len(feeds) + 1):
        for subset in combinations(feeds, size):
            choices = [[(d, ids(d)) for d in confirmed.get(p, [])] + [(None, t) for t in configured.get(p, [])]
                       for p in subset]
            for picked in product(*choices):
                shown = {p: d for p, (d, _) in zip(subset, picked) if d}
                targets = {p: t for p, (_, t) in zip(subset, picked)}
                for legacy in (True, False):
                    candidate = replacement(original, targets, shown, legacy=legacy)
                    if identity(candidate) == token:
                        return candidate
    return None


def rebuild(original, body, token, options, confirmed):
    """A correction with a held feed whose configured IDs no saved preview carries, rebuilt from the
    exact issue text Hank approved (the reader returns no text for an edited issue).

    The token cannot confirm IDs the issue does not show (an Instagram account ID, a Facebook login),
    so the match is kept only if a feed really was held, each verified destination is one Hank's
    approvals confirmed, it is the only match and no other saved destination renders the same line.
    The held feed's IDs stay unknown (None), so its mention still counts as a possible change."""
    def line(d):
        return d.get("name"), d.get("pageId"), d.get("locationId")

    if not body:
        return None
    feeds = [p for p in LABELS if p in original["targets"]]
    loose = []
    for size in range(1, len(feeds) + 1):
        for subset in combinations(feeds, size):
            choices = [[None] + options.get(p, []) for p in subset]
            for picked in product(*choices):
                if all(picked):
                    continue  # every target known: only the exact token (approved_batch) may match
                shown = {p: d for p, d in zip(subset, picked) if d}
                targets = {p: (ids(d) if d else None) for p, d in zip(subset, picked)}
                for legacy in (True, False):
                    candidate = replacement(original, targets, shown, legacy=legacy)
                    if preview(candidate, token) == body:
                        loose.append(candidate)
    if len(loose) != 1:
        return None
    found = loose[0]
    if all(d in confirmed.get(p, []) and all(q == d or line(q) != line(d) for q in options.get(p, []))
           for p, d in found["destinations"].items()):
        return found
    return None


def recover_overwritten(brand, week, record, store, issues):
    """Round six kept only its newest correction and dropped the one Hank had approved. The approval
    is still in the ledger (an applied token no saved preview produces) and its issue under a title
    that carries the token. Every such approval keeps its place in the week's history, in the order
    Hank applied them, whether or not it still stands:

    - Rebuilt exactly (the token proves it) when the ledger holds its destinations and IDs, whatever
      the state of its issue. Its issue, text and command are checked at every slot like any other, so
      a closed or edited one approves nothing and its feeds wait for a fresh approval; a feed it
      showed as held with unchanged IDs keeps the approval it had.
    - Otherwise rebuilt from its unedited text when a held feed's IDs are the only unknown.
    - Otherwise (closed, edited, or ambiguous) kept as withdrawn: it approves nothing and counts as a
      change to every feed it may have named, so an earlier approval never comes back for them.
    """
    corrections = saved_corrections(record)
    if not corrections:
        return
    state = store.data
    known = {token_of(h) for h in chain(record)}
    # The correction that overwrote it (round six kept one, so it is the earliest saved) named every
    # feed changed since Sunday. A feed it no longer names had changed back and returned to the weekly
    # preview under round six, so the old correction keeps no claim on it.
    latest_scope = set(corrections[0]["batch"]["targets"])
    lookups = None
    for token in state.get("appliedApprovals", {}).get(brand, []):
        if token in known:
            continue
        number = issues.find("Social · " + f"{BRANDS[brand]} · approve {week} · corrected destinations {token[:8]}")
        if number is None:
            continue  # another week's approval
        if lookups is None:
            lookups = destination_options(brand, state), confirmed_options(brand, state), target_options(brand, state)
        options, confirmed, configured = lookups
        found = approved_batch(record["batch"], token, confirmed, configured)
        if found is None:
            body, _ = issues.read(number)
            found = rebuild(record["batch"], body, token, options, confirmed)
        if found is not None:
            scope = sorted(set(found["targets"]) & latest_scope)
            entry = {"batch": found, "token": token, "issue": number, "scope": scope}
        else:
            scope = sorted(latest_scope)
            entry = {"batch": replacement(record["batch"], dict.fromkeys(scope), {}, legacy=True),
                     "token": token, "issue": number, "scope": scope, "withdrawn": True}
        record.setdefault("recovered", []).append(entry)
        known.add(token)
        store.save()


def adopt_unissued(holder, title, issues, store):
    """A preview saved by an earlier version whose issue was never opened. If the bot did open it and
    lost the reply, keep that issue and its exact wording. Otherwise no one has seen it: open it in
    the current wording (Hank receives the emails and handles replies)."""
    if "issue" in holder or "token" in holder or holder["batch"].get("previewVersion") == 2 or issues is None:
        return
    number = issues.find("Social · " + title)
    if number is not None:
        holder["issue"] = number
    else:
        holder["batch"]["previewVersion"] = 2
    store.save()


def confirmation_history(brand, state):
    """Use the saved confirmation for feeds that predate the change timeline."""
    history = state.get("destinationHistory", {}).get(brand, {})
    out = {p: list(h) for p, h in history.items() if h}
    for p, d in state.get("approvedDestinations", {}).get(brand, {}).items():
        if p not in out and isinstance(d, dict):
            out[p] = [{"since": None, "destination": d}]
    return out


def saved_corrections(record):
    corrections = list(record.get("priorReplacements", []))
    if "replacement" in record:
        corrections.append(record["replacement"])
    return corrections


def legacy_correction(original, combined):
    return "previewVersion" not in combined and combined.get("replaces") == identity(original)


def prior_legacy_approvals(original, combined, state):
    """Round six kept only the last correction, which repeated every feed changed since Sunday.

    Rebuild old corrections from the week's original content and the destinations confirmed
    together at each point in time. Only an exact applied token identifies a saved approval.
    """
    if not legacy_correction(original, combined):
        return
    brand = original["brand"]
    applied = state.get("appliedApprovals", {}).get(brand, [])
    wanted = set(applied) - {combined["replaces"], identity(combined)}
    if not wanted:
        return
    candidates = {}
    saved = []
    for key, record in state["batches"].items():
        if key.startswith(brand + "/"):
            for holder in (record, *saved_corrections(record)):
                targets = holder.get("batch", {}).get("targets")
                if targets and targets not in saved:
                    saved.append(targets)

    def subsets(feeds):
        for size in range(1, len(feeds) + 1):
            yield from combinations(feeds, size)

    def variants(configured, destinations):
        # A held ID counted toward the token but never entered confirmation history.
        # Other saved previews can supply that ID, never a destination to publish to.
        held = configured.keys() - destinations.keys()
        options = [configured]
        if held:
            for prior in saved:
                option = configured | {p: prior[p] for p in held & prior.keys()}
                if option not in options:
                    options.append(option)
        return options

    def collect(targets, shown):
        for feeds in subsets(targets):
            configured = {p: targets[p] for p in feeds}
            for verified in subsets(configured.keys() & shown.keys()):
                destinations = {p: shown[p] for p in verified}
                for variant in variants(configured, destinations):
                    earlier = replacement(original, variant, destinations, legacy=True)
                    token = identity(earlier)
                    if token in wanted:
                        candidates[token] = earlier

    # Keep narrower corrections recoverable even on ledgers without dated confirmations.
    collect(combined["targets"], combined["destinations"])
    changes = {}
    for platform, entries in confirmation_history(brand, state).items():
        for entry in entries:
            changes.setdefault(entry["since"] or "", {})[platform] = entry["destination"]
    shown = {}
    for stamp in sorted(changes):
        shown.update(changes[stamp])
        targets = {p: {k: v for k, v in dest.items() if k != "name"} for p, dest in shown.items()}
        collect(targets, shown)

    for token in reversed(applied):
        if token in candidates:
            yield candidates[token]


def previews(brand, week, record, targets, resolved, store, issues=None):
    """(batch, holder, title, owned feeds) for each preview that may post or be approved this week.

    Each feed is owned by its approval (`grants`) while that approval's destination is still the one
    configured and reported. Otherwise it waits on the newest preview naming it, and a feed whose
    configured IDs or verified name differ from that preview gets a correction naming only the
    changed feeds (all of them for a batch saved in the round-two format, which bound only names, or
    shown in the b98b864 rendering with no IDs). Rows already sent this week stay as they are."""
    batch = record["batch"]
    if batch["brand"] != brand or batch["week"] != week:
        raise ValueError("Pending batch does not match its week; review original batch")
    legacy = resolved is not None and (not current_format(batch) or earlier_render(record, issues, store))
    if issues is not None and resolved is not None:
        recover_overwritten(brand, week, record, store, issues)
    holders = chain(record, legacy)
    for holder in holders:
        adopt_unissued(holder, title_of(brand, week, holder, record), issues, store)
    applied = store.data.get("appliedApprovals", {}).get(brand, [])
    granted = grants(holders, applied)
    # The newest preview naming each feed is the one Hank would approve for it next.
    latest = {p: holder for holder in holders for p in named(holder)}
    owners, changed = {}, {}
    for p, target in targets.items():
        grant = granted.get(p)
        if grant is not None and grant["batch"]["targets"][p] == target and (
            not resolved or p not in resolved or grant["batch"]["destinations"][p] == resolved[p]
        ):
            owners[p] = grant  # approved and unchanged: no pending preview can take it away
            continue
        owner = latest.get(p)
        if owner is None or owner["batch"]["targets"].get(p) != target:
            changed[p] = target
        elif resolved and p in resolved:
            shown = owner["batch"].get("destinations", {}).get(p)
            # Feeds held in the original weekly preview stay held for the week.
            if (shown is not None or owner is not record) and shown != resolved[p]:
                changed[p] = target
        if p not in changed:
            owners[p] = owner
    if changed:
        if resolved is None:
            raise ValueError("Pending batch destinations changed; review original batch")
        # Only the changed feeds: every other feed keeps its approval or its pending preview.
        updated = replacement(batch, changed, resolved)
        corrections = saved_corrections(record)
        if corrections:
            # Distinct approval if the operator later changes back to a previously approved Page.
            updated["replaces"] = identity(corrections[-1]["batch"])
            record.setdefault("priorReplacements", []).append(corrections[-1])
        fresh = {"batch": updated}
        record["replacement"] = fresh
        holders.append(fresh)
        owners.update(dict.fromkeys(changed, fresh))
        store.save()
    for holder in holders:
        owned = {p: target for p, target in targets.items() if owners.get(p) is holder}
        # An open preview that owns nothing yet is still read, so Hank's approval of it is applied
        # and takes over the feeds it is current for (from the next cycle).
        waiting = "issue" in holder and token_of(holder) not in applied and any(
            targets.get(p) == t for p, t in named(holder).items()
        )
        if owned or waiting:
            yield holder["batch"], holder, title_of(brand, week, holder, record), owned


def publish_preview(brand, cfg, store, now, api, issues, batch, record, title, resolved, owned):
    block = cfg["brands"][brand]
    verify_copy(batch)
    check(
        brand,
        cfg,
        [caption(brand, day, p) for day in batch["days"] for p in day["platforms"]],
        live=True,
    )
    body = preview(batch)
    if "issue" not in record:
        record["issue"] = notice(issues, title, body)
        record["render"] = "current"
        store.save()
    issue_body, comments = issues.read(record["issue"])
    recheck = source_checker(brand, cfg)
    outcome = publish(
        batch,
        store.data,
        store.save,
        now,
        block["autoPublish"],
        cfg["approverId"],
        issue_body,
        comments,
        lambda payload: api.post("/posts", payload),
        clock=lambda: datetime.now(CT),
        current=resolved,
        recheck=recheck,
        targets=owned,
        token=record.get("token"),
    )
    if recheck.failed:
        notice(
            issues,
            f"{BRANDS[brand]} · photo source · {now.astimezone(CT).date()} needs attention",
            f"A photo's source could not be checked ({recheck.failed[0]}), so its posts were not "
            "submitted this cycle. They wait for a later cycle and expire if their slot passes.",
        )
    if outcome:
        held = ", ".join(LABELS[p] for p in sorted(outcome))
        continuing = set(batch["destinations"]).intersection(owned, resolved or {}) - outcome
        active = ", ".join(LABELS[p] for p in sorted(continuing))
        notice(
            issues,
            title + " · destinations changed",
            f"Automatic posting is held for {held}. Check the names and IDs in the preview "
            "and approve there if they are right."
            + (f" {active} keeps its existing schedule." if active else ""),
        )


# Write statuses that mean the Mini submitted the row to Blotato (held and expired rows never left).
SUBMITTED = ("uncertain", "accepted", "scheduled", "published", "failed", "unresolved")


def dated_receipt(history, start, due):
    """Digest only. Require a dated change this week, in effect throughout the slot."""
    for entry in reversed(history):
        if entry["since"] is None:
            break
        since = datetime.fromisoformat(entry["since"])
        if since <= due + LATE_GRACE:
            return entry["destination"] if start <= since <= due else None


def delivered(brand, store, week):
    """Per feed, the destinations the Mini submitted this week's rows to, in slot order.

    Each write names the token of the preview it went out under, and the week's saved previews (the
    original and its replacement) carry each feed's destination with its IDs. Only an approved
    preview, or an automatic week to the confirmed destinations, ever submits, so this is what Hank
    confirmed, as delivered. Returns ({platform: [(due, destination)]}, {platform with a submitted
    row whose destination cannot be recovered}).
    """
    record = store.data["batches"].get(brand + "/" + week) or {}
    known = {}
    legacy = []
    for holder in chain(record) if "batch" in record else ():
        if holder.get("withdrawn"):
            continue  # an approval that could not be rebuilt: its receipts use the dated evidence below
        batch = holder["batch"]
        known[token_of(holder)] = batch
        if holder in saved_corrections(record) and legacy_correction(record["batch"], batch):
            legacy.append(batch["destinations"])
            for earlier in prior_legacy_approvals(record["batch"], batch, store.data):
                known.setdefault(identity(earlier), earlier)
    lo, hi = bounds(week)
    applied = store.data.get("appliedApprovals", {}).get(brand, [])
    history = store.data.get("destinationHistory", {}).get(brand, {})
    found, unknown = {}, set()
    for key, row in store.data["writes"].items():
        parts = key.split("/")
        if len(parts) != 3 or parts[0] != brand or row.get("status") not in SUBMITTED:
            continue
        platform = parts[2]
        try:
            due = datetime.fromisoformat(row["due"])
        except (KeyError, TypeError, ValueError):
            if lo.date().isoformat() <= parts[1] < hi.date().isoformat():
                unknown.add(platform)
            continue
        if not lo <= due < hi:
            continue
        token = row.get("batch")
        dest = ((known.get(token) or {}).get("destinations") or {}).get(platform)
        if legacy and token not in known and token in applied:
            # An overwritten correction left a receipt but no reproducible batch. The
            # dated confirmation and surviving preview must agree on the exact Page.
            dated = dated_receipt(history.get(platform, []), lo, due)
            if dated and any(shown.get(platform) == dated for shown in legacy):
                dest = dated
        if isinstance(dest, dict) and dest.get("accountId"):
            found.setdefault(platform, []).append((due, dest))
        else:
            unknown.add(platform)
    for rows in found.values():
        rows.sort(key=lambda r: r[0])
    return found, unknown


def same_destination(a, b):
    return all(a.get(k) == b.get(k) for k in ("accountId", "pageId", "locationId"))


def digest_targets(brand, store, week):
    """The destinations each feed posted to that week, with the time each took effect, independent
    of this cycle's lookups and of the current config. Returns (targets, unclear feeds).

    Dated approval changes determine the boundary exactly. Old ledgers only have delivery
    evidence, sometimes followed by a newer confirmation history. Reconstruct the earlier
    interval from those submissions, keeping all dated confirmations.
    """
    sent, unclear = delivered(brand, store, week)
    out = confirmation_history(brand, store.data)
    for p, rows in sent.items():
        existing = out.get(p, [])
        dated = [entry for entry in existing if entry["since"] is not None]
        cutoff = datetime.fromisoformat(dated[0]["since"]) if dated else None
        entries = []
        for due, dest in rows:
            if cutoff is not None and due >= cutoff:
                break
            if not entries or not same_destination(entries[-1]["destination"], dest):
                entries.append({"since": due.isoformat() if entries else None, "destination": dest})
        if entries:
            out[p] = entries + dated
    return out, unclear


MEASURED = ("instagram", "facebook")


def monday_digest(brand, store, now, api, issues):
    """The digest waits while an IG/FB destination is still unknown (no preview named it and Hank has
    not confirmed it), so the first Monday does not close an empty report before the first approval.
    By Sunday it is posted anyway, marked partial, naming what could not be measured."""
    local = now.astimezone(CT).date()
    previous = local - timedelta(days=local.weekday() + 7)
    # Manual Blotato posts leave no local batch. Walk the brand's calendar from its
    # earliest draft or report, including holes before a later successful digest.
    prefix = brand + "/"
    known = store.data["batches"].keys() | store.data["digests"].keys()
    first = min([previous] + [date.fromisoformat(k[len(prefix):]) for k in known if k.startswith(prefix)])
    for days in range(0, (previous - first).days + 1, 7):
        week = (first + timedelta(days=days)).isoformat()
        digest_key = prefix + week
        if digest_key in store.data["digests"]:
            continue
        targets, unclear = digest_targets(brand, store, week)
        missing = [p for p in MEASURED if p not in targets]
        if missing and week == previous.isoformat() and local.weekday() < 6:
            continue
        lo, hi = bounds(week)
        rows = pages(
            api.get,
            "/posts",
            status="published",
            since=lo.isoformat(),
            until=(hi - timedelta(milliseconds=1)).isoformat(),
        )
        published = {}
        for key, receipt in store.data["writes"].items():
            if not key.startswith(brand + "/") or receipt.get("status") != "published":
                continue
            _, day, platform = key.split("/")
            if platform in MEASURED and week <= day < hi.date().isoformat():
                published.setdefault(platform, []).append(receipt.get("publicUrl"))
        report = digest(brand, week, targets, rows, published=published)
        if missing:
            report += (
                "\n\nPartial: not measured: "
                + ", ".join(LABELS[p] for p in missing)
                + ". No preview named it that week and it was not confirmed by Sunday."
            )
        unclear = [p for p in MEASURED if p in unclear]
        if unclear:
            report += (
                "\n\nPartial: "
                + ", ".join(LABELS[p] for p in unclear)
                + ": the destination of some posts the Mini submitted that week could not be recovered from "
                "the saved previews, so those posts may be missing from the totals above."
            )
        store.data["digests"][digest_key] = notice(issues, BRANDS[brand] + " · digest " + week, report)
        store.save()


def tick_brand(brand, cfg, store, now, api, issues, writer):
    targets = cfg["brands"][brand]["targets"]
    day = now.astimezone(CT).date()
    adopt_legacy_cursors(brand, store)
    try:
        resolved, problems = check_destinations(brand, cfg, api)
    except (RuntimeError, ValueError, KeyError, TypeError) as exc:
        notice(
            issues,
            f"{BRANDS[brand]} · destinations · {day} needs attention",
            f"Blotato's connected accounts could not be read ({type(exc).__name__}). Nothing for this brand "
            "ran this cycle. The next cycle retries.",
        )
        raise
    failed = []
    for platform, reason in problems:
        failed.append(platform)
        notice(
            issues,
            f"{BRANDS[brand]} · {LABELS[platform]} destination · {day} needs attention",
            f"The configured {LABELS[platform]} destination is {reason} in Blotato. Its posts and inbox are "
            "paused; the brand's other verified destinations keep working. Reconnect it in Blotato and "
            "compare the IDs with `python -m social.cli accounts`.",
        )
    verified = {p: t for p, t in targets.items() if p in resolved}
    # The inbox acts only for accounts Hank confirmed by approving a preview that named them.
    confirmed = store.data.get("approvedDestinations", {}).get(brand, {})
    inbox_targets = {
        p: t for p, t in verified.items() if p != "googlebusiness" and confirmed.get(p) == resolved[p]
    }
    changed = [p for p in verified if p != "googlebusiness" and p in confirmed and confirmed[p] != resolved[p]]
    for platform in changed:
        failed.append(platform)
        notice(
            issues,
            f"{BRANDS[brand]} · {LABELS[platform]} inbox paused · {day}",
            f"Blotato now reports this {LABELS[platform]} as “{resolved[platform]['name']}”, and its name or "
            "configured ID differs from the account you approved. Its inbox is paused until you approve a "
            "week whose preview shows the right account.",
        )

    def inbox():
        if not inbox_targets:
            return
        process_inbox(brand, inbox_targets, store, now, api, cfg.get("notificationEmail"))

    stages = {
        "inbox": inbox,
        "digest": lambda: monday_digest(brand, store, now, api, issues),
        "weekly": lambda: weekly(brand, cfg, store, now, api, issues, writer, resolved),
        "delivery": lambda: audit_delivery(brand, store, now, api, issues),
    }
    for stage, run in stages.items():
        try:
            run()
        except RunLimit:
            raise
        except (RuntimeError, ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
            failed.append(stage)
            notice(
                issues,
                f"{BRANDS[brand]} · {stage} · {now.astimezone(CT).date()} needs attention",
                f"The {stage} operation stopped ({type(exc).__name__}). Check the Mini configuration and "
                "the provider dashboard. The next cycle retries eligible work.",
            )
    if failed:
        raise RuntimeError("Incomplete stages: " + ", ".join(failed))
