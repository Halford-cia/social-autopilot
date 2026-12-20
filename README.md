# Social autopilot

The Mini prepares a seven-day feed calendar for Stay Eden (Instagram and Facebook) and Acacia Roofing (Instagram, Facebook and Google Business Profile). Each brand has its own approval history and an `autoPublish` switch that ships set to `false`. Incoming Instagram and Facebook comments and DMs go to Hank by email. Hank handles all replies and reviews himself.

## On the phone

Open the private GitHub issue titled **Social · [brand] · approve [Monday]**. Check the **Destinations** list first: it shows the Instagram handle, Facebook Page name and Page ID, and (Acacia) Google Business location name and location ID that Blotato reports for the configured IDs. The ID tells two Pages with the same name apart. If any name belongs to the other brand, do not approve. A destination shown as **not verified, held** gets nothing that week: no row lists it and nothing is ever sent there, even after your approval. Read the seven captions and the channel-specific ending. Tap the photo links. Copy the exact `/approve …` line into a new comment while signed into Hank’s GitHub account. Only a new, never-edited comment by Hank counts: a comment edited by anyone (Hank or a repository moderator) is ignored, so post a fresh one instead of fixing a typo. Approving also confirms those accounts by their IDs as well as their names: a different Page or location with the same name is a change that needs a fresh approval. The Mini checks the issue every 15 minutes.

**Approval is per destination.** Each feed of a week stays approved by the last preview you approved that showed it, until that feed itself changes. If you correct a configured destination ID or Blotato reports a new name for the same ID, the Mini opens **Social · [brand] · approve [Monday] · corrected destinations [code]**. It shows the same captions for just the changed feeds. Check the destinations and use that issue’s own `/approve …` line. Corrected feeds wait for approval even with `autoPublish` on, including a feed changed back to an earlier destination. Every other feed keeps its schedule, whichever preview approved it, and nothing about another feed's change, a Blotato outage or an upgrade takes that approval away. Approving an older preview later covers only the feeds that have not changed since it was made. Approving a correction that repeats a Page you already approved moves that Page to the newer issue without a pause. The corrected Page keeps its inbox and Monday digest count. Posts already sent never repeat.

At every slot the Mini rechecks the issue that approved the feed: it must be open, its text never edited (GitHub reports any edit to an issue’s text, and the Mini never edits one) and your command unedited, and Blotato must report the same name and IDs. Closing that issue, editing its text or editing your command stops the feeds it approved; the Mini does not fall back to an older approval, and reopening or restoring the text does not bring it back. Approve the newest pending preview for those feeds to resume them.

**After an upgrade**, nothing needs approving again. The round-six Mini (commit `c479bc6`) kept only its newest correction and dropped the one you had approved, together with a mistyped Instagram ID that preview showed as held. The current Mini finds that issue by the code in its title and rebuilds the preview from its own records: the approval code you posted is a fingerprint of the whole preview, so it confirms every destination and ID, including a Page the preview showed as held during a Blotato outage (that Page keeps its earlier approval). Only when a mistyped ID appears nowhere else does it use the issue text instead, and then only if the text was never edited and every Page in it is one you approved. Every approval you gave keeps its place in that history: if you closed or edited the newest one before the upgrade, or its preview cannot be established, its feeds wait for a fresh approval and an older approval never comes back for them. The Mini no longer opens “Facebook Page needs reapproval” issues; one approved under commit `cfa3be6` still counts. A draft an older Mini saved but never managed to open as an issue opens in the current wording (Hank receives the emails and handles replies), unless the issue already exists.

A preview saved or shown by an older version of the Mini that listed destination names without the Page or location ID (round two and commit `b98b864`) requires a new preview for every destination. Use the new issue’s approval line. An issue whose text was edited matches neither version and still posts nothing.

Posts stay on the Mini until their slot. In the first 15-minute cycle at or after the slot, the Mini checks again that the week is still approved (or, for an automatic week, that `autoPublish` is still `true`), that the issue is still open with the same preview, that the destination is the approved one and that the photo is still eligible, and only then sends the post to Blotato for immediate publication. Nothing waits in Blotato’s queue, so Blotato’s calendar never shows these posts ahead of time: the GitHub preview is the calendar. Closing the issue, setting `autoPublish` to `false` or a PM withdrawing a photo at any time before the slot stops that post. A post therefore goes out up to about 15 minutes after its listed time. The Mini must be awake then: a post not sent within 30 minutes of its slot (Mini off or asleep) expires and is not posted late.

