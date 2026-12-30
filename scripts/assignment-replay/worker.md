# Deliver a draft with no chat open

The delivery worker is a background job on vdrn-studio. Claude Code or Codex hands it a committed change with `~/.local/bin/deliver assign`. It runs the checks, opens one draft PR and gets one independent review. When the author includes implementation lessons, it also compares the verified design with a fresh alternative. It never merges or edits code.

launchd starts it at login, when a request arrives and every five minutes. Each pass takes a lock, does what can be done and exits. The Trinket daemon announces no finished run, so the worker looks instead.

Assignments follow [this format](../../home/agents/skills/deliver/references/assignment.md).

## What it checks first

- **A person asked.** A prompt hook in each client stores the time and a hash of each prompt a person sends, never its text. The assignment needs one from that chat within a day. Messages from other agents and background tasks do not count. The filter knows them by how they open, so a new kind of app-written message needs adding to `AGENTS` in `deliver.py`. This guards against mistakes, not against a hostile program running as you.
- **The checks are approved.** [`repositories.json`](../../home/agents/delivery/repositories.json) lists each repository's commands. The worker reads it from `origin/main`, so an unmerged edit approves nothing. A command taken off the list stops running, even for work already assigned.
- **Everything it needs is there.** With a tool, sign-in or the approved `sdlc` build missing, the worker spends nothing and says why.

## How a check runs

Each check gets a fresh copy of one commit. `assertion-red` and `comparison` also run on the merge base, with the test files carried over. The macOS sandbox lets the command read the system and its copy, write only its copy and use no network. It can still see that a file outside exists, and its size, but not read it. Dependencies install in an earlier step that can reach the web over HTTPS, but nothing on this Mac and not the home folder. The check then runs on fresh copies of the files, so nothing that step left running can read them. Only an `AssertionError` counts as failing for the right reason. The `input` text is the author's word: the runner cannot see what a test passes in.

## Visual checks for Crux

The [Crux policy](../../home/agents/delivery/repositories.json) selects `crux.markdown.blockquotes` for `CRUX-36` or for a change to any of these files.

- `src/lib/markdown.ts` renders Markdown.
- `src/routes/i/[ref]/+page.svelte` displays the item body.
- `src/lib/components/Emissions.svelte` displays the log.
- `src/app.css` styles both views. Any change to this file runs the check.

The worker compares committed paths with the merge base of the immediate parent and includes both sides of renames. It runs the check once even when several paths and the work reference match. A test-only change on top of a styling branch skips the browser. Keep the actual ticket on each assignment. The worker checks the current selection again on resume.

The check adds four separate conditions. It renders a synthetic item through Crux's Markdown and Svelte code in the usual offline check sandbox. Only a bounded static page with inline styles and fonts leaves that copy. After the worker discards the copy, its own Playwright installation opens the page in sandboxed Chromium. Each theme gets a fresh offline context with page scripts, service workers and requests disabled. No app server runs.

The [inspector](../../home/agents/delivery/blockquote/inspect.mjs) measures a quotation between two aligned paragraphs in the body and a log entry at 700 × 450. Each needs at least 8 px of indent. The line must contrast with both the page and the quotation fill by at least 3 to 1 along 90% of its sampled height.

To measure the text against its own background, the inspector takes a second screenshot with the letters hidden. It compares the same pixels in both images and keeps only the original. The text must fit, and the letters must change pixels by at least 3 to 1 across a fifth of each text span. These thresholds apply to this fixture and its typeface.

Missing markup, fonts or screenshots leave the check unfinished. A rendered page that misses the thresholds fails the check. The worker binds each observation to the checked commit. Its receipt names two private screenshots under `~/Library/Application Support/Deliver/renders` by their SHA-256 digests. It uploads neither image.

The [visual check](../../home/agents/scripts/visual_checks.py) records a fingerprint of its Python code, fixture, browser inspector, package manifest and lockfile in the assignment. A retry can reuse results while that fingerprint matches. If it changes or an old assignment lacks it, the worker waits. For an unpublished draft, send the assignment again with `deliver assign` to run fresh checks on the same commit.

Set up the browser once from the Nix root on the worker Mac. Ordinary assignments can run without these dependencies.

```sh
cd home/agents/delivery/blockquote
bun install --frozen-lockfile --ignore-scripts
node node_modules/playwright-core/cli.js install chromium --only-shell
```

## Design advice

The author records three short observations in `lessons` before leaving the chat. The worker stores them in the private delivery database, separate from the draft text, verification and independent review. Older assignments without this field keep their original behavior.

After the independent review finishes, the worker records the delivery outcome. A separate read-only Codex turn receives the observations, the diff against the immediate parent, named test evidence, guide questions and review findings. It has no shell or web search. It compares the designs against the same cases and names what it adds beyond the review.

Bloody PRs shows the recommendation beside the matching draft. Open **View evidence** for the reasoning and the next case to test. A recommendation leaves readiness and repair permissions unchanged. If you approve a replacement, verify and review the new revision again.

The worker checks the local revision and the open draft before and after the comparison. A withdrawal discards late advice. The worker reserves the comparison once and records an interruption if the process dies after reservation. A review gap, invalid lessons, input over 96,000 bytes, a timeout after 120 seconds or an invalid answer leaves an explanation in place of a recommendation. None starts a second review.

## When it waits

The worker notifies you once and `deliver status` keeps the reason. `deliver retry <ref>` continues after you fix a cause outside the draft, such as a refused title check, a failed push or an interrupted check. One retry covers one interruption. `deliver withdraw <ref>` stops it before the next push, PR or review and frees the checkout. A withdrawn assignment needs a new prompt from you before a chat can assign it again.

- A failed read, such as GitHub being offline, repeats with growing pauses. After eight failures it waits.
- A check that was interrupted or could not run waits, because its result is unknown.
- A check that failed is final for that assignment. Fix the change, or after a new prompt from you send the same one again.
- The worker pushes the commit it checked. A newer commit on the branch stops the draft before the push.
- Missing proof stops before the push. The same chat can correct the assignment and send it again.
- A PR whose creation got no reply is looked up, never created twice.
- A parent that moves after the draft opens leaves the draft unreviewed.

One checkout holds one assignment until it is withdrawn, so give each draft its own worktree.

Three waits outlast a retry, because the step may have happened or may happen only once:

- **"uncertain publication"**: GitHub never confirmed the PR. Look for it on GitHub. The text it would carry is in `~/Library/Application Support/Deliver/drafts`.
- **"reconcile the outstanding review"**: the review started and left no result.
- **A stage the Trinket engine refused**: the same request would be refused again.

For these, finish the draft by hand, then withdraw the assignment.

## Not covered

- The runner proves that a named test passed or failed. It cannot tell a boundary from a neighboring case, so one test can be offered as both. The review and you judge that.
- The repair round after a review still needs a chat and has no `deliver` command.
- A stacked draft targets its parent branch, but the worker does not link the PRs as a GitHub stack.

## Test

From the Nix root, run `python3 -B -m unittest discover -s scripts/assignment-replay -p 'test_*.py'`. GitHub, the reviewer and the Trinket client are stand-ins. The check runner's tests use the real sandbox.

To include the visual trial, set `CRUX_VISUAL_TRIAL="$HOME/Documents/crux"` for that command. It needs the pinned Crux commit, the browser above and the approved SDLC package installed locally. The trial runs the worker's checks on temporary commits, passes the receipts directly to the installed preparation program and checks that incomplete or stale evidence blocks the draft. It never invokes a live delivery.
