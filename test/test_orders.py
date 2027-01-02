"""C471, C489 and C499: random orders of what Hank, the office and the services do in one week. Who made each post is
known here from the simulated Blotato itself, never from the ledger.

After every check: only what was the Mini's at that moment was deleted, and only for a closing or a withdrawal. What must go is
gone or, if Blotato refused or did not find it, named, and a second email follows if it goes out. Each photo that a post may
wait with was asked about. Every other waiting post of a closed, withdrawn or removed slot was named, also at least 30 minutes before its time. No
email names a post that the newest answer no longer shows."""

import json
import random
import re
from collections import Counter
from contextlib import suppress
from copy import deepcopy
from datetime import datetime, timedelta
from unittest.mock import patch
from urllib.error import HTTPError

from base import SUNDAY
from test_calendar import OTHER, Calendar
from test_known import MONDAY, at
from test_look import Look

from social import runtime, sweep
from social.planner import BRANDS, CT, LABELS, caption

KEPT = ("E2", "A2", "A3", "A7")  # A7 has no photo
LISTED = re.compile(r" CT · .* · (no )?photo · ")


class Examples(Look):
    def setUp(self):
        super().setUp()
        self.approved()
        self.tick()
        self.mail.clear()

    def hide(self, *ids, after=None):
        """Blotato does not show these. after: the page with this entry number fails."""
        real = self.web.blotato

        def blotato(method, path, query, body):
            if (method, path) != ("GET", "/v2/schedules"):
                return real(method, path, query, body)
            if after is not None and int(query.get("cursor", 0)) >= after:
                raise TimeoutError
            kept = self.web.schedules
            self.web.schedules = {i: s for i, s in kept.items() if i not in ids}
            try:
                return real(method, path, query, body)
            finally:
                self.web.schedules = kept

        self.web.blotato = blotato
        return real

    def test_a_page_that_fails_hides_no_withdrawal(self):
        """P0: page two timed out, and the withdrawn photo of a post on page one was never asked about."""
        self.by_hand("office", "2026-12-03T18:15:00Z", OTHER)  # in the slot of job 704
        self.web.schedules = {"office": self.web.schedules.pop("office")} | self.web.schedules
        self.web.labels.update({"704": [], "706": []})
        sent = len(self.web.sent)
        self.hide(after=1)
        self.tick(MONDAY)
        self.assertEqual(self.data["withdrawn"].keys(), {"companycam/104", "companycam/106"})
        self.assertEqual((len(self.web.schedules), len(self.web.sent)), (30, sent))  # also those of the pages that failed
        self.assertIn("By hand: office", self.checks()[0].split("ONLY YOU CAN DELETE THEM")[1])
        self.assertIn("More may wait there than is named here", self.checks()[-1])

    def test_a_copy_that_was_missing_at_the_closing_comes_down_when_it_shows_again(self):
        own = self.one("acacia/2026-12-01/facebook")
        self.web.schedules["copy"] = dict(deepcopy(self.web.schedules[own]), sid="copy", scheduledAt="2026-12-04T20:00:00Z")
        self.tick()
        real = self.hide("copy")
        self.close(MONDAY)
        self.tick(MONDAY + timedelta(hours=1))
        self.tick(MONDAY + timedelta(hours=2))
        self.assertEqual(self.web.schedules.keys(), {"copy"})
        self.web.blotato = real
        self.tick(at(1, 9))
        self.assertEqual(self.web.schedules, {})

    def test_a_page_that_fails_skips_no_job(self):
        """P0: nothing in the calendar is about job 704, whose posts were left out. Only its job shows the withdrawal."""
        self.fresh()
        self.web.schedules.clear()
        self.repo.__init__()
        self.approved(" drop A4")
        self.hide(after=0)
        self.web.labels["704"] = []
        self.tick(MONDAY)
        self.assertEqual(self.data["withdrawn"].keys(), {"companycam/104"})

    def test_the_old_issue_stays_open_while_a_moved_post_may_wait_and_closing_it_deletes_that_one(self):
        own = self.one("acacia/2026-12-06/instagram")
        self.move(own, "2026-12-10T20:00:00Z")
        self.web.schedules[own]["draft"]["content"].update(text="Others", mediaUrls=[OTHER])
        self.advance(at(6, 20))
        real = self.hide(own)
        self.advance(at(7, 9))  # one answer without it does not prove that it is gone
        self.assertIn(1, self.repo.open())
        self.web.blotato = real
        self.advance(at(7, 10))
        self.repo.by_hank.add(1)
        self.advance(at(7, 11))
        self.assertNotIn(own, self.web.schedules)

    def test_a_double_that_is_over_when_mail_works_again_is_not_told(self):
        self.by_hand("twin", "2026-12-01T18:15:00Z")
        with patch("social.mail.send_email", side_effect=OSError), suppress(OSError):
            self.tick(MONDAY)
        self.hank_deletes("twin")
        self.tick(MONDAY + timedelta(hours=1))
        self.assertNotIn("more than one post", str(self.subjects()))


