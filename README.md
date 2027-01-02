# Social autopilot

Every Sunday the Mini drafts a week of posts for Stay Eden (Instagram, Facebook) and Acacia Roofing (Instagram, Facebook, Google Business Profile). Hank approves the week once. The Mini then puts the posts in Blotato as scheduled posts.

From there **Blotato owns them**: the calendar, posting, edits, analytics and the comment and DM inbox.

⚠️ **The Mini cannot take down a post you made by hand.** It deletes only what it made itself. If you fill one of its slots yourself and the customer then withdraws, or you close the week, it emails you at once, and only you can delete that post. **The easiest is to leave the Mini's slots alone.**

⚠️ **The same holds for every post without a photo, also the Mini's own.** Blotato does not say which post in its calendar came from the Mini. An uploaded photo has an address that proves it, and a post without a photo has nothing. So the Mini never deletes one, also not when you close the week. It names each one as **UNKNOWN**, and only you can delete it. The preview says so at each of these posts.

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
| `remove 12345` | Asks CompanyCam for every photo in job 12345 and takes them all out, used or not: names the photos (at most 20), asks once, deletes the posts it knows from Blotato's calendar, lists every photo post that is left, and never uses the photos again |
| `remove 1a2b3c4d5e6f A4` | The same for one photo: the one at A4 in the preview with that code |
| `remove photo 12345` | The same for one photo by its own number in CompanyCam, also when the Mini has no record of it |
| `new-preview` | Asks for a new preview of a week, under a new code |
| `sweep` | Checks the permission of the Mini's waiting Acacia photos once, now, and lists every photo post that is left |
| `start-clean` | Only after [a restored backup](#restore-the-ledger-from-a-backup): starts again with a clean week |
| `check-accounts` | Checks the account IDs and names in `config.json` against Blotato. It changes nothing |
| `accounts` | Lists the account IDs in Blotato |

If a command says **NOT DONE** or **NOT CHECKED**, it did not work completely. The same message says what to do.

### Always look in Blotato

**The Mini never tells you that a calendar is clear or that a photo is gone.** It cannot know: you can make, copy and move posts in Blotato, and a copy can carry the same photo under another address.

After you close a week, or when a photo is withdrawn, it deletes the posts with a photo it made and sends one message for both brands: **Deleted N posts. Now open Blotato's calendar and check both brands.** If a delete failed or a post of yours is in the way, the subject begins with how many posts still wait. The message is made from a fresh look at the moment it is sent. It lists every post Blotato still shows, whoever made it: time, account, feed, photo or no photo, and the first words. The account comes from Blotato's own entry, never from `config.json`: it is a brand's name only if Blotato itself reported that account under that name, and otherwise the account's ID. Delete there what must not go out.

- After a closing it lists all posts, also those of other weeks. For a withdrawn photo it lists every post with a photo, because any of them may carry it.
- **One answer of the calendar can be old.** So a post that was just seen without the Mini's photo and now shows it is deleted only if the next check shows it too. Until then the email says that the Mini is checking again: act yourself if it must not run. And a post you made yourself in the place of one of the Mini's counts only after it was there for an hour (or when its time comes), and the email that the week was handed over waits for that. If it disappears and shows again, the hour starts again. If you delete it before that email, the Mini makes its own as soon as two checks in a row, at least 10 minutes apart, do not find yours. A post you delete after that email stays deleted.
- **A post that once waited at a time that has passed may be public**, whatever the calendar shows later. Its words and photo are not sent to that account again in that week.
- If two posts wait on one of your accounts at the same time, whatever they say, one email names both, if both still wait after that check's deletions. Another pair, or the same one at another time, gets its own email. The Mini deletes neither: delete the one you do not want.
- If Blotato shows posts again whose delete it had confirmed, the Mini deletes them again and schedules nothing meanwhile. After an hour an email says **Blotato shows deleted posts again**.
- A list that ends early, a page that fails, or an entry without its details is not a whole answer. What was read still counts: the Mini takes down what it recognizes there, names your posts that it can read and says that more may wait. It checks the permission of every job all the same. It schedules nothing on such an answer, takes no post for gone, and tries again.
- A post that is only known from an earlier look is named with the time it was **last seen**. The first email after a withdrawal is always made that way, so you may have deleted that post already.
- If Blotato cannot be read, the message says only **The Mini could not finish. Open Blotato's calendar and check both brands.** The list follows when it can be read again. Meanwhile you get another email only for something new: a withdrawal, a post whose time has passed, or a post that is deleted now after an email said that it still waited.
- If Blotato does not delete a post, the message comes at once and marks it **COULD NOT DELETE**. The answer "not found" counts as such a failure too: a post is gone only when its delete was confirmed, or when two checks in a row, at least 10 minutes apart, do not find it in the calendar. The Mini tries again every 15 minutes, goes on asking about its photo, and sends another message when it worked. If the post's time passes first, one message names it with brand, feed and time as one that may be public. Until then every message counts and marks it. By itself it starts one message a day. Do not wait for that if the post must not go out.
- After a withdrawal, every check looks again for posts that carry the address of the withdrawn photo, and deletes them. That goes on until no such post may wait any more, also after the post's own time has passed. So it does for a closed week.
- For a withdrawn photo the message comes again once a day, until every photo post that waited at the time of the withdrawal is gone, or the job has its label back and the photo is unchanged. A photo you took out with `remove` is never used again.
- An email that Mail could not send is checked again before it goes out later. If it is no longer true, it is dropped. After an update of this tool, waiting emails of the older version are dropped and named, and a fresh list comes instead.

### Posts you make by hand

They do not pause the Mini, and it never changes or deletes them. It knows its own posts by the ID in Blotato's calendar. It learns that ID once: when Blotato confirmed the post, and a complete calendar shows exactly one entry with the same account, time, words and photo address. Any other post counts as the Mini's only while it shows a photo the Mini uploaded, and the Mini must see that photo twice in the same check, the second time right before deleting it. If it cannot look, it holds off, marks the post **UNCERTAIN** and tries again at the next check. If the two looks do not agree, it leaves the post and tells you. Matching words prove nothing. ⚠️ A copy you make in Blotato of one of its photo posts carries that address, so it counts as the Mini's. ⚠️ A post of the Mini stays the Mini's if you change its words or put another photo in: closing the week, or a withdrawal of the first photo, deletes it. For your own photo make a new post.

- **Your post fills a slot** if it waits on that account at that time, whatever it says, or has the slot's words on that account in the same week. The Mini then makes none there. The email that the week was handed over says **Filled by you** or **Not scheduled**, and a preview drafted later says **Not offered**. The rest of the week goes on as usual. That email is made from the newest look at the calendar, also when Mail sends it late. If the post in the slot is one of the Mini's own that you moved there, it says **Already filled** and names the week it came from: closing that week deletes it.
- **If you close the week, or the slot's photo is withdrawn, only you can delete your post.** That holds for every post in one of that week's times on one of your accounts, also if it was there before the preview was made, and also without a photo. The Mini cannot compare pictures, so look at it. An email comes at once, before the Mini does anything slow. Its subject says how many posts still wait, and its first lines name each of yours with brand, account and time. It comes again once a day, and at every full check in the last three hours before the post's time, until the post is gone or out.
- Once it is out, one more email names it with the public feed to look at.
- It is no longer named when a newer preview offers that week again.

## Approve a week

An email with a link arrives when the preview is ready. It is a GitHub issue in the private approvals repository, titled **Social · week of [Monday] · Stay Eden + Acacia Roofing · [code]**.

1. Check the account names under each brand.
2. Look through the posts. Each has a number: `E1` to `E7` for Stay Eden, `A1` to `A7` for Acacia.
3. Comment the `/approve …` line from the preview, once. To leave posts out, add them to the end of the line first:

| Comment | Result |
| --- | --- |
| `/approve 1a2b3c4d5e6f` | The whole week is scheduled |
| `/approve 1a2b3c4d5e6f drop A2 A5` | A2 and A5 are left out on every feed, and the rest is scheduled |

These are the only two forms. The Mini reads the issue every 15 minutes. It then emails, for each brand, what was scheduled, and what was not and why. Every email starts with the brand's name; one about something both brands share, such as the approval, starts with both. Only how many posts still wait comes before that.

- Before the approval the Mini only reads from Blotato (accounts, calendar, inbox). No caption, photo or post goes there. The screened preview photos are stored in the private approvals repository.
- **The line is read strictly.** With any other character, spelling, dash or feed name nothing is scheduled, and an email shows the exact line to paste. Until one is used, only Hank's latest comment counts, whatever it says, and it must not be edited.
- **An approval is final.** Later comments change nothing, and an email says so. **Deleting or editing a comment never stops a week.**
- To leave out one feed only, approve the week, then delete that one post in Blotato's calendar. Change the words or time of a post there too.
- A late approval schedules only the posts still at least 5 minutes away.
- If one brand cannot be drafted, the other brand's preview opens alone at 6 PM on Sunday. If the late brand is ready by Monday, a new issue replaces that one. It has the late brand, and the first brand too if that was not approved yet. Approve it with its own line.

### Stop or change an approved week

**Close the week's issue.** At its next check the Mini:

1. schedules nothing more of that week, for good, also if the issue is reopened;
2. deletes the posts it sent with a photo for that week: both brands, whatever preview they came from, also those you moved, copied or reworded, but never one without a photo or [one you made by hand](#posts-you-make-by-hand). The email names those;
3. sends one email with [every post that Blotato still shows](#always-look-in-blotato).

**Then open Blotato's calendar and check both brands.** Do that too if no email comes within 30 minutes.

- **Only closing does this.** Editing the issue or a comment stops nothing. An edited preview cannot be approved any more, and an email says so if you try. An approval it already has stays valid.
- **Each week has one open issue** as long as any of its posts waits. When a new preview replaces it, the Mini opens the new issue first and then closes the old one. If you open the old one again, the Mini closes it again, and if you close it yourself, that stops the week too. If there is nothing new to approve, the old issue stays open. When the week is over and the Mini finds none of its own posts there, it closes the issue itself. On Sundays the next week's issue is open as well: check the date in the title.
- So leave the issue open as long as the posts should go out.
- No setting in `config.json` can prevent this. It needs only the Mini's GitHub login and Blotato. If GitHub fails, or you deleted the issue, an email says **closing the issue will not work now, delete the posts in Blotato**. If Blotato fails, you get only the short message above.

Then [ask for a new preview](#get-a-new-preview) if you want another version of the week. Until you do, that week gets no other preview.

- If a post goes out in less than 15 minutes, or the Mini is paused or off, delete it in Blotato's calendar yourself.
- The Mini knows each of its posts with a photo wherever you moved it. A post without a photo stays **UNKNOWN**: its slot counts as filled, also in a later preview, nothing is deleted, and the emails name every post that it can be.
- The email that the week was handed over names, by number and feed, each post that only you can delete and each one the Mini does not recognise in the calendar yet. It can still learn later which entry that is, and then delete it whatever it shows. Below that it lists the entries each can be, with the time and picture they have now. Whether an entry shows a photo does not tell you who made it.
- **A post belongs to the week it was made for**, also if you moved it into another one. Closing that first week deletes it, and its issue stays open as long as one waits.
- A post it does not find keeps its slot. The Mini looks for it again in every cycle until its time has passed, deletes it if it turns up, and sends another message.
- A new preview waits until Blotato has accepted every delete.
- Posts that are already public stay. Take them down on the platform.

### Get a new preview

```sh
.venv/bin/python -m social.cli new-preview
```

Use it after you closed a preview, or after correcting an account. The old preview's code can no longer approve anything, but its issue still stops the week until the new one is there. The new one arrives by email after the next cycle, and it needs its own approval.

If you closed the old issue first, the whole rest of the week is offered again. If you did not, posts already in Blotato stay there and are not offered again. The same goes for posts marked **UNKNOWN**, posts the Mini did not find when you closed the week, and posts taken out for permission. The new preview lists all of these at the top, and so does the email after its approval. Posts that were left out, held or refused are offered again while their time is still ahead. The command takes the latest week; for another one add its Monday, such as `--week 2026-11-30`.

## Acacia photo permission

When a customer agrees, the office adds **Photo OK** to the job in CompanyCam as a **project label**. The PM's `after` and `drone` tags stay on the photo itself, and any third photo tag rules the photo out. The label's name is the setting `brands.acacia.photoPermissionTag`. If the office uses another one, change it there. ⚠️ Every waiting Acacia photo post whose job does not carry the new label is then deleted, so label the jobs first.

**If a customer changes their mind:**

1. Remove the **Photo OK** label from the job in CompanyCam. The Mini deletes the job's waiting posts at its next cycle.
2. If it cannot wait, run `.venv/bin/python -m social.cli remove 12345` with the job number. That number is at the end of the job's address in CompanyCam's web app. The command names the photos and asks once.
3. **Open Blotato's calendar and look at every post with a photo, for both brands.** The message lists them. Delete each one that shows this customer's home, also one you made yourself.
4. Take down posts that are already public yourself, on the platform. The Mini cannot. The message names the posts that may be public, as far as the Mini knows, also copies it saw in the calendar. Look through the profiles too, because it can miss one.

To take out one photo, use the code of the preview it was in, and its number there: `remove 1a2b3c4d5e6f A4`. The code is at the end of the preview's title and in the email that says the week was handed to Blotato. It keeps its meaning after a new preview, although it can no longer approve anything. The same number can be another photo in another preview, so `remove A4` alone is refused as soon as it could mean two photos, and the choices are listed. Stay Eden photos work the same way (`remove 1a2b3c4d5e6f E2`). If CompanyCam has the same picture under a second number, waiting posts with that one are taken out too.

If the Mini says that it knows no photo, for example after a restored backup, use the photo's own number: `remove photo 12345`. It is at the end of the photo's address in CompanyCam, and in every email about the photo. For a Stay Eden photo use the file name from the email, such as `remove photo serenity-2.webp`.

By job number, `remove` always asks CompanyCam and takes out every photo filed there now, whether the Mini knows it or not, and those that were approved under that job. If CompanyCam does not answer, it says **NOT DONE** and changes nothing. If it cannot wait, delete the posts in Blotato's calendar.

A photo that is added to the job later is not blocked. Only removing the label keeps it out.

Taking posts down needs only the ledger and the Blotato and CompanyCam keys. No setting has a hidden default. If one is missing, blank, misspelled or wrong, drafting and scheduling stop and an email names it. Until it is corrected, the permission check goes on with the last good label, whatever `config.json` says, and closing a week's issue still stops the week.

Permission belongs to the photo, wherever it is filed now. A photo that was moved to another job, changed, retagged, deleted or not found since the approval counts as withdrawn, even if its new job has the label. It needs a new preview.

This is checked at these times:

| When | If the label is missing, or the photo changed |
| --- | --- |
| Before a photo is downloaded for the preview | The photo is skipped |
| After approval, right before the upload | The photo is not uploaded and its posts are not scheduled |
| At the start of every cycle, for every Acacia photo post of the Mini still in Blotato's calendar | The posts are deleted and Hank gets an email |
| In every cycle, for every job in a week that is still to come, approved or not, also if none of its posts is the Mini's | Hank gets an email. It names every post in that photo's times |

- Cycles start every 15 minutes, and the next post to go out is checked first. Right before each post is sent, the Mini asks again about its photo and its week's issue. If Blotato or CompanyCam is slow, a cycle can take much longer than 15 minutes, and the next one waits for it. So every 5 minutes, between two requests, the Mini checks the posts of the next hour again, deletes what must not go out and emails you at once. Commands answer **NOT DONE** meanwhile: if a post cannot wait, delete it in Blotato's calendar.
- Posts are found by their photo, so posts Hank moved, reworded or copied are found too, on any feed. This also holds after a new preview replaced the post. If Hank swaps the photo in a copy, the Mini can no longer tie that copy to the job. The post that the Mini made itself stays tied to it.
- If a label goes within a day after a post's time, the message names that post as one that may be public. `remove` names them at any later time.
- The calendar is read every 15 minutes. A copy that is made and published between two checks, or moved forward and published between them, is not noticed.
- If CompanyCam does not answer, the next cycle asks again, and an email names each photo to check. **A post of the Mini that is due within the hour does not wait for that: after two tries without an answer it is deleted**, and the message says so. Make it by hand only when CompanyCam works again and shows the label on the job, and until the time in the message.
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

If this Mini, or another one, has posted before and its ledger is lost, run `.venv/bin/python -m social.cli start-clean` before you load the job. Otherwise a week could be offered again. The first preview is then for a week that begins more than 14 days later.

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

An older ledger does not know the posts made after the backup. The Mini notices that the ledger is not the one it saved last. From then on it **schedules nothing**, and an email says so once a day, until you start a clean week. A ledger that is lost while the Mini stays the same is treated the same way.

1. Pause with `launchctl disable` and `launchctl bootout`, as above.
2. Put the whole `ledger` folder back, photos included.
3. Run `.venv/bin/python -m social.cli start-clean`. It lists every post that waits in Blotato, and does nothing until Blotato can be read. **Delete there what must not go out**, then type `yes`.
4. Run `remove` again for any job or photo you took out since the backup. A job number works as always. An old code may not be known any more: use `remove photo` and the number from the email about it.
5. Resume with `launchctl enable` and `launchctl bootstrap`, as above.

**No week that begins within 14 days of `start-clean` is offered**, because the Mini cannot know what was approved since the backup. One email says so and names the first week that is. Its preview comes in the week before it. Earlier previews can approve nothing any more. If you need posts before that, make them in Blotato.

Posts that already wait in Blotato still go out. The Mini does not know those made after the backup. If their photo is withdrawn or you close their week's issue, delete them in Blotato's calendar yourself. No message may come about them.

If macOS or a cleaning program empties `~/Library/Caches`, the Mini takes the ledger for a restored one. Run `start-clean` then too.

## How it behaves

**Captions.** Claude Sonnet 5.5 arranges reviewed facts, and each caption must match the reviewed wording exactly. Prices, review counts and testimonials are not used. Acacia captions also pass the banned-claim scanner in the Acacia repository. If an update of this tool changes a caption after the preview was made, the preview can no longer be approved and Hank gets an email. Posts already in Blotato stay, and closing the issue still stops them.

**No repeats.** Within one week an account never gets the same photo or the same words twice. A post counts in the week where it is now. If you move one into another week, that week leaves out its words and its photo, on that account only. This also holds if you move it after the preview was made: the email after the hand-over then says **Not scheduled** for that post. If a day's own Stay Eden card would show a property again, the day gets the card of a property that is not in that week. If no card is left, the day stays empty and the preview says **No post**. The same picture under two CompanyCam numbers counts as one, also in a later preview of the week. If Acacia has too few different photos, the later days are text only, without Instagram.

**Photos.** Files with location or descriptive metadata are refused. A local vision model screens for faces, house numbers, signs, readable text, plates and identifiable homes, then Apple's face and person detectors check the final JPEG. Any doubt rules the photo out. Screening can miss things, so look at the photos. A day without a cleared photo has no Instagram post, and the other feeds get the text alone.

**Google Business Profile.** One JPEG at most and never video. The Mini adds a post only if the location has fewer than 24 that day in Blotato, which keeps it under 25.

**Problems.** Each problem is emailed once a day while it lasts, and the other steps keep running. If Blotato does not confirm a post, the Mini never sends it again. The weekly email marks it **UNKNOWN**: look in Blotato's calendar before making it by hand. Posts that fail after scheduling are listed at [my.blotato.com](https://my.blotato.com/posts?status=failed).

**Comments and DMs.** Blotato's API reference describes no email or other notification for its inbox, so the Mini sends one email per new comment or DM. It starts with arrivals after the first cycle. Hank sends all replies. Customer text goes only to Mail, never to GitHub, the logs or the ledger. If Blotato turns out to have its own email alerts, this part (`social/inbox.py`) can go.

**Claude spending.** `maxTokensPerRun` (example 16000) limits one cycle, and `monthlySpendLimitCents` (example 1000, which is $10) limits a UTC month. At the limit, drafting stops; approvals and the permission sweep go on. Prices are in `social/claude.py`, last checked November 27, 2026.

**Ledger.** `~/Library/Application Support/social-autopilot/ledger/` records what was scheduled, each post's ID in Blotato's calendar, which photo and job it carries, and the withdrawn photos. The sweep depends on it, so back it up privately and do not delete it.

### When the Acacia facts change

Any change to the Acacia facts file or its claim scanner stops Acacia drafting and scheduling on purpose, with a "needs attention" email. A changed Stay Eden brief does the same for Stay Eden. To start again:

1. Compare the new text with the captions in `social/editorial.py`, and correct any caption it affects.
2. Put the file's new SHA-256 in `PINS` in `social/sources.py`, through a reviewed pull request.
3. On the Mini, run `git pull` here and `git -C ~/social/acacia fetch origin main`. Then run `.venv/bin/python tools/test.py Facts`.

## Tests

`.venv/bin/python tools/test.py` runs every test offline, with Blotato, CompanyCam, Claude, GitHub and Mail simulated. Every test has a time limit.
