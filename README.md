# Social autopilot

Every Sunday the Mini drafts a week of posts for Stay Eden (Instagram, Facebook) and Acacia Roofing (Instagram, Facebook, Google Business Profile). Hank approves the week once. The Mini then puts the posts in Blotato as scheduled posts.

From there **Blotato owns them**: the calendar, posting, edits, analytics and the comment and DM inbox.

The Mini does only what Blotato cannot:

1. Pick and screen photos, and write captions from reviewed facts.
2. Show Hank the whole week in one private preview.
3. After approval, check each Acacia photo's permission again, upload it and schedule the posts.
4. Every 15 minutes, delete scheduled Acacia posts whose job lost its **Photo OK** label, and email Hank.
5. Email Hank each new Instagram and Facebook comment or DM.

## Commands

Run these on the Mini, in `~/social/social-autopilot`. Each starts with `.venv/bin/python -m social.cli`.

| Command | What it does |
| --- | --- |
| `remove A4` | Deletes that photo's posts from Blotato's calendar now, confirms it, and never uses the photo again |
| `remove 12345` | The same for the photos used from CompanyCam job 12345 |
| `new-preview` | Replaces a week's preview with a new one under a new code |
| `sweep` | Checks every waiting Acacia photo's permission once, now |
| `confirm-accounts` | Confirms which accounts belong to which brand |
| `accounts` | Lists the account IDs in Blotato |

If a command says **NOT DONE**, **NOT CONFIRMED** or **NOT FINISHED**, it did not work completely. The same message says what to do.

## Approve a week

An email with a link arrives when the preview is ready. It is a GitHub issue in the private approvals repository, titled **Social · week of [Monday] · Stay Eden + Acacia Roofing · [code]**.

1. Check the account names under each brand.
2. Look through the posts. Each has a number: `E1` to `E7` for Stay Eden, `A1` to `A7` for Acacia.
3. Comment the `/approve …` line from the preview. To leave posts out, add them to the end of the line:

| Comment | Result |
| --- | --- |
| `/approve 1a2b3c4d5e6f` | The whole week is scheduled |
| `/approve 1a2b3c4d5e6f drop A3` | A3 is left out on every feed |
| `/approve 1a2b3c4d5e6f drop A3 E5-fb` | A3 is left out, and E5 is left out on Facebook only (`-ig`, `-fb`, `-gbp`) |

The Mini reads the issue every 15 minutes. It then emails what was scheduled, and what was not and why.

- Before the approval the Mini only reads from Blotato (accounts, calendar, inbox). No caption, photo or post goes there. The screened preview photos are stored in the private approvals repository.
- An approval is used once. After that, change posts in Blotato's calendar.
- Only a new, unedited comment from Hank's account counts, and the latest `/approve` line decides. If a line cannot be read, nothing is scheduled and an email says why.
- **Closing the issue or editing its text cancels the preview for good.** Reopening it does nothing. So leave it open until the email says the week is in Blotato. If it is closed while some posts still wait, those are not scheduled. Posts already in Blotato stay there, and the email says how many.
- A late approval schedules only the posts still at least 5 minutes away.
- If one brand cannot be drafted, the other brand's preview opens alone at 6 PM on Sunday. The late brand gets its own preview if it is ready by Monday.

### Get a new preview

```sh
.venv/bin/python -m social.cli new-preview
```

Use it after a cancelled preview, after correcting an account, or if you want another draft. The old preview is closed and its code stops working. The new one arrives by email after the next cycle, and it needs its own approval.

Posts already in Blotato, marked **UNKNOWN** or taken out for permission stay as they are and are not offered again. Posts that were dropped, held or refused are offered again while their time is still ahead. The command takes the latest week; for another one add its Monday, such as `--week 2026-11-30`.

## Acacia photo permission

When a customer agrees, the office adds **Photo OK** to the job in CompanyCam as a **project label**. The PM's `after` and `drone` tags stay on the photo itself, and any third photo tag rules the photo out. To use another label, set `brands.acacia.photoPermissionTag`.

**If a customer changes their mind:**

1. Remove the **Photo OK** label from the job in CompanyCam. The Mini deletes the job's waiting posts at its next cycle.
2. If it cannot wait, run `.venv/bin/python -m social.cli remove 12345` with the job number, or `remove A4` with the post number. It is finished only when it prints **CONFIRMED**.
3. Take down posts that are already published yourself, on the platform. The Mini cannot.