Sunday’s cycle prepares Monday through Sunday in Central Time. An initial midweek start prepares the next full week. When a brand with a previous weekly batch resumes midweek, the Mini prepares its missing current week and dispatches only slots still within their normal window. The usual approval and two-week rules apply. The second approval leaves manual approval enabled. To enable automatic scheduling for a brand, set only its `autoPublish` to `true` in the local config. It takes effect for later weeks after Hank has approved two distinct earlier weeks for that brand, and only for the destinations (names and IDs) that match the ones in Hank's last approval. This is checked feed by feed: a destination whose name or ID differs waits for a fresh `/approve` and an issue says why, while the brand's matching destinations keep posting. A destination Blotato could not verify when Sunday's preview was built is listed as held in the preview and gets nothing that week, even if it recovers before its slots; the other destinations post as usual. If drafting next week fails on Sunday (Claude or media unavailable), the current week's approved Sunday posts still go out at their slots, and the drafting failure gets its own issue; only the configured Claude spend limit stops the whole cycle. A missed slot or a delivery hold stays visible in the delivery ledger and preserves the approval. Set it back to `false` to require a fresh comment: it also stops the not-yet-submitted posts of an automatic week already under way.

## Mini setup

1. Create or sign into the Blotato account that will hold both brands. Under **Accounts → Connect account**, connect each professional Instagram account with its own Instagram login. Connect Facebook using a login with admin access to each intended Page, select both Pages, and keep the authorizing login connected. Connect Acacia’s Google Business Profile and select its location. Enable comments, DMs and analytics for the relevant accounts. Confirm that Stay Eden’s first Instagram profile link goes to its stay collection. [Connect Instagram](https://help.blotato.com/settings/social-accounts/instagram.md) · [Connect Facebook](https://help.blotato.com/settings/social-accounts/facebook.md) · [Destinations and subaccounts](https://help.blotato.com/rest-api-reference/accounts.md)
2. In the Mini user's **Keychain Access**, add three generic password items to the login keychain. Use the exact service names below and paste each value into the password field. Grant the logged-in user’s `security` command access when prompted.
   - `social-autopilot/BLOTATO_API_KEY` holds the complete key from Blotato **Settings → API**. [Blotato key setup](https://help.blotato.com/settings/api-keys)
   - `social-autopilot/COMPANYCAM_API_KEY` holds a read-only CompanyCam key with access to photos, photo tags and project labels. For these first two services only, the matching environment variable takes precedence.
   - `social-autopilot/ANTHROPIC_API_KEY` holds a standard workspace API key from the Claude Console. The runtime reads this item directly from Keychain only when drafting. Use a dedicated workspace if you also want to reconcile this job with the Console's spend view. [Anthropic authentication](https://platform.claude.com/docs/en/api/overview)
3. Use Python 3.11+, Node 22+, Git and GitHub CLI. Set the paths in the example config to the original STR brief and the Acacia and Stay Eden checkouts. Refresh their local refs with `git -C ~/acacia-roofing-systems fetch origin main` and `git -C ~/str/abenteuer-stays fetch origin main`. The Mini also fetches the Stay Eden checkout's `main` itself before it picks or rechecks a photo, so a photo removed on GitHub is never posted; that checkout's `origin` must be fetchable by the Mini user without a prompt. If a fetch fails, photo posts wait (an issue says so) and expire if their slot passes. Install the local photo inspector as described below.
4. Use a **private GitHub repository with Issues enabled** for approvals, digests and operational alerts. The Mini’s `gh` login needs read/write Issues access there and read access to Acacia’s facts repo. Use Hank’s separate identity for phone approvals. On the phone, watch that repository’s Issues. Put its `owner/repo` and the verified numeric ID from `gh api users/Halford-cia --jq .id` in the local config.
5. Set `notificationEmail` in the local config to Hank’s own mailbox. Sign into an outgoing account in Apple Mail under the Mini user. Mail delivers inbox notifications directly to that address. GitHub issues carry the previews, digests and operational status.
6. From the reviewed social-autopilot checkout, run the following. The test and demo commands are offline. The last command reads live destination IDs and names for setup. Map each Instagram account, Facebook parent account and Page, and Acacia’s Google account and full `accounts/…/locations/…` ID to the corresponding fields. Confirm the names line up with the intended brands.

```sh
cd ~/social/social-autopilot
python3.13 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m unittest discover -s test
.venv/bin/python -m social.cli demo --week 2026-11-30
data_dir="$HOME/Library/Application Support/social-autopilot"
mkdir -p -m 700 "$data_dir"
cp -n config.example.json "$data_dir/config.json"
chmod 600 "$data_dir/config.json"
.venv/bin/python -m social.cli accounts
```

Before enabling the schedule, run this once as the Mini user. Allow automation of Mail when macOS asks and confirm this setup message arrives in Hank’s mailbox. If Mail refuses access, check **System Settings → Privacy & Security → Automation**. A mail error during operation leaves the arrival eligible for retry and raises an inbox alert in the private operations repo.

```sh
.venv/bin/python -c 'import json; from social.cli import CONFIG; from social.inbox import send_email; send_email(json.loads(CONFIG.read_text())["notificationEmail"], "Social inbox setup", "Hank, your Mini can send social inbox notifications here.")'
```

### Local photo inspector

The photo check uses a one-shot llama.cpp process with Gemma 3 vision weights. The Mini inspects candidate images locally before uploading cleared pixels. On Apple Silicon, install the CLI and download the two model files once, outside the checkout. The downloads total about 3.34 GB. [llama.cpp multimodal CLI](https://github.com/ggml-org/llama.cpp/tree/master/tools/mtmd) · [Vision weights and projector](https://huggingface.co/ggml-org/gemma-3-4b-it-GGUF/tree/d0976223747697cb51e056d85c532013931fe52e)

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

### Claude spending

The `claude` section sets a combined ceiling for both brands. Copy it from the example when upgrading an older config. Add `notificationEmail` to enable email delivery. The retired Blotato contact-budget settings have no effect. Existing batch approvals and publication receipts retain their content and hashes.

| Setting | Example value | Scope |
| --- | ---: | --- |
| `maxTokensPerRun` | 16000 | Input and output tokens together, across one 15-minute tick |
| `monthlySpendLimitCents` | 1000 | $10 of this Mini's Claude usage per UTC calendar month |

Setting either value to zero pauses the entire tick. Before each Messages call the Mini reserves a conservative upper bound for input and the entire requested output allowance. It charges the UTC month of dispatch, syncs the reservation to the locked ledger before sending and settles it from the returned usage even if the writing is rejected. A timeout or missing receipt retains the reservation. Reaching a limit, or having too little room for a request, stops the tick for both brands. Raising a limit is a local config change.

The calculations use standard, global, short-context prices per million input/output tokens of $2/$10 for Sonnet, checked November 27, 2026. Recheck `social/claude.py` when prices change. Anthropic charges incurred by other applications are outside the local ledger. [Models and IDs](https://platform.claude.com/docs/en/models/overview) · [Messages](https://platform.claude.com/docs/en/api/messages/create) · [Anthropic pricing](https://platform.claude.com/docs/en/about-claude/pricing)

### Enable the schedule

After completing config, run these commands **when ready to start the weekly previews**. Loading the LaunchAgent starts the first cycle, which prepares the first preview. This is an example plist following the Mini’s per-user `RunAtLoad`, `StartInterval`, PATH and log pattern.

**When the inbox starts.** Notifications start separately for each verified Instagram account and Facebook Page after Hank’s first approved preview naming that destination. The first eligible cycle only records its start time. Handle earlier arrivals by hand. Blotato captures new activity after connection and retains it for up to 45 days. Once a day the Mini checks the retained comments and DMs back to this destination’s activation time or the 45-day limit, whichever is more recent. This catches delayed arrivals. Previously emailed events are skipped. A renamed or replaced destination waits for approval. A new destination gets its own start time. Reconnecting the same destination resumes its saved position.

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

To pause the Mini, run both commands below. `disable` is what keeps it paused after a restart or a new login: without it, macOS loads the plist from `~/Library/LaunchAgents` again at login and `RunAtLoad` starts a cycle. While paused nothing reaches Blotato: posts are sent only at their slot, so nothing is left waiting in Blotato’s calendar.

```sh
launchctl disable "gui/$(id -u)/com.acacia.social-autopilot"
launchctl bootout "gui/$(id -u)/com.acacia.social-autopilot"
launchctl print-disabled "gui/$(id -u)" | grep com.acacia.social-autopilot   # shows => disabled
```

To resume, enable first (a disabled job refuses to load), then load it again. Loading starts a cycle at once.

```sh
launchctl enable "gui/$(id -u)/com.acacia.social-autopilot"
launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/com.acacia.social-autopilot.plist"
launchctl print "gui/$(id -u)/com.acacia.social-autopilot"
```

Keep `~/Library/Application Support/social-autopilot/ledger/` backed up privately. Its durable write intents and provider receipts prevent duplicate submissions after a crash. A second process exits when the ledger lock is held.

## Content, media and inbox

- Claude Sonnet 5.5 composes seven complete captions per brand in one request using the launch kit’s voice and Central Time windows. It has a rotating set of 17 source cards per brand. The Mini validates each caption against that day’s complete factual wording, permitted topics and editorial phrases, and saves the draft before media uploads. Retrying an interrupted upload reuses the same captions. The Mini rechecks saved copy before opening a preview. Prices, review counts and testimonials are excluded. The booking CTA uses the collection linked in the launch kit. Each Acacia card cites a section of FACTS.md in `social/editorial.py`.
- Before a batch is scheduled, the Mini checks the pinned facts and STR brief for their respective brands. Acacia also compares the local facts and audit blobs to current upstream main and runs the source repo’s own banned-claim scanner on complete captions. If a source changes, review its diff, update affected cards and the source pins, and run the tests. Recheck pending previews.
- Stay Eden uses its property’s full-size files under `public/images` in the stays repo. The Mini tries another candidate if a file is missing. A broken checkout stops the draft and raises an alert. At the slot the Mini fetches upstream `main` and verifies the file still has the same Git blob.
- Acacia requires both the PM’s exact photo tags, `after` and `drone`, and the office’s customer permission label on the source job. See [Acacia photo permission](#acacia-photo-permission).
- For both brands the Mini checks metadata and original pixels. It rejects location and descriptive metadata, then uses a local vision model to screen for faces, house numbers, street signs, readable text, plates and identifiable homes. It requires a matching scene, an empty list of observed risks and an explicit clear decision. Apple’s on-device face and person detectors independently check the final JPEG. A detection or a detector failure holds the photo. This caught a framed portrait that the model missed (`test/fixtures/framed-portrait-room.webp`). Only re-encoded JPEG pixels go to Blotato. Automated screening can miss details, so inspect the first two weeks’ photos on the phone. If a draft has no cleared photo, Instagram stays held and eligible text destinations keep the caption. Withdrawing or changing a photo after the preview holds that day’s photo posts and raises an issue. Any replacement needs a new preview.
- Each new inbound comment or DM gets its own plain-text email, including follow-ups in the same conversation. A comment includes the original caption and post URL when Blotato supplies them. When the post URL is missing, the email identifies the post and provides an inbox link. For an Instagram comment, open the Blotato inbox and select Posts. A DM includes its conversation ID, message text, time and inbox link. A Facebook arrival whose Page cannot be identified is labeled **Unassigned Page**. A message with no text is identified as such. Customer text goes only to Mail. The Mini stores timestamps and event hashes to suppress repeats after polling overlaps or restarts. If Mail accepts an email just before the Mini stops, that email can arrive again after restart.
- Neither brand drafts or sends responses to comments, DMs or reviews. Upgrading retires the thread-handoff ledger and skips previously handled events. Existing GitHub handoff issues can be closed manually. The Mini never uses their state. [Comment fields and retention](https://help.blotato.com/rest-api-reference/comments.md) · [Message fields and retention](https://help.blotato.com/rest-api-reference/messages.md)
- The Monday issue covers the prior Monday through Sunday in Central Time. After downtime, the Mini checks every completed week since the brand’s earliest saved draft or digest. It uses each week’s original Central Time dates and skips reports already issued. This includes posts published manually through Blotato during a week when the Mini never drafted a batch. It counts each post once, on the destination Hank had confirmed for that feed when it was published: the Mini keeps every confirmed destination with the time its approval took effect, so a week that moved to a corrected Facebook Page counts the old Page's posts before the change and the new Page's after it. A destination no one approved (an unapproved corrected-destinations preview, for example) is never counted, whatever already sits on it. Recorded confirmation times determine the boundary when a Page changes between slots. For older ledgers the Mini reconstructs missing history from submitted slots and their saved previews. If a publication receipt survives a disconnect, the digest flags missing attribution and excludes unidentified reach. An unknown destination delays the digest until confirmation or Sunday, when the issue names the missing platform. It sums reported post reach, shows how many posts have a measurement, ranks the top three, and suggests the next test. Shared audiences may be counted across posts. The documented IG/FB endpoints expose post metrics without account-level follower history. Follower change is labeled unavailable. Where Blotato supplies the post-level `followsCount` metric, the digest shows that count with its coverage. Google Business Profile analytics are unavailable. [Post list and snapshots](https://help.blotato.com/rest-api-reference/publish-post/list-posts.md) · [Analytics](https://help.blotato.com/rest-api-reference/analytics.md)

## Acacia photo permission

Once the customer agrees, the office adds **Photo OK** to the job in CompanyCam as a **project label**. Keep the PM’s `after` and `drone` tags on the photo itself. A third photo tag disqualifies the photo. The setting `brands.acacia.photoPermissionTag` defaults to `Photo OK` on existing installs. If the office uses another label, set the full name there. The Mini ignores case and surrounding spaces. A blank setting holds Acacia photos.

The preview links to a public Blotato upload. Before uploading, the Mini uses the photo’s project ID to read that job’s labels. It skips a candidate if it cannot identify the job, read the labels or find the required label. The private ledger records the project ID with the photo ID and version. Hank’s approval and automatic publishing both require this check.

At the posting slot the Mini reads the photo and labels again. The photo must still belong to the same job, be active and non-internal, carry exactly the two photo tags and have the same update time and file hash. Removing the project label stops pending photo posts on all three feeds. A temporary lookup failure raises an issue and blocks submission until a fresh check succeeds within the 30-minute window. Older previews without a saved project ID cannot publish their Acacia photos. Removing permission does not delete a previous upload or retract a published post.

[CompanyCam photos](https://docs.companycam.com/reference/listphotos) · [Photo tags](https://docs.companycam.com/reference/listphototags) · [Project labels](https://docs.companycam.com/reference/listprojectlabels) · [Blotato media uploads](https://help.blotato.com/rest-api-reference/publish-post/upload-media-v2-media.md)

## Delivery and recovery

The approval token covers the brand, week, exact captions, times, media, the photos' private source references, destination IDs and the destination names shown in the preview. The Mini checks the current private preview, the approving comment's author ID and GitHub's edit record for that comment (read through GraphQL: no edit time, no editor). A row is sent only once its slot has arrived (`SUBMIT_AHEAD` is zero in `social/workflow.py`; `LATE_GRACE` is 30 minutes), after the approval or `autoPublish`, the preview and the photo source are checked again in that same cycle. At each submission it also checks that Blotato still reports the destination (name and IDs) the preview verified; a different one holds the row with an issue, a disconnected destination waits for the next cycle, and a destination the preview marked held is never sent anything. It sends one `POST /v2/posts` per eligible destination with no `scheduledTime` (documented: with neither `scheduledTime` nor `useNextFreeSlot` at the body root, the post publishes immediately). Blotato documents no link from a submission ID to its schedule, so a queued post could not be cancelled reliably; sending at the slot means there is nothing to cancel. Accepted submission IDs are polled through the status endpoint. Blotato answers `in-progress` for a submission it cannot match, so polling stops a day after the slot: a post still not confirmed then is marked `unresolved` and gets one issue for manual reconciliation. If one destination is disconnected or unverified (for example Acacia's Google Business location), an issue names it and the brand's other verified destinations, the digest and delivery checks keep running. A rate-limited scheduling request retries on a later cycle. An ambiguous write stays on hold and produces an issue. Inspect the matching brand, time and destination in the Blotato calendar before completing any missing post manually. The Mini never replays an ambiguous write automatically. [Publish](https://help.blotato.com/rest-api-reference/publish-post.md) · [Submission status](https://help.blotato.com/rest-api-reference/publish-post/get-post.md)
