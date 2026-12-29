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
        if self.api(self.base)["private"] is not True:
            raise ValueError("Use a private repository for approvals")
        self.actor = self.api("user")["id"]
        self.cache = None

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
        """Issue body and comments, each with the author's numeric ID and whether anyone edited it.

        REST comments expose no editor, so moderators' edits are read from GraphQL. A comment counts
        as unedited only when GitHub reports no edit time, no editor and no creation edit. The bot
        never edits an issue's text, so the body is returned only under the same test: an edited
        preview reads as empty, and so does an issue that is closed or was ever closed. The caller then
        takes the week down. So a read that fails, does not report all of this, or finds an issue that
        this login did not write raises instead, and is tried again.
        """
        owner, name = self.base.split("/")[1:3]
        comments, cursor, body = [], None, ""
        for _ in range(50):
            data = self.api(
                "graphql",
                {"query": READ, "variables": dict(owner=owner, name=name, number=int(number), after=cursor)},
            )
            if data.get("errors"):
                raise RuntimeError("GitHub operation failed")
            issue = data["data"]["repository"]["issue"]
            if (issue.get("author") or {}).get("databaseId") != self.actor:
                raise RuntimeError("The preview was not written by this GitHub login")
            closings = issue["timelineItems"]["nodes"]
            if {"lastEditedAt", "editor", "includesCreatedEdit"} - issue.keys():
                raise RuntimeError("GitHub did not report the edits")
            if issue["state"] != "OPEN" or closings or not unedited(issue):
                return "", []
            body = issue["body"]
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
                return body, comments
            cursor = block["pageInfo"]["endCursor"]
        raise RuntimeError("GitHub operation failed")


def unedited(node):
    """GitHub reports no edit time, no editor and no creation edit (missing fields count as edited)."""
    return node.get("lastEditedAt") is None and node.get("editor") is None and node.get("includesCreatedEdit") is False


ACTOR = "...on User{databaseId} ...on Bot{databaseId}"
READ = (
    "query($owner:String!,$name:String!,$number:Int!,$after:String){repository(owner:$owner,name:$name)"
    "{issue(number:$number){body state lastEditedAt includesCreatedEdit editor{login} author{" + ACTOR + "}"
    " timelineItems(first:1,itemTypes:[CLOSED_EVENT]){nodes{__typename}}"
    " comments(first:100,after:$after)"
    "{pageInfo{hasNextPage endCursor} nodes{id body createdAt lastEditedAt includesCreatedEdit"
    " editor{login} author{" + ACTOR + "}}}}}}"
)