class Orders(Calendar):
    LIMIT = 3600  # 60 weeks take two minutes, and far longer on a busy Mini
    FIRST, RUNS = 0, 60

    def setUp(self):
        super().setUp()
        self.enterContext(patch("social.runtime.os.fsync"))  # only the disk's own safety, and slow
        self.web.labels["707"] = []
        self.tick()
        batches = [self.data["drafts"][f"{brand}/2026-11-30"]["batch"] for brand in BRANDS]
        self.days = {day["id"]: dict(
            id=day["id"], brand=batch["brand"], time=datetime.fromisoformat(day["time"]),
            words={p: caption(batch["brand"], day, p) for p in LABELS},
            job=day["photo"] and day["photo"]["source"].get("project_id")) for batch in batches for day in batch["days"]}
        self.line = f"/approve {self.code()} drop " + " ".join(sorted(self.days.keys() - set(KEPT)))
        self.files = (self.root / "state.json").read_text(), runtime.MARK.read_text()
        self.photos = {file: file.read_bytes() for file in (self.root / "photos").iterdir()}  # a week that is over drops them
        self.before = deepcopy({k: v for k, v in vars(self.web).items() if k not in ("test", "cfg")})
        self.was = deepcopy(vars(self.repo))
        self.blotato, self.waiting = self.web.blotato, sweep.waiting
        self.web.blotato = self.service
        self.enterContext(patch("social.sweep.waiting", self.reading))
        self.enterContext(patch("social.mail.send_email", self.send))

    def test_any_order(self):
        for seed in range(self.FIRST, self.FIRST + self.RUNS):
            with self.subTest(seed=seed):
                self.week(random.Random(seed))

    # The simulated world, and the truth about it

    def week(self, dice):
        (self.root / "state.json").write_text(self.files[0])
        runtime.MARK.write_text(self.files[1])
        for file, jpeg in self.photos.items():
            file.write_bytes(jpeg)
        vars(self.web).update(deepcopy(self.before))
        vars(self.repo).clear()
        vars(self.repo).update(deepcopy(self.was))
        self.data, self.now, self.dice, self.made, self.log = json.loads(self.files[0]), SUNDAY, dice, 0, []
        self.sent_as, self.uploads = {}, {}  # calendar ID: the day it was sent for. Address: that day
        self.proved, self.out, self.taken, self.last, self.closed = set(), set(), set(), {}, False
        # heard: the posts that an email named. named: when one first did so as the post is now, which the last hours must do.
        self.known, self.named, self.heard, self.owed = {}, {}, set(), set()
        self.cut = self.down = self.refusing = 0
        self.answer, self.timed_out = 503, set()  # how deletes fail. None: no answer, and then "not found"
        self.old, self.olds = {}, set()  # what the next answer still shows of a copy that he has just changed
        # refused: posts that must go and that the Mini could not delete. due: those of them that went out, as an email must
        # name them. public: what the emails named. lately: what the last two checks were shown, with the photos behind it.
        self.refused, self.owing, self.public, self.seen, self.lately = set(), Counter(), Counter(), set(), {}
        self.lose = dice.choice((None, None, "refused", "accepted"))  # one send gets no answer
        # wrong: collected here, because the program catches whatever is raised inside a request or an email.
        self.lost, self.late, self.served, self.wrong = set(), {}, set(), []
        if dice.random() < .7:
            self.approve()
            lost = self.lose
            for _ in range(3 if lost else 1):
                self.check()
            self.assertEqual((len(self.web.schedules), len(self.proved)),  # or this test would prove nothing
                             {None: (10, 10), "refused": (9, 9), "accepted": (10, 9)}[lost])
        actions = [self.by_hand_now] * 4 + [self.copy, self.move_one, self.move_one, self.edit, self.edit, self.swap, self.swap,
                   self.withdraw, self.withdraw, self.take_out, self.close_week, self.pages_fail, self.pages_fail, self.miss,
                   self.hide, self.mail_down, self.approve, self.refuse, self.refuse,
                   self.take_over, self.take_over]
        for _ in range(dice.randint(6, 11)):
            self.until(self.now + timedelta(minutes=dice.choice((15, 45, 120, 400, 900))))
            action = dice.choice(actions)
            self.log.append(f"{self.now:%a %H:%M} {action.__name__}")
            action()
            if dice.random() < .8:
                self.check()
        self.cut = self.down = 0
        self.refusing, self.answer = dice.choice((0, 999)), dice.choice((503, 404, None))
        self.check()
        self.until(SUNDAY + timedelta(days=8))
        self.assertEqual(self.owing - self.public, Counter(), ("went out, and no second email", self.log))
        self.check()
        before = self.public.copy()
        self.check()
        self.assertEqual(self.public, before, ("named again", self.log))

    def until(self, end):
        """Blotato publishes what is due. The two checks that matter most for a post, 45 and 30 minutes ahead, are always made."""
        while True:
            checks = {self.due(i) - timedelta(minutes=m) for i in self.web.schedules if self.must_name(i) or self.must_go(i)
                      for m in (45, 30)} | ({self.now + timedelta(minutes=15)} if self.owing - self.public else set())
            dues = {self.due(i) for i in self.web.schedules}
            steps = [t for t in checks if self.now < t <= end] + [t for t in dues if t <= end]
            if not steps:
                break
            self.now = max(self.now, min(steps))
            if min(steps) in checks:
                self.check()
            for i in [i for i in self.web.schedules if self.due(i) <= self.now]:
                if self.form(i) in self.owed:
                    self.assertLessEqual(self.named.get(self.shape(i), self.now), self.due(i) - timedelta(minutes=30),
                                         (i, self.shape(i), self.log))
                if i in self.refused and i in self.lately and self.must_go(i) and self.last[i] == self.shape(i):
                    self.owing[self.public_line(i)] += 1
                self.web.publish(i)
        self.now = max(self.now, end)

    def check(self):
        earlier, calls = self.seen, len(self.web.calls)
        self.seen, self.always = set(), None
        with suppress(OSError):  # Mail is down: the cycle stops at its last email
            self.tick()
        self.assertEqual(self.wrong, [], self.log)
        asked = {path.split("/")[3] for _, _, path in self.web.calls[calls:] if path.endswith("/labels")}
        self.lately = {i: days for i, days in self.lately.items() if i in self.seen | earlier and i in self.web.schedules}
        for i, days in self.lately.items():
            jobs = {str(self.days[day]["job"]) for day in days if day not in self.taken and self.days[day]["job"]}
            self.assertTrue(self.due(i) <= self.now or jobs <= asked, ("nobody asked about its photo", i, jobs, self.log))
        for i in self.always or ():
            if i in self.web.schedules and self.must_go(i):
                self.assertTrue(self.refusing or self.cut and i not in self.proved, ("not deleted", i, self.log))
                self.refused.add(i)
                self.assertTrue(self.down or i in self.heard, ("refused and not named", i, self.log))
        if not self.down:
            for i in self.seen & self.web.schedules.keys():
                if self.must_name(i) and self.due(i) > self.now:
                    self.assertIn(i, self.heard, ("not named", i, self.shape(i), self.log))
                    if self.due(i) - self.now >= timedelta(minutes=30):
                        self.owed.add(self.form(i))
        self.cut, self.down, self.refusing = (max(0, n - 1) for n in (self.cut, self.down, self.refusing))
        self.lost = set()

    def service(self, method, path, query, body):
        if method == "DELETE":
            i = path.split("/")[-1]
            if i in self.web.schedules:
                if not self.must_go(i):
                    self.wrong.append(("deleted, and not the Mini's or for no reason", i, self.shape(i)))
                if self.refusing:
                    if not self.answer and i not in self.timed_out:
                        self.timed_out.add(i)
                        raise TimeoutError
                    self.timed_out.discard(i)
                    raise HTTPError("https://example.invalid", self.answer or 404, "mock", {}, None)
                self.known.pop(i, None)
        if (method, path) == ("GET", "/v2/schedules"):
            start = int(query.get("cursor", 0))
            self.served = self.served if start else set()
            if self.cut and start >= 4 * self.page:
                if self.how == "timeout":
                    raise TimeoutError
                if self.how == "503":
                    raise HTTPError("https://example.invalid", 503, "mock", {}, None)
                return dict(items=[], count="99")
            kept = self.web.schedules
            self.web.schedules = {i: self.old.get(i, s) for i, s in kept.items()
                                  if i not in self.lost and self.late.get(i, self.now) <= self.now}
            try:
                page = self.blotato(method, path, query, body)
                self.served |= {item["id"] for item in page["items"]}
                page = deepcopy(page)
                for item in page["items"]:
                    self.old.pop(item["id"], None)
                return page
            finally:
                self.web.schedules = kept
        if (method, path) != ("POST", "/v2/posts"):
            return self.blotato(method, path, query, body)
        when = datetime.fromisoformat(body["scheduledTime"])
        day = next(d["id"] for d in self.days.values() if d["time"] == when and body["post"]["accountId"].startswith(d["brand"]))
        self.uploads.update(dict.fromkeys(body["post"]["content"]["mediaUrls"], day))
        lost, self.lose = day == "A2" and self.lose, self.lose if day != "A2" else None
        if lost == "refused":
            raise TimeoutError
        answer = self.blotato(method, path, query, body)
        if lost:
            raise TimeoutError
        self.sent_as[f"schedule-{len(self.web.sent)}"] = day
        return answer

    def reading(self, api, only=None):
        """Each answer of the calendar: what it showed, and whether it was whole."""
        whole = False
        try:
            found = self.waiting(api, only)
            if not only:
                self.known, whole = {}, True
            return found
        finally:
            ids = self.served
            self.known |= {i: self.shape(i) for i in ids}
            self.seen |= ids
            if not only:
                self.always = ids if self.always is None else self.always & ids
            self.last |= {i: self.shape(i) for i in ids}
            exact = Counter(map(self.exactly, ids))
            self.proved |= {i for i in ids if self.sent_as.get(i) and (
                self.slots_of(i) if self.sent_as[i] == "A7" else whole and self.exactly(i) and exact[self.exactly(i)] == 1)}
            self.lately |= {i: self.behind(i) for i in ids}

    def send(self, to, subject, body):
        if self.down:
            raise OSError
        if "They may be public" in body:
            self.public.update(line.split(" · UNKNOWN")[0].split(" · made by")[0].strip() for line in
                               body.split("They may be public")[1].split("\n\n")[0].splitlines()[1:])
        for line in body.splitlines():
            if LISTED.search(line):
                if not any(shape in line for shape in [*self.known.values(), *self.olds]):
                    self.wrong.append(("an email names what is known to be gone", line))
                for i, shape in self.known.items():
                    if shape in line:
                        self.heard.add(i)
                        self.named.setdefault(shape, self.now)

    def shape(self, i):
        post = self.web.schedules[i]
        content, platform = post["draft"]["content"], post["draft"]["target"]["targetType"]
        return " · ".join([f"{self.due(i):%a %b %d, %I:%M %p} CT", BRANDS[self.brand(i)], LABELS[platform],
                           "photo" if content["mediaUrls"] else "no photo", content["text"][:60].strip()])

    def form(self, i):
        return i, self.shape(i)

    def due(self, i):
        return datetime.fromisoformat(self.web.schedules[i]["scheduledAt"]).astimezone(CT)

    def brand(self, i):
        return self.web.schedules[i]["draft"]["accountId"].split("-")[0]

    def addresses(self, i):
        return [self.uploads[u] for u in self.web.schedules[i]["draft"]["content"]["mediaUrls"] if u in self.uploads]

    def ours(self, i):
        """The days whose upload is behind it: it carries one, or it is the very post that the Mini sent with a photo."""
        return self.addresses(i) + [day for day in [self.sent_as.get(i)] if day and self.days[day]["id"] != "A7"]

    def behind(self, i):
        """The days whose upload the Mini can know to be behind it now."""
        return self.addresses(i) + [day for day in self.ours(i) if i in self.proved]

    def exactly(self, i):
        """(day, feed) if it is exactly what the Mini sent with a photo."""
        post, platform = self.web.schedules[i]["draft"], self.web.schedules[i]["draft"]["target"]["targetType"]
        return next(((day, platform) for day in self.addresses(i) if self.days[day]["time"] == self.due(i)
                     and self.days[day]["words"][platform] == post["content"]["text"]
                     and self.days[day]["brand"] == self.brand(i)), None)

    def public_line(self, i):
        day = next(filter(self.gone, self.behind(i)))
        return (f"{BRANDS[self.brand(i)]} {day} · {LABELS[self.web.schedules[i]['draft']['target']['targetType']]} · "
                f"{self.due(i):%a %b %d, %I:%M %p} CT")

    def slots_of(self, i):
        post = self.web.schedules[i]["draft"]
        return [d["id"] for d in self.days.values() if d["brand"] == self.brand(i) and (
            d["time"] == self.due(i) or d["words"][post["target"]["targetType"]] == post["content"]["text"]
            and SUNDAY.date() < self.due(i).date() <= SUNDAY.date() + timedelta(days=7))]

    def gone(self, day):
        return self.closed or day in self.out

    def must_go(self, i):
        return any(map(self.gone, self.behind(i)))

    def must_name(self, i):
        if self.addresses(i) or self.ours(i) and i in self.proved:
            return False
        return any(map(self.gone, self.slots_of(i) + [self.sent_as.get(i)] * (i in self.proved)))

    # What can happen

    def pick(self):
        left = [i for i in self.web.schedules if self.due(i) > self.now + timedelta(minutes=20)]
        return self.dice.choice(left) if left else None

    def some_time(self):
        times = [d["time"] for d in self.days.values() if d["time"] > self.now + timedelta(hours=1)]
        if times and self.dice.random() < .7:
            return self.dice.choice(times).isoformat()
        return (self.now + timedelta(minutes=self.dice.choice((65, 200, 1500)))).replace(second=0).isoformat()

    def fresh_id(self, name):
        self.made += 1
        return f"{name}-{self.made}"

    def by_hand_now(self):
        platform, day = self.dice.choice(("facebook", "googlebusiness")), self.dice.choice([self.days[k] for k in KEPT])
        brand = day["brand"] if platform == "facebook" else "acacia"
        target = self.cfg["brands"][brand]["targets"][platform]
        place = {k: v for k, v in target.items() if k in ("pageId", "locationId")}
        i = self.fresh_id("hand")
        text = day["words"][platform] if self.dice.random() < .5 and brand == day["brand"] else f"Own words {self.made}"
        when = day["time"].isoformat() if self.dice.random() < .6 and day["time"] > self.now else self.some_time()
        urls = [f"https://storage.example.invalid/hand-{self.made}.jpg"] if self.dice.random() < .5 else []
        self.web.schedules[i] = dict(sid=i, scheduledAt=when, draft=dict(
            accountId=target["accountId"], target=dict(targetType=platform, **place),
            content=dict(text=text, platform=platform, mediaUrls=urls)))
        return i

    def copy(self):
        if one := self.pick():
            i = self.fresh_id("copy")
            self.web.schedules[i] = deepcopy(self.web.schedules[one]) | dict(sid=i)
            if self.dice.random() < .8:
                self.web.schedules[i]["scheduledAt"] = self.some_time()

    def take_over(self):
        """Hank makes a copy that the Mini has seen his own, and takes that photo out. One answer can still be old."""
        self.copy()
        self.check()
        if copies := [i for i in self.web.schedules if i.startswith("copy") and self.due(i) > self.now + timedelta(minutes=20)]:
            self.made, days = self.made + 1, self.addresses(copies[-1])
            self.now += timedelta(minutes=1)
            if self.dice.random() < .5:
                self.old[copies[-1]] = deepcopy(self.web.schedules[copies[-1]])
                self.olds.add(self.shape(copies[-1]))
            self.web.schedules[copies[-1]]["draft"]["content"].update(
                text=f"His own {self.made}", mediaUrls=[f"https://storage.example.invalid/own-{self.made}.jpg"])
            for day in days:
                self.take_out(day)

    def move_one(self):
        if one := self.pick():
            self.web.schedules[one]["scheduledAt"] = self.some_time()

    def edit(self):
        if one := self.pick():
            self.made += 1
            self.web.schedules[one]["draft"]["content"]["text"] = f"Edited {self.made}"

    def swap(self):
        if one := self.pick():
            self.made += 1
            other = [f"https://storage.example.invalid/swap-{self.made}.jpg"] * self.dice.randint(0, 1)
            self.web.schedules[one]["draft"]["content"]["mediaUrls"] = other

    def withdraw(self):
        job = self.dice.choice(("702", "703"))
        self.web.labels[job] = []
        self.out |= {d["id"] for d in self.days.values() if str(d["job"]) == job}

    def take_out(self, day=None):
        day = day or self.dice.choice(("E2", "A2", "A3"))
        self.out.add(day)
        self.taken.add(day)
        self.seen, self.always = set(), None
        text = self.cli("remove", self.code(), day)[1]  # he reads it on the screen
        self.heard |= {i for i, shape in self.known.items() if shape in text}

    def close_week(self):
        self.repo.by_hank.add(1)
        self.closed = True

    def approve(self):
        if not self.repo.comments and not self.closed:
            self.comment(self.line)

    def pages_fail(self):
        self.cut, self.page, self.how = self.dice.randint(1, 3), self.dice.randint(0, 2), self.dice.choice(("timeout", "503", "short"))

    def miss(self):
        self.lost = {i for i in self.web.schedules if self.dice.random() < .4}

    def hide(self):
        self.late[self.by_hand_now()] = self.now + timedelta(minutes=self.dice.choice((10, 40, 300)))

    def mail_down(self):
        self.down = self.dice.randint(1, 3)

    def refuse(self):
        """Blotato deletes nothing for some checks: it refuses, says "not found", or does not answer first."""
        self.refusing = self.dice.choice((1, 3, 999))
        self.answer = self.dice.choice((503, 404, None))