The job number is in the Mini's emails and at the end of the job's address in CompanyCam's web app.

`remove` blocks the photos the Mini has already used or drafted, not the whole job. Only removing the label keeps the job's other photos out. It also works for Stay Eden photos (`remove E2`).

The label is checked three times:

| When | If the label is missing |
| --- | --- |
| Before a photo is downloaded for the preview | The photo is skipped |
| After approval, right before the upload | The photo is not uploaded and its posts are not scheduled |
| At the start of every cycle, for every Acacia photo post still in Blotato's calendar | The posts are deleted and Hank gets an email |

- Cycles start every 15 minutes. One that is drafting photos can take much longer, and the next check waits for it. Commands answer **NOT DONE** meanwhile: if a post cannot wait, delete it in Blotato's calendar.
- Posts are found by their photo, so posts Hank moved, reworded or copied are found too. If Hank swaps the photo in Blotato, the Mini can no longer tie that post to the job.
- If a label goes just before the slot, the email says **ALREADY PUBLISHED** or **MAY BE PUBLISHED**, for up to a day after it.
- If CompanyCam does not answer, nothing is deleted on a guess. The next cycle asks again, and Hank gets an email.
- If a delete fails, the email says **NOT DELETED**: delete that post in Blotato by hand.
- The photo file stays in Blotato's storage (its API documents no way to remove it) and in the private approvals repository.

Stay Eden uses its own photos from the stays repository. They are not customer photos and need no label.

## Setup on the Mini

Do the steps in order, in Terminal, signed in as the Mini user. Nothing runs by itself until step 9.

