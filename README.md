# Social autopilot

Every Sunday the Mini drafts a week of posts for Stay Eden (Instagram, Facebook) and Acacia Roofing (Instagram, Facebook, Google Business Profile). Hank approves the week once. The Mini then puts the posts in Blotato as scheduled posts.

From there **Blotato owns them**: the calendar, posting, edits, analytics and the comment and DM inbox.

The Mini does only what Blotato cannot:

1. Pick and screen photos, and write captions from reviewed facts.
2. Show Hank the whole week in one private preview.
3. After approval, check each Acacia photo's permission again, upload it and schedule the posts.
4. Every 15 minutes, check each scheduled Acacia photo in CompanyCam. If its job lost the **Photo OK** label, or the photo was moved, changed or deleted, delete its posts and email Hank.
5. Email Hank each new Instagram and Facebook comment or DM.

## Commands

Run these on the Mini, in `~/social/social-autopilot`. Each starts with `.venv/bin/python -m social.cli`.

| Command | What it does |
| --- | --- |
| `remove 12345` | Takes out every photo the Mini knows from CompanyCam job 12345, also one that was moved there later: shows the posts, asks once, deletes them from Blotato's calendar, confirms it, and never uses the photos again |
| `remove 1a2b3c4d5e6f A4` | The same for one photo: the one at A4 in the preview with that code |
| `new-preview` | Replaces a week's preview with a new one under a new code |
| `sweep` | Checks every waiting Acacia photo's permission once, now |
| `compare` | Lists the waiting posts the Mini [cannot place](#not-confirmed), and lets you keep your own |
| `check-accounts` | Checks the account IDs and names in `config.json` against Blotato. It changes nothing |
| `accounts` | Lists the account IDs in Blotato |

If a command says **NOT DONE**, **NOT CONFIRMED** or **NOT FINISHED**, it did not work completely. The same message says what to do.

### NOT CONFIRMED

The Mini says that something is confirmed, or that nothing was waiting, only right after it read Blotato's whole calendar and knew every post there. It knows the posts it made, by Blotato's own ID, and the posts you told it to keep.

Any other waiting post puts it in doubt: one you made or copied in Blotato, one whose ID changed, or one made after the backup that the ledger came from. Then:

- every command and every email about the posts says **NOT CONFIRMED** and lists those posts with time, account and first words;
- nothing new is scheduled, and `new-preview` is refused;
- an email repeats the list once a day, and at once when another such post appears.

**Delete the listed posts in Blotato's calendar.** If the Mini made one for an approved week, it makes it again. To keep posts you made, copied or moved yourself, run `compare` and answer `yes`. That answer covers all posts on the list, so delete the others first. The Mini does not delete a post you kept when you close a week; the email lists it.

- One marked **fills the approved slot** takes the place of that post, also at another time. If you reworded a post, the Mini may not recognize it and would post its slot again: delete it before you answer, and reword the one the Mini makes.
- Posts marked **PHOTO UNKNOWN** cannot be kept, because the Mini could not withdraw them.
- If you kept a post with a photo the Mini does not know, `remove` stays **NOT CONFIRMED** while that post waits, and lists it for you to look at.

## Approve a week

An email with a link arrives when the preview is ready. It is a GitHub issue in the private approvals repository, titled **Social · week of [Monday] · Stay Eden + Acacia Roofing · [code]**.

1. Check the account names under each brand.
2. Look through the posts. Each has a number: `E1` to `E7` for Stay Eden, `A1` to `A7` for Acacia.
3. Comment the `/approve …` line from the preview, once. To leave posts out, add them to the end of the line first:

| Comment | Result |
| --- | --- |
| `/approve 1a2b3c4d5e6f` | The whole week is scheduled |
| `/approve 1a2b3c4d5e6f drop A2 A5` | A2 and A5 are left out on every feed, and the rest is scheduled |

These are the only two forms. The Mini reads the issue every 15 minutes. It then emails, for each brand, what was scheduled, and what was not and why. Every email starts with the brand's name; one about something both brands share, such as the approval, starts with both.

- Before the approval the Mini only reads from Blotato (accounts, calendar, inbox). No caption, photo or post goes there. The screened preview photos are stored in the private approvals repository.
- **The line is read strictly.** With any other character, spelling, dash or feed name nothing is scheduled, and an email shows the exact line to paste. Until one is used, only Hank's latest comment counts, whatever it says, and it must not be edited.
- **An approval is final.** Later comments change nothing, and an email says so. **Deleting or editing a comment never stops a week.**
- To leave out one feed only, approve the week, then delete that one post in Blotato's calendar. Change the words or time of a post there too.
- A late approval schedules only the posts still at least 5 minutes away.
- If one brand cannot be drafted, the other brand's preview opens alone at 6 PM on Sunday. If the late brand is ready by Monday, a new issue replaces that one. It has the late brand, and the first brand too if that was not approved yet. Approve it with its own line.

### Stop or change an approved week

**Close the week's issue.** At its next check the Mini:

1. schedules nothing more of that week, for good, also if the issue is reopened;
2. deletes every post of that week that still waits in Blotato's calendar: both brands, whatever preview it came from, also those you moved or reworded;
3. sends one email for each brand that says what became of its posts, or **Nothing was waiting**.

**If the two emails do not come within 30 minutes, delete the posts in Blotato's calendar yourself.** If they say [**NOT CONFIRMED**](#not-confirmed), the posts they list still go out: delete those too. Once that is settled, each brand gets a last email that confirms it.

- **Only closing does this.** Editing the issue or a comment stops nothing. An edited preview cannot be approved any more, and an email says so if you try. An approval it already has stays valid.
- **Each week has one open issue** as long as any of its posts waits. When a new preview replaces it, the Mini opens the new issue first and then closes the old one. If you open the old one again, the Mini closes it again, and if you close it yourself, that stops the week too. If there is nothing new to approve, the old issue stays open. When the week is over and nothing waits any more, the Mini closes the issue itself. On Sundays the next week's issue is open as well: check the date in the title.
- So leave the issue open as long as the posts should go out.
- No setting in `config.json` can prevent this. It needs only the Mini's GitHub login and Blotato. If one of them fails, or you deleted the issue, an email says **closing the issue will not work now, delete the posts in Blotato**.

Then [ask for a new preview](#get-a-new-preview) if you want another version of the week. Until you do, that week gets no other preview.

- If a post goes out in less than 15 minutes, or the Mini is paused or off, delete it in Blotato's calendar yourself.
- The Mini knows each of its posts by Blotato's own ID, and deletes by that ID only. If the ID is missing or no longer in the calendar, the email says **NOT SURE**: nothing was deleted, and the slot stays taken. Look for the post in Blotato's calendar and on the platform, and delete it there yourself.
- **NOT DELETED** means that Blotato refused. The Mini tries again every 15 minutes, and a new preview waits until those posts are gone.
- A copy you made of a post is not deleted. Both emails list it, on any feed and also without a photo.
- Posts that are already public stay. Take them down on the platform.

### Get a new preview

```sh
.venv/bin/python -m social.cli new-preview
```

Use it after you closed a preview, or after correcting an account. The old preview's code can no longer approve anything, but its issue still stops the week until the new one is there. The new one arrives by email after the next cycle, and it needs its own approval.

If you closed the old issue first, the whole rest of the week is offered again. If you did not, posts already in Blotato stay there and are not offered again. The same goes for posts marked **UNKNOWN** or **NOT SURE**, or taken out for permission. The new preview lists all of these at the top, and so does the email after its approval. Posts that were left out, held or refused are offered again while their time is still ahead. The command takes the latest week; for another one add its Monday, such as `--week 2026-11-30`. While a waiting post is [in doubt](#not-confirmed), it changes nothing.

## Acacia photo permission

When a customer agrees, the office adds **Photo OK** to the job in CompanyCam as a **project label**. The PM's `after` and `drone` tags stay on the photo itself, and any third photo tag rules the photo out. The label's name is the setting `brands.acacia.photoPermissionTag`. If the office uses another one, change it there. ⚠️ Every waiting Acacia photo post whose job does not carry the new label is then deleted, so label the jobs first.

**If a customer changes their mind:**

1. Remove the **Photo OK** label from the job in CompanyCam. The Mini deletes the job's waiting posts at its next cycle.
2. If it cannot wait, run `.venv/bin/python -m social.cli remove 12345` with the job number. That number is at the end of the job's address in CompanyCam's web app. The command shows the photos and posts and asks once. It is finished only when it prints **CONFIRMED**. If it says **NOT CONFIRMED**, look at the posts it lists: one of them may carry the photo.
3. Take down posts that are already published yourself, on the platform. The Mini cannot. Look for every post the command or the email marks **ALREADY PUBLISHED** or **MAY BE PUBLISHED**.

To take out one photo, use the code of the preview it was in, and its number there: `remove 1a2b3c4d5e6f A4`. The code is at the end of the preview's title and in the email that says the week is in Blotato. It keeps its meaning after a new preview, although it can no longer approve anything. The same number can be another photo in another preview, so `remove A4` alone is refused as soon as it could mean two photos, and the choices are listed. Stay Eden photos work the same way (`remove 1a2b3c4d5e6f E2`).

By job number, `remove` finds the photos that were approved under that job and those filed there now. If CompanyCam does not answer, it takes out the ones it knows and says **NOT CONFIRMED**.

`remove` blocks the photos the Mini has already used or drafted, not the whole job. Only removing the label keeps the job's other photos out.

Taking posts down needs only the ledger and the Blotato and CompanyCam keys. No setting has a hidden default. If one is missing, blank, misspelled or wrong, drafting and scheduling stop and an email names it. Until it is corrected, the permission check goes on with the last good label, whatever `config.json` says, and closing a week's issue still stops the week.

Permission belongs to the photo, wherever it is filed now. A photo that was moved to another job, changed, retagged, deleted or not found since the approval counts as withdrawn, even if its new job has the label. It needs a new preview.

This is checked three times:

| When | If the label is missing, or the photo changed |
| --- | --- |
| Before a photo is downloaded for the preview | The photo is skipped |
| After approval, right before the upload | The photo is not uploaded and its posts are not scheduled |
| At the start of every cycle, for every Acacia photo post still in Blotato's calendar | The posts are deleted and Hank gets an email |

- Cycles start every 15 minutes. One that is drafting photos can take much longer, and the next check waits for it. Commands answer **NOT DONE** meanwhile: if a post cannot wait, delete it in Blotato's calendar.
- Posts are found by their photo, so posts Hank moved, reworded or copied are found too, on any feed. This also holds after a new preview replaced the post. If Hank swaps the photo in Blotato, the Mini can no longer tie that post to the job.
- If a label goes after a post went out, the email says **ALREADY PUBLISHED**, or **MAY BE PUBLISHED** if Blotato gives no clear answer. This works for a day after the post's time. `remove` names them at any later time. A post and each of its copies are listed separately, with the approved day and the date and time Blotato last showed.
- The calendar is read every 15 minutes. A copy that is made and published between two checks, or moved forward and published between them, is not noticed.
- If CompanyCam does not answer, nothing is deleted on a guess. The next cycle asks again, and an email names each photo to check.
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
git switch build/v2-simple
python3.13 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Leave out the `git switch` line once pull request 2 is merged.

The tool also reads two checkouts and one file. They must already be on the Mini. Link each one at the path the settings expect:

| Setting | Path | What it is |
| --- | --- | --- |
| `acaciaRepo` | `~/social/acacia` | A checkout of the Acacia repository, for its marketing facts |
| `edenRepo` | `~/social/stays` | A checkout of the stays repository, for its photos |
| `brief` | `~/social/stay-brief.md` | The reviewed Stay Eden brief |

For each, type `ln -s `, drag the folder or file from Finder into Terminal, then type the path from the table. For example: `ln -s /Users/me/some-checkout ~/social/acacia`.

Bring the Acacia checkout up to date, then run the tests. They are offline and touch no account:

```sh
git -C ~/social/acacia fetch origin main
.venv/bin/python tools/test.py
```

Every line must say `ok`, and the last one `0 NOT RUN`. **SKIP** means that something is missing and that part was not checked. For the facts test it is the Acacia checkout: link it at `~/social/acacia` and run the tests again. If the facts test fails, see [When the Acacia facts change](#when-the-acacia-facts-change).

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
.venv/bin/python -m social.cli accounts
open -e "$data_dir/config.json"
```

`accounts` lists the IDs. The last line opens the settings. Every one must be filled in:

| Setting | Value |
| --- | --- |
| `notificationEmail` | Hank's mailbox |
| `approverId` | Hank's numeric GitHub ID: `gh api users/<Hank's login> --jq .id` |
| `operationsRepo` | The private approvals repository, `owner/name` |
| `brief`, `acaciaRepo`, `edenRepo` | The paths from step 3 |
| `brands.*.targets`, the IDs | The IDs printed by `accounts` |
| `brands.*.targets`, each `name` | The name or handle, read from the brand's own profile **on the phone**, not from the list `accounts` prints |
| `brands.acacia.photoPermissionTag` | The office's CompanyCam label, normally `Photo OK` |
| `claude` | Spending limits, see [How it behaves](#how-it-behaves) |

### 6. Check the accounts

```sh
.venv/bin/python -m social.cli check-accounts
```

It must end with **Every account is right.** A line with **NOT OK** says what is wrong. If the name is what the phone shows, the ID is wrong: correct it. Do not copy the name from Blotato, because then a wrong ID looks right. Capitals, extra spaces and a leading `@` make no difference.

The Mini makes the same check before it drafts or posts. If an account is renamed or replaced, posting there stops with an email until `config.json` is corrected. If two Pages or locations under one login have the same name, nothing is posted to either: rename one of them.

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

If posts made by hand already wait in Blotato, every email says [**NOT CONFIRMED**](#not-confirmed) and lists them, and nothing is posted until you run `compare` and answer `yes`, or until none of them waits any more. You can approve the week meanwhile. To take that back, close the issue.

Setup is done when the preview email arrives and its photos open on Hank's phone. The first draft can take a while, because every photo is screened. If macOS asks for Keychain or Mail access, allow it. The Mini waits a minute for that at most, and tries again at the next cycle. The Mini user must stay signed in.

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

An older ledger does not know the posts made after the backup. The Mini notices that the ledger is not the one it saved last, and **confirms and posts nothing until it knows every waiting post**. A new or lost ledger is treated the same way.

1. Pause with `launchctl disable` and `launchctl bootout`, as above.
2. Put the whole `ledger` folder back, photos included.
3. Run `.venv/bin/python -m social.cli compare`. It lists each waiting post that the ledger does not know, with its feed and time. When none is left it also reads what was published since, so that nothing goes out a second time.
4. In Blotato's calendar, delete the posts on that list that the Mini made. Run `compare` again. If only posts are left that you made, copied or moved there yourself, answer `yes` to [keep them](#not-confirmed). It is finished when it says **COMPARED**.
5. Run `remove` again for any photo removed since the backup. If you ran `new-preview` since, run it again for that week, and close any other open issue of that week once the new one arrives: the Mini does not know it. If the backup is older than your approval, the Mini reads your latest comment on the preview again, so check that it is the approval you want.
6. Resume with `launchctl enable` and `launchctl bootstrap`, as above. If the week was approved, the Mini schedules the deleted posts again by itself, under the same approval.

If you resume without step 3, the Mini compares by itself. It goes on if every waiting post is known, and otherwise emails the list and waits.

Until a listed post is deleted, the Mini cannot withdraw it if its job loses the label, and `remove` and `sweep` say **NOT CONFIRMED**. The Mini gives no warning about posts that were made after the backup and are already published. If such a photo is withdrawn, look for it on the platforms.

## How it behaves

**Captions.** Claude Sonnet 5.5 arranges reviewed facts, and each caption must match the reviewed wording exactly. Prices, review counts and testimonials are not used. Acacia captions also pass the banned-claim scanner in the Acacia repository. If an update of this tool changes a caption after the preview was made, the preview can no longer be approved and Hank gets an email. Posts already in Blotato stay, and closing the issue still stops them.

**Photos.** Files with location or descriptive metadata are refused. A local vision model screens for faces, house numbers, signs, readable text, plates and identifiable homes, then Apple's face and person detectors check the final JPEG. Any doubt rules the photo out. Screening can miss things, so look at the photos. A day without a cleared photo has no Instagram post, and the other feeds get the text alone.

**Google Business Profile.** One JPEG at most and never video. The Mini adds a post only if the location has fewer than 24 that day in Blotato, which keeps it under 25.

**Problems.** Each problem is emailed once a day while it lasts, and the other steps keep running. If Blotato does not confirm a post, the Mini never sends it again. The weekly email marks it **UNKNOWN**: look in Blotato's calendar before making it by hand. Posts that fail after scheduling are listed at [my.blotato.com](https://my.blotato.com/posts?status=failed).

**Comments and DMs.** Blotato's API reference describes no email or other notification for its inbox, so the Mini sends one email per new comment or DM. It starts with arrivals after the first cycle. Hank sends all replies. Customer text goes only to Mail, never to GitHub, the logs or the ledger. If Blotato turns out to have its own email alerts, this part (`social/inbox.py`) can go.

**Claude spending.** `maxTokensPerRun` (example 16000) limits one cycle, and `monthlySpendLimitCents` (example 1000, which is $10) limits a UTC month. At the limit, drafting stops; approvals and the permission sweep go on. Prices are in `social/claude.py`, last checked November 27, 2026.

**Ledger.** `~/Library/Application Support/social-autopilot/ledger/` records what was scheduled, each post's ID in Blotato's calendar, which photo and job it carries, where it was last seen, the posts you kept, and the removed photos. The sweep depends on it, so back it up privately and do not delete it.

### When the Acacia facts change

Any change to the Acacia facts file or its claim scanner stops Acacia drafting and scheduling on purpose, with a "needs attention" email. A changed Stay Eden brief does the same for Stay Eden. To start again:

1. Compare the new text with the captions in `social/editorial.py`, and correct any caption it affects.
2. Put the file's new SHA-256 in `PINS` in `social/sources.py`, through a reviewed pull request.
3. On the Mini, run `git pull` here and `git -C ~/social/acacia fetch origin main`. Then run `.venv/bin/python tools/test.py Facts`.

## Tests

`.venv/bin/python tools/test.py` runs every test offline, with Blotato, CompanyCam, Claude, GitHub and Mail simulated. Every test has a time limit. To see a sample preview, also offline: `.venv/bin/python -m social.cli demo`.
