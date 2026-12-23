# Social autopilot

Every Sunday the Mini drafts a week of posts for Stay Eden (Instagram, Facebook) and Acacia Roofing (Instagram, Facebook, Google Business Profile). Hank approves the week once. The Mini then puts the posts in Blotato as scheduled posts.

From there **Blotato owns them**: the calendar, posting, edits, analytics and the comment and DM inbox.

The Mini does only what Blotato cannot:

1. Pick and screen photos, and write captions from reviewed facts.
2. Show Hank the whole week in one private preview.
3. After approval, check each Acacia photo's permission again, upload it and schedule the posts.
4. Every day, delete scheduled Acacia posts whose job lost its **Photo OK** label, and email Hank.
5. Email Hank each new Instagram and Facebook comment or DM.

## Approve a week

An email with a link arrives when the preview is ready. It is a GitHub issue in the private approvals repository, titled **Social · week of [Monday] · Stay Eden + Acacia Roofing**.

1. Check the account names under each brand.
2. Look through the posts. Each has a number: `E1` to `E7` for Stay Eden, `A1` to `A7` for Acacia.
3. Comment the `/approve …` line from the preview. To leave posts out, add them to the end of the line:

| Comment | Result |
| --- | --- |
| `/approve 1a2b3c4d5e6f` | The whole week is scheduled |
| `/approve 1a2b3c4d5e6f drop A3` | A3 is left out on every feed |
| `/approve 1a2b3c4d5e6f drop A3 E5-fb` | A3 is left out, and E5 is left out on Facebook only (`-ig`, `-fb`, `-gbp`) |

The Mini reads the issue every 15 minutes. It then emails what was scheduled, and what was not and why.

- Nothing is sent to Blotato before the approval, photos included.
- An approval is used once. After that, change posts in Blotato's calendar.
- Only a new, unedited comment from Hank's account counts, and the latest `/approve` line decides. If a line cannot be read, nothing is scheduled and an email says why.
- Closing the issue or editing its text cancels the preview.
- A late approval schedules only the posts still at least 5 minutes away.
- If one brand cannot be drafted, the other brand's preview opens alone at 6 PM on Sunday. The late brand gets its own preview if it is ready by Monday.

## Acacia photo permission

When a customer agrees, the office adds **Photo OK** to the job in CompanyCam as a **project label**. The PM's `after` and `drone` tags stay on the photo itself, and any third photo tag rules the photo out. To use another label, set `brands.acacia.photoPermissionTag`.

The label is checked three times:

| When | If the label is missing |
| --- | --- |
| Before a photo is downloaded for the preview | The photo is skipped |
| After approval, right before the upload | The photo is not uploaded and its posts are not scheduled |
| Once a day, for every Acacia photo post still in Blotato's calendar | The posts are deleted and Hank gets an email |

- The daily sweep finds posts by their photo, so posts Hank moved, reworded or copied are found too. If Hank swaps the photo in Blotato, the sweep can no longer tie that post to the job.
- If CompanyCam does not answer, nothing is deleted on a guess. The Mini tries again every 15 minutes and emails Hank.
- If a delete fails, the email says **NOT DELETED**: delete that post in Blotato by hand.
- To run the sweep at once: `.venv/bin/python -m social.cli sweep`
- The sweep does not take down posts that are already published. It also cannot remove the photo file from Blotato's storage (its API documents no way to) or from the private approvals repository.

Stay Eden uses its own photos from the stays repository. They are not customer photos and need no label.

## Setup on the Mini

### 1. Blotato