Have ready: the Blotato, CompanyCam and Claude logins, Hank's phone with both brands' profiles open, and two GitHub logins (Hank's own, and a separate one for the Mini).

### 1. Connect the accounts in Blotato

Under **Accounts → Connect account**, connect both Instagram accounts, both Facebook Pages (with a login that administers them) and Acacia's Google Business location. Turn on comments, DMs and analytics. Check that Stay Eden's Instagram profile link goes to its stay collection. [Instagram](https://help.blotato.com/settings/social-accounts/instagram.md) · [Facebook](https://help.blotato.com/settings/social-accounts/facebook.md) · [Accounts](https://help.blotato.com/rest-api-reference/accounts.md)

### 2. Set up GitHub

1. Create a **private** repository with Issues turned on, for the approvals. The Mini refuses a public one.
2. Give the Mini's GitHub login **Issues** and **Contents** read and write there. Previews are issues, and their photos are files under `photos/`.
3. Give the same login read access to the Acacia repository and the stays repository.
4. On the Mini, sign in with the Mini's login: `gh auth login`, then `gh auth setup-git`. `gh api user --jq .login` must print the Mini's login, not Hank's.

### 3. Install

Needs Python 3.11 or newer (3.13 below), Node 22 or newer, Git and the GitHub CLI.

```sh
mkdir -p ~/social && cd ~/social
git clone https://github.com/Halford-cia/social-autopilot.git
cd social-autopilot
git switch build/v2-simple      # only until pull request 2 is merged
python3.13 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

The tool also reads two checkouts and one file on the Mini. The defaults are in `config.example.json`:

| Setting | What it is |
| --- | --- |
| `acaciaRepo` | A checkout of the Acacia repository, for its marketing facts |
| `edenRepo` | A checkout of the stays repository, for its photos |
| `brief` | The reviewed Stay Eden brief |

Bring the Acacia checkout up to date, then run the tests. They are offline and touch no account:

```sh
git -C ~/acacia-roofing-systems fetch origin main
.venv/bin/python tools/test.py
```

Every class must say `ok`. The facts test is skipped if the Acacia checkout is not at the default path. If it fails, see [When the Acacia facts change](#when-the-acacia-facts-change).

### 4. Save the three keys

Run each line and paste the key when asked (it is not shown). Keys are read from Keychain only, never from the shell.

```sh
security add-generic-password -U -a "$USER" -s social-autopilot/BLOTATO_API_KEY -w
security add-generic-password -U -a "$USER" -s social-autopilot/COMPANYCAM_API_KEY -w
security add-generic-password -U -a "$USER" -s social-autopilot/ANTHROPIC_API_KEY -w
```

| Key | Where to get it |
| --- | --- |
| Blotato | **Settings → API** |
| CompanyCam | A read-only key for photos, tags and project labels |
| Anthropic | A workspace key from the Claude Console |

### 5. Fill in the settings

```sh
data_dir="$HOME/Library/Application Support/social-autopilot"
mkdir -p -m 700 "$data_dir"
cp -n config.example.json "$data_dir/config.json"
chmod 600 "$data_dir/config.json"
.venv/bin/python -m social.cli accounts         # the IDs for the config
open -e "$data_dir/config.json"
```

| Setting | Value |
| --- | --- |
| `notificationEmail` | Hank's mailbox |
| `approverId` | Hank's numeric GitHub ID: `gh api users/<Hank's login> --jq .id` |
| `operationsRepo` | The private approvals repository, `owner/name` |
| `brief`, `acaciaRepo`, `edenRepo` | The paths from step 3 |
| `brands.*.targets` | The IDs printed by `accounts` |
| `claude` | Spending limits, see [How it behaves](#how-it-behaves) |

### 6. Confirm the accounts

```sh
.venv/bin/python -m social.cli confirm-accounts
```

It asks for five names, one at a time. Read each one from the brand's own profile **on the phone**, not from the list in step 5, and type it. The name must match the account behind the ID in `config.json`. A mismatch means the ID is wrong: correct it and run the command again.

It ends with **Every account is confirmed.** From then on the Mini posts only where both the ID and the name equal what Hank confirmed. If an account is renamed or replaced, posting there stops with an email until this command is run again.

### 7. Test the email

Sign into an outgoing account in Apple Mail as the Mini user. Run this once, allow control of Mail when macOS asks, and check that the message arrives:

```sh
.venv/bin/python -c 'import json; from social.cli import CONFIG; from social.mail import send_email; send_email(json.loads(CONFIG.read_text())["notificationEmail"], "Social setup", "The Mini can email you.")'
```

### 8. Install and test the photo inspector

Photos are screened on the Mini before anyone sees them. Install llama.cpp and the two Gemma 3 vision files (about 3.34 GB). [llama.cpp](https://github.com/ggml-org/llama.cpp/tree/master/tools/mtmd) · [weights](https://huggingface.co/ggml-org/gemma-3-4b-it-GGUF/tree/d0976223747697cb51e056d85c532013931fe52e)

```sh
brew install llama.cpp
vision_dir="$HOME/Library/Application Support/social-autopilot/vision"
mkdir -p -m 700 "$vision_dir"
cd "$vision_dir"
model_source=https://huggingface.co/ggml-org/gemma-3-4b-it-GGUF/resolve/d0976223747697cb51e056d85c532013931fe52e
curl -fL --retry 2 -O "$model_source/gemma-3-4b-it-Q4_K_M.gguf"
curl -fL --retry 2 -O "$model_source/mmproj-model-f16.gguf"
printf '%s\n' \
  '882e8d2db44dc554fb0ea5077cb7e4bc49e7342a1f0da57901c0802ea21a0863  gemma-3-4b-it-Q4_K_M.gguf' \
  '8c0fb064b019a6972856aaae2c7e4792858af3ca4561be2dbf649123ba6c40cb  mmproj-model-f16.gguf' | shasum -a 256 -c -
cd ~/social/social-autopilot
```

Both files must say `OK`. Then try two made-up rooms, an empty one and one with a portrait on the wall:

```sh
.venv/bin/python -c 'from pathlib import Path; from social.media import sanitize; print([sanitize(Path("test/fixtures", f).read_bytes(), "eden") is not None for f in ("empty-room.webp", "framed-portrait-room.webp")])'
```

It should print `[True, False]`. If the first is `False`, the inspector is probably not working: every photo would be held, and the week would come out with text only and no Instagram. Fix that before step 9.

### 9. Start it

Loading the job starts the first cycle at once. On Sunday it prepares the coming week, and on Monday the current one. On any other day it prepares the next full week.

```sh
cd ~/social/social-autopilot
mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs/mini"
agent_plist="$HOME/Library/LaunchAgents/com.acacia.social-autopilot.plist"
sed -e "s|__REPO__|$PWD|g" -e "s|__LOG__|$HOME/Library/Logs/mini|g" \
  tools/com.acacia.social-autopilot.plist.example > "$agent_plist"
plutil -lint "$agent_plist"
launchctl bootstrap "gui/$(id -u)" "$agent_plist"
launchctl print "gui/$(id -u)/com.acacia.social-autopilot"
```

Setup is done when the preview email arrives and its photos open on Hank's phone. The first draft can take a while, because every photo is screened. If macOS asks for Keychain or Mail access, allow it. The Mini user must stay signed in.

## Pause and resume

To pause the Mini, run both commands below. `disable` keeps it paused after a restart.

⚠️ Pausing does not stop posts already in Blotato, and **the permission sweep stops too**. While the Mini is paused or off, delete a withdrawn photo's posts with `remove` or in Blotato's calendar. New approvals and inbox emails wait as well.

```sh
launchctl disable "gui/$(id -u)/com.acacia.social-autopilot"
launchctl bootout "gui/$(id -u)/com.acacia.social-autopilot"
```

To resume, enable first, then load. Loading starts a cycle at once. An open preview can still be approved then, for posts at least 5 minutes away.

```sh
launchctl enable "gui/$(id -u)/com.acacia.social-autopilot"
launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/com.acacia.social-autopilot.plist"
```

### Restore the ledger from a backup

An older ledger does not know the posts made after the backup. It could schedule them twice, and it could not withdraw them. So clear them first:

1. Pause with `launchctl disable` and `launchctl bootout`, as above.
2. In Blotato's calendar, delete every waiting post of each week that was approved after the backup was made.
3. Put the whole `ledger` folder back, photos included.
4. For each of those weeks run `.venv/bin/python -m social.cli new-preview --week [Monday]`. This kills the old approval code.
5. Run `remove` again for any photo removed since the backup. If an account changed since, run `confirm-accounts` again.
6. Resume with `launchctl enable` and `launchctl bootstrap`, as above. Approve the new preview when it arrives.

## How it behaves

**Captions.** Claude Sonnet 5.5 arranges reviewed facts, and each caption must match the reviewed wording exactly. Prices, review counts and testimonials are not used. Acacia captions also pass the banned-claim scanner in the Acacia repository. If an update of this tool changes a caption after the preview was made, the preview is cancelled and Hank gets an email.

**Photos.** Files with location or descriptive metadata are refused. A local vision model screens for faces, house numbers, signs, readable text, plates and identifiable homes, then Apple's face and person detectors check the final JPEG. Any doubt rules the photo out. Screening can miss things, so look at the photos. A day without a cleared photo has no Instagram post, and the other feeds get the text alone.

**Google Business Profile.** One JPEG at most and never video. The Mini adds a post only if the location has fewer than 24 that day in Blotato, which keeps it under 25.

**Problems.** Each problem is emailed once a day while it lasts, and the other steps keep running. If Blotato does not confirm a post, the Mini never sends it again. The weekly email marks it **UNKNOWN**: look in Blotato's calendar before making it by hand. Posts that fail after scheduling are listed at [my.blotato.com](https://my.blotato.com/posts?status=failed).

**Comments and DMs.** Blotato's API reference describes no email or other notification for its inbox, so the Mini sends one email per new comment or DM. It starts with arrivals after the first cycle. Hank sends all replies. Customer text goes only to Mail, never to GitHub, the logs or the ledger. If Blotato turns out to have its own email alerts, this part (`social/inbox.py`) can go.

**Claude spending.** `maxTokensPerRun` (example 16000) limits one cycle, and `monthlySpendLimitCents` (example 1000, which is $10) limits a UTC month. At the limit, drafting stops; approvals and the permission sweep go on. Prices are in `social/claude.py`, last checked November 27, 2026.

**Ledger.** `~/Library/Application Support/social-autopilot/ledger/` records what was scheduled, which photo and job each post carries, the confirmed accounts and the removed photos. The sweep depends on it, so back it up privately and do not delete it.

### When the Acacia facts change

Any change to the Acacia facts file or its claim scanner stops Acacia drafting and scheduling on purpose, with a "needs attention" email. A changed Stay Eden brief does the same for Stay Eden. To start again:

1. Compare the new text with the captions in `social/editorial.py`, and correct any caption it affects.
2. Put the file's new SHA-256 in `PINS` in `social/sources.py`, through a reviewed pull request.
3. On the Mini, run `git pull` here and `git -C ~/acacia-roofing-systems fetch origin main`. Then run `.venv/bin/python tools/test.py Facts`.

## Tests

`.venv/bin/python tools/test.py` runs every test offline, with Blotato, CompanyCam, Claude, GitHub and Mail simulated. Every test has a time limit. To see a sample preview, also offline: `.venv/bin/python -m social.cli demo`.
