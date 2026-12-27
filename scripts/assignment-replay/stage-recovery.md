# Resume one draft after a lost reply

The host can resume three short SDLC calls through the Rust client. Each invocation of `stage_recovery.wake` advances one saved step and returns. A completion, startup or an external launchd job can supply the next wake. The host never depends on an open chat.

1. Use the same clean checkout, immediate base, author grant, approved package hash and check receipts as [draft preparation](preparation.md). Keep the host database private. Choose the keyed path at the start of the assignment. Mixing it with a synchronous handoff would create two writers.
2. Call `stage_recovery.enqueue(host, ref, actor, current, draft, host_allowed=True)` with fresh authority. Keep its key. The host binds preparation to the physical checkout and branch, then binds review planning and collection to the observed PR. A new revision needs a fresh, authorized binding and its own receipts.
3. Read `unfinished(host)` on startup or advance the key named by a completion. Resolve the key against the trusted host database. Refresh the live owner, grant, checkout, parent, tip, PR and permissions before each call. Pass the current claim snapshot to `wake`. Never accept identity or a workflow result from a notification.
4. Supply a trusted `readback()` that queries the destination for the bound repo, branch and base, returning the complete draft or `None` for confirmed absence. Fail on lookup errors or multiple matches. Provide an empty private directory and a `publish(key, title, path)` handoff to the authorized git skill. It performs at most one create. After an uncertain write, read back the exact draft or stop for the owner. If the PR is already bound, include its number on the next wake.
5. Leave `review=None` while heavy work is deferred. When allowed, pass `independent_review.native_review`. A review that times out or breaks is saved as failed. A reservation with no receipt, such as after a crash, needs reconciliation. Collection preserves unavailable or incomplete evidence. Check the persisted result before reporting success.
6. The host invokes `trinket-next run <workflow> - --key <key> --package-hash <hash> --json` and `trinket-next show <id> --json`. Use the same private store across restarts. The first call saves the request before submitting. A missing submission reply permits at most three submissions in total with the original key. The next wake then stops the stage and records why. Only a late reply to one of those submissions reopens it. A refused submission or status read (exit 2) stops the stage and records why. Any other failed status read can be repeated. A refusal, changed input, failed run or unresolved write needs attention. Never manufacture a fresh key to retry an uncertain action.

The Rust client needs the keyed admission route. An older daemon refuses that route. Never fall back to unkeyed submission. This module installs no scheduler, gives no permission to publish and changes no global hooks. [The delivery worker](worker.md) supplies all three.

Run `python3 -B -m unittest discover -s scripts/assignment-replay -p test_stage_recovery.py` from the Nix root for the isolated host tests.

## Send a draft to Bloody PRs on this Mac

Use `Host.desktop()` for both clients from the first claim through recovery. It uses one private `~/Library/Application Support/Bloody PRs/delivery.sqlite`. Reopening the same path rebuilds the read-only view after an interrupted write. A host using a different database keeps its own claims. Switching paths mid-assignment creates a different store.

After a committed change the host takes the writer lock again and reads current claims. It replaces `delivery.json` atomically with form 1 and a list of bound drafts, newest assignment first. Unbound and local work stay out. The file carries work and assignment IDs, the GitHub destination and revision, the published body, coverage, review and proposed actions. It contains no checkout grant, chat destination or executable commands. Publishing this view gives the reader no authority to change a PR.

The Mac app polls this file while open. The latest assignment for a PR owns the verdict. Its repair and original receipts stay separate. Older assignments remain readable as history. A warning about a failed display update means the file can be stale until the host reopens or commits another change. Reconcile the local view from the host database. Never repeat the external action to refresh a display.

Run `python3 -B -m unittest discover -s scripts/assignment-replay -p test_desktop.py` to exercise restart, cancellation, report-only collection and late results in temporary directories.