Under **Accounts → Connect account**, connect both Instagram accounts, both Facebook Pages (with a login that administers them) and Acacia's Google Business location. Turn on comments, DMs and analytics. Check that Stay Eden's Instagram profile link goes to its stay collection. [Instagram](https://help.blotato.com/settings/social-accounts/instagram.md) · [Facebook](https://help.blotato.com/settings/social-accounts/facebook.md) · [Accounts](https://help.blotato.com/rest-api-reference/accounts.md)

### 2. Keys in Keychain

In the Mini user's **Keychain Access**, add three generic passwords to the login keychain, with these exact service names:

| Service name | Key |
| --- | --- |
| `social-autopilot/BLOTATO_API_KEY` | Blotato **Settings → API** |
| `social-autopilot/COMPANYCAM_API_KEY` | A read-only CompanyCam key for photos, tags and project labels |
| `social-autopilot/ANTHROPIC_API_KEY` | A workspace key from the Claude Console |

Let the `security` command read them when macOS asks.

### 3. Approvals repository

Create a **private** GitHub repository with Issues turned on. The Mini refuses a public one.

- The Mini's own GitHub login needs **Issues** and **Contents** read and write there: previews are issues, and their photos are files under `photos/`. It also needs read access to the Acacia facts repository.
- Hank approves from a personal, different GitHub login.

### 4. Install and configure

Needs Python 3.11+, Node 22+, Git and the GitHub CLI.

```sh
cd ~/social/social-autopilot
python3.13 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python tools/test.py                  # offline
.venv/bin/python -m social.cli demo             # a sample preview, offline
data_dir="$HOME/Library/Application Support/social-autopilot"
mkdir -p -m 700 "$data_dir"
cp -n config.example.json "$data_dir/config.json"
chmod 600 "$data_dir/config.json"
.venv/bin/python -m social.cli accounts         # the IDs for the config
```

Fill in `config.json`:

| Setting | Value |
| --- | --- |
| `notificationEmail` | Hank's mailbox |
| `approverId` | Hank's numeric GitHub ID: `gh api users/<login> --jq .id` |
| `operationsRepo` | The private approvals repository, `owner/name` |
| `brief`, `acaciaRepo`, `edenRepo` | Paths to the Stay Eden brief and the two checkouts |
| `brands.*.targets` | The IDs printed by `accounts` |
| `claude` | Spending limits, see below |

### 5. Email

Sign into an outgoing account in Apple Mail as the Mini user. Run this once, allow macOS to control Mail, and check that the message arrives:

```sh
.venv/bin/python -c 'import json; from social.cli import CONFIG; from social.mail import send_email; send_email(json.loads(CONFIG.read_text())["notificationEmail"], "Social setup", "The Mini can email you.")'
```

### 6. Local photo inspector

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
```

### 7. Start it

Loading the job starts the first cycle. On Sunday it prepares the coming week, and on Monday the current one. On any other day it prepares the next full week.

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

## Pause and resume

To pause the Mini, run both commands below. `disable` keeps it paused after a restart.

⚠️ Pausing does not stop posts already in Blotato, and **the daily permission sweep stops too**. While the Mini is paused or off, delete a withdrawn job's posts in Blotato by hand.

```sh
launchctl disable "gui/$(id -u)/com.acacia.social-autopilot"
launchctl bootout "gui/$(id -u)/com.acacia.social-autopilot"
```

To resume, enable first, then load. Loading starts a cycle at once.

```sh
launchctl enable "gui/$(id -u)/com.acacia.social-autopilot"
launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/com.acacia.social-autopilot.plist"
```

## How it behaves

**Captions.** Claude Sonnet 5.5 arranges reviewed facts, and each caption must match the reviewed wording exactly. Prices, review counts and testimonials are not used. Acacia captions also pass the banned-claim scanner in the Acacia repository. If the facts file or the Stay Eden brief changes, drafting and scheduling stop until `social/editorial.py` and the pins in `social/sources.py` are reviewed.

**Photos.** Files with location or descriptive metadata are refused. A local vision model screens for faces, house numbers, signs, readable text, plates and identifiable homes, then Apple's face and person detectors check the final JPEG. Any doubt rules the photo out. Screening can miss things, so look at the photos. A day without a cleared photo has no Instagram post, and the other feeds get the text alone.

**Google Business Profile.** One JPEG at most and never video. The Mini adds a post only if the location has fewer than 24 that day in Blotato, which keeps it under 25.

**Problems.** Each problem is emailed once a day while it lasts, and the other steps keep running. If Blotato does not confirm a post, the Mini never sends it again. The weekly email marks it **UNKNOWN**: look in Blotato's calendar before making it by hand. Posts that fail after scheduling are listed at [my.blotato.com](https://my.blotato.com/posts?status=failed).

**Comments and DMs.** Blotato's API reference describes no email or other notification for its inbox, so the Mini sends one email per new comment or DM. It starts with arrivals after the first cycle. Hank sends all replies. Customer text goes only to Mail, never to GitHub, the logs or the ledger. If Blotato turns out to have its own email alerts, this part (`social/inbox.py`) can go.

**Claude spending.** `maxTokensPerRun` (example 16000) limits one cycle, and `monthlySpendLimitCents` (example 1000, which is $10) limits a UTC month. At the limit, drafting stops; approvals and the permission sweep go on. Prices are in `social/claude.py`, last checked November 27, 2026.

**Ledger.** `~/Library/Application Support/social-autopilot/ledger/` records what was scheduled and which job each photo came from. The sweep depends on it, so back it up privately and do not delete it.

## Tests

`.venv/bin/python tools/test.py` runs every test offline, with Blotato, CompanyCam, Claude, GitHub and Mail simulated. Every test has a time limit.
