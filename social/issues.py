"""GitHub Issues is the phone UI. The Mini only uses the existing gh login."""

import base64
import json
import re
import subprocess

from .sources import blob_sha


class Issues:
    def __init__(self, repo):
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
            raise ValueError("Set the private operations repository")
        self.base = "repos/" + repo
        self.web = "https://github.com/" + repo
        self.actor = self.api("user")["id"]
        self.cache = None

    def check(self, approver):
        """Needed before a preview is written or approved. Reading a closing needs only the login."""
        if self.api(self.base)["private"] is not True:
            raise ValueError("Use a private repository for approvals")
        if self.actor == approver:
            raise ValueError("Use a distinct bot identity for the Mini")

    def api(self, endpoint, body=None, paginate=False, method="POST"):
        args = ["gh", "api", endpoint]
        if paginate:
            args.extend(["--paginate", "--slurp"])
        if body is not None:
            args.extend(["--method", method, "--input", "-"])
        result = subprocess.run(
            args,
            input=json.dumps(body) if body is not None else None,
            text=True,
            capture_output=True,
            check=False,
            timeout=90,
        )
        if result.returncode:
            raise RuntimeError("GitHub operation failed")
        return json.loads(result.stdout)

    def find(self, title):
        if self.cache is None:
            blocks = self.api(self.base + "/issues?state=all&per_page=100", paginate=True)
            self.cache = {
                i["title"]: i["number"]
                for block in blocks
                for i in block
                if "pull_request" not in i and i["user"]["id"] == self.actor
            }
        return self.cache.get(title)

    def ensure(self, title, body):
        if self.find(title) is None:
            issue = self.api(self.base + "/issues", {"title": title, "body": body})
            self.cache[title] = issue["number"]
        return self.cache[title]

    def close(self, number):
        self.api(f"{self.base}/issues/{number}", {"state": "closed"}, method="PATCH")

    def reopen(self, number):
        self.api(f"{self.base}/issues/{number}", {"state": "open"}, method="PATCH")

    def link(self, number):
        return f"{self.web}/issues/{number}"

    def photo(self, path, data):
        """Store one screened photo in the private repository and return its page there.

        The name carries the photo's fingerprint, so after an interrupted draft the same file is
        found again: GitHub refuses the second write and the stored blob is compared instead."""
        endpoint = f"{self.base}/contents/{path}"
        try:
            self.api(
                endpoint,
                {"message": "Add " + path, "content": base64.b64encode(data).decode()},
                method="PUT",
            )
        except RuntimeError:
            if self.api(endpoint)["sha"] != blob_sha(data):
                raise
        return f"{self.web}/blob/HEAD/{path}"

    def read(self, number):
        """What Hank did with an issue: {"closed", "open", "body", "comments"}.

        closed: anyone but the Mini has closed it, now or ever. Only this takes posts down, so it does not depend
        on the text, and the Mini's own closing is told apart by who did it. body: None if the text was ever
        edited. A comment counts as unedited only when GitHub reports no edit time, no editor and no creation
        edit. An answer that is unclear about closing raises, and is tried again.
        """
        owner, name = self.base.split("/")[1:3]
        comments, cursor = [], None
        for _ in range(50):
            data = self.api(
                "graphql",
                {"query": READ, "variables": dict(owner=owner, name=name, number=int(number), after=cursor)},
            )
            if data.get("errors"):
                raise RuntimeError("GitHub operation failed")
            issue = data["data"]["repository"]["issue"]
            author = (issue.get("author") or {}).get("databaseId")
            closings = {(e.get("actor") or {}).get("databaseId") for e in issue["timelineItems"]["nodes"]}
            if closings - {author}:
                return dict(closed=True)
            if author != self.actor or issue["state"] != "OPEN" and not closings:
                raise RuntimeError("GitHub's answer is not clear, or this login did not write the preview")
            block = issue["comments"]
            for c in block["nodes"]:
                comments.append(
                    {
                        "id": c["id"],
                        "user": {"id": (c.get("author") or {}).get("databaseId")},
                        "body": c.get("body") or "",
                        "createdAt": c.get("createdAt"),
                        "edited": not unedited(c),
                    }
                )
            if not block["pageInfo"]["hasNextPage"]:
                return dict(closed=False, open=issue["state"] == "OPEN", comments=comments,
                            body=issue["body"] if unedited(issue) else None)
            cursor = block["pageInfo"]["endCursor"]
        raise RuntimeError("GitHub operation failed")


def unedited(node):
    """GitHub reports no edit time, no editor and no creation edit (missing fields count as edited)."""
    return node.get("lastEditedAt") is None and node.get("editor") is None and node.get("includesCreatedEdit") is False


ACTOR = "...on User{databaseId} ...on Bot{databaseId}"
READ = (
    "query($owner:String!,$name:String!,$number:Int!,$after:String){repository(owner:$owner,name:$name)"
    "{issue(number:$number){body state lastEditedAt includesCreatedEdit editor{login} author{" + ACTOR + "}"
    " timelineItems(last:100,itemTypes:[CLOSED_EVENT]){nodes{...on ClosedEvent{actor{" + ACTOR + "}}}}"
    " comments(first:100,after:$after)"
    "{pageInfo{hasNextPage endCursor} nodes{id body createdAt lastEditedAt includesCreatedEdit"
    " editor{login} author{" + ACTOR + "}}}}}}"
)
