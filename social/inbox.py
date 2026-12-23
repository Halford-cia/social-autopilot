"""Email Hank each new comment and DM. Blotato's API documents no notification of its own."""

import hashlib
from datetime import datetime, timedelta
from urllib.parse import quote, urlsplit

from .api import pages
from .mail import send_email
from .planner import BRANDS, LABELS

RETENTION = timedelta(days=45)


def event_ref(owner, kind, eid):
    return hashlib.sha256(f"{owner}/{kind}/{eid}".encode()).hexdigest()[:20]


def inbox_key(brand, platform, dest):
    return "/".join([brand, platform, dest["accountId"]] + ([dest["pageId"]] if dest.get("pageId") else []))


def incoming(api, platform, dest, since, now):
    for kind in ("comments", "messages"):
        params = dict(platform=platform, accountId=dest["accountId"], limit=100)
        if kind == "comments":
            params["since"] = since.isoformat()
        for item in pages(api.get, "/" + kind, **params):
            when = datetime.fromisoformat(item["createdAt"])
            if when < since:  # Both endpoints list newest first.
                break
            if when > now or item.get("platform") != platform:
                continue
            if kind == "comments":
                if item.get("isAuthor") is False and item.get("accountId") == dest["accountId"]:
                    yield kind, item
            elif item.get("direction") == "incoming":
                yield kind, item


def notification(brand, platform, dest, kind, item, post):
    label = BRANDS[brand]
    comment = kind == "comments"
    inbox_link = "https://business.facebook.com/latest/inbox/all"
    if platform == "instagram":
        inbox_link = ("Open Posts in the Blotato inbox: https://my.blotato.com/inbox" if comment
                      else "https://www.instagram.com/direct/inbox/")
    if platform == "facebook":
        account = post.get("account") or {}
        if account.get("id") and account["id"] != dest["accountId"]:
            return None
        page = (account.get("subaccount") or {}).get("id") if comment else item.get("recipientId")
        if page and page != dest["pageId"]:
            return None  # The connected login can administer both brands.
        if page:
            inbox_link += "?asset_id=" + quote(page, safe="")
        else:
            label = "Unassigned Page"

    link = (post.get("state") or {}).get("postUrl")
    if not link or urlsplit(link).scheme != "https":
        link = inbox_link
    if comment:
        post_id = item.get("postId") or item.get("platformPostId") or "unavailable"
        context = f"Post {post_id}\n{post.get('text') or '(Caption unavailable)'}"
    else:
        context = f"Direct conversation {item.get('conversationId') or item['id']} (no linked post)"
    subject = f"{label} · {LABELS[platform]} · {'comment' if comment else 'direct message'}"
    body = f"{context}\nReceived {item['createdAt']}\n\n{item.get('text') or '(No text supplied)'}\n\n{link}"
    return subject, body


def read_inbox(brand, platform, dest, store, now, api, recipient):
    state = store.data
    key = inbox_key(brand, platform, dest)
    cursors, starts = state["inboxSince"], state.setdefault("activated", {})
    if key not in cursors:
        cursors[key] = starts[key] = now.isoformat()
        store.save()
        return
    activated = datetime.fromisoformat(starts.setdefault(key, cursors[key]))
    cutoff = now - RETENTION
    since = max(cutoff, activated)
    # Creation time can precede the first successful read that includes an event. Once a day
    # scan the retained window again. Only a completed scan advances this destination's marker.
    reconciled = state.setdefault("inboxReconciled", {})
    full_scan = key not in reconciled or now - datetime.fromisoformat(reconciled[key]) >= timedelta(days=1)
    if not full_scan:
        since = max(since, datetime.fromisoformat(cursors[key]) - timedelta(minutes=5))
    # A new comment can be on an old or externally published post. Read published pages
    # lazily and reuse them across comments; a DM requires no post lookup.
    posts = pages(api.get, "/posts", platform=platform, status="published", source="all", limit=250,
                  since="1970-01-01T00:00:00Z", until=now.isoformat())
    cache = {}
    seen = state["inboxSeen"]
    for kind, item in incoming(api, platform, dest, since, now):
        # Both brands' Pages can share one Facebook login, so an unassigned arrival is emailed once.
        ref = event_ref(dest["accountId"] if platform == "facebook" else brand, kind, item["id"])
        if ref in seen:
            continue
        pid = item.get("postId") if kind == "comments" else None
        if pid and pid not in cache:
            for post in posts:
                cache[post["id"]] = post
                if post["id"] == pid:
                    break
        note = notification(brand, platform, dest, kind, item, cache.get(pid, {}))
        if note:
            # Sent directly, never through the saved outbox: customer text stays out of the ledger.
            send_email(recipient, *note)
            seen[ref] = item["createdAt"]
            store.save()
    cursors[key] = now.isoformat()
    if full_scan:
        reconciled[key] = cursors[key]
    state["inboxSeen"] = {r: stamp for r, stamp in seen.items() if datetime.fromisoformat(stamp) >= cutoff}
    store.save()


def process_inbox(brand, destinations, store, now, api, recipient):
    for platform, dest in destinations.items():
        if platform in ("instagram", "facebook"):
            read_inbox(brand, platform, dest, store, now, api, recipient)
