---
name: verify
description: >
  Produce evidence for each claim a finished change makes, before calling it done: restate each
  claim so a run can refute it, show its tests fail on the source before the change and on each
  removed condition, run one claim-directed review, then stop by rule. Emits a `## Verification`
  section for the PR body. Triggers: /vdrn:verify, "verify this change", "verify the PR", "is this
  really done", "prove the fix", "can these tests fail". Runs only when asked.
  Skip for a claim about existing behavior with no change under test (use /experiment), a general
  bug hunt (use /code-review), launching the app (use /run), or
  a plan too vague to yield claims (use /probe).
---

# Verify

A passing suite shows the checks ran. This skill asks whether they could have failed.

Input is a finished change. Output is a verdict per claim, with what each run showed.

## Forces

Each step names the force it serves.

1. **Refutable claim**: evidence decides only a claim that some run could refute.
2. **Sensitive evidence**: a check is evidence only if it fails when the claim is false. A run that never executed the changed code still reads as success.
3. **Domain coverage**: a claim quantifies over a domain, such as all chains or every restore point. Tests sample less. Line coverage cannot show the gap, because a covered line can hold an untested condition.
4. **Independence**: an author's warm read re-endorses its own choices. A fresh reviewer gets the code, not the author's conclusions.
5. **Bounded loop**: each round's fixes seed the next round's findings, so the count levels off instead of reaching zero. Stop by rule, not by an empty list.
6. **Durable evidence**: a hand run proves a claim once. The next change can break it, and nothing reruns the hand run. A result a deterministic check can hold should end as one.

## Parameters

- `target` (optional): a PR number, a branch, or a `<base>..<tip>` range. Default: the current branch against the default branch.

## Rules

- **The tip, not HEAD.** The tip is the change's last commit. Copy tests from the tip, and expect green on the tip. HEAD may be many commits later, so its tests can fail on the "before" source for unrelated reasons.
- **Run nothing in the checkout.** Every run happens in a throwaway extract (§Throwaway copy). Use no `git worktree`, because the sandbox keeps `.git/worktrees` read-only. Use no stash, reset or checkout, because other sessions may share the folder. Fixes from step 7 are ordinary edits in the checkout; commit them through `/git commit` when the user asks.
- **One change per run.** Verify one PR, branch or range per invocation, and never start a second while one runs. Verify a stack bottom-up, one PR after another, so each build reuses the last one's output.
- **Every run takes the env file** (§Scratch root). It shares one Rust build output across extracts and caps its memory.
- **A run counts only when the claim's tests executed** (§Executed).
- **Bound every run, and kill its whole process group** (§Bounded run). A removed condition can make a test loop forever.
- **The right red.** A before-run must fail on an assertion about the claim (§The right red).
- **Never edit a PR body unasked.** Route the section through `/git pr`, or ask before `gh pr edit`.
- **Preserve the assignment.** A request to verify authorizes inspection and a report. Only the assigned author with repair permission may change the source. A draft shares one repair round with the delivery host. Resuming or calling this skill again cannot reset it.

## Workflow

```
// Resolve the change
if target is a PR number:
    pr = Bash(gh pr view <n> --json state,headRefOid,headRefName,mergeCommit,baseRefName,body,commits)
        // refused because GraphQL is not available, as in a cloud session: gh api repos/<owner>/<repo>/pulls/<n>
        // (merged, head.sha, head.ref, merge_commit_sha, base.ref, body), plus /commits for the list
    branch = pr.headRefName
    if pr.state == MERGED:
        tip = pr.mergeCommit.oid; base = <tip>^1    // main before the merge
        // squash: <tip> has one parent and its subject ends in "(#<n>)"; a merge commit has two
        // neither holds, as after a rebase merge: ask the user for the range
    else:
        tip = pr.headRefOid; base = Bash(git merge-base <tip> origin/<pr.baseRefName>)
else if target is a range: base, tip = the range; branch = "<base, 7 chars>-<tip, 7 chars>"
else:
    branch = target or the current branch; tip = its tip
    base = Bash(git merge-base <tip> origin/<default branch>)
commits = Bash(git log --reverse --format=%H <base>..<tip>)
diff = Bash(git diff <base>..<tip>)

// 0. Gate
if diff changes no behavior (docs, formatting, pure renames):
    report "no behavior claim; the project's checks cover it" and stop

// Repo-local overrides (they beat these rules' preferences, never the forces)
overrides = do("read the repo's CLAUDE.md and AGENTS.md for what verification needs there:
    production paths, the environment tests need to run instead of skip,
    sibling pairs that must agree, the cell fixture for state matrices")
for each override the repo does not name:
    do("discover it from the code; record it under **Assumed:**")
if the needed environment is missing:
    do("say so before running, in the section's opening and on its Assumed line;
        affected claims end unverified (skipped)")

// 1. Claims (Force 1)
sources = do("collect claims from the PR body, the ticket or crux done-conditions,
    and the commit subjects in base..tip; after a squash merge, the PR's own commit subjects")
for each claim:
    sentence = do("restate as one falsifiable sentence — see §Falsifiability test")
    // cover all the source claims: a sentence that covers less keeps the source's words, or splits
    if not falsifiable:
        do("send it back to its author or to /probe; its verdict is unverified")
        continue
    do("record its shape (§Claim shapes), domain, production files and tests")
    claim.before = do("parent of the first commit in `commits` that touches the claim's
        production files")    // a squash merge has one commit, so before == base
unclaimed = do("production files changed in base..tip, minus the files any claim names")
for each unclaimed file:
    do("make it a claim, often invariance; else list it under Outside the claims with why it needs
        no claim, or under Left open with why it stays unverified")

scratch = do("pick the scratch root and write the env file — see §Scratch root")
t = do("extract the tip — see §Throwaway copy; steps 2 to 6 reuse it")
// every Bash run below takes the env prefix and the bound of §Bounded run

// 2. Red before, green after (Force 2) — skip for invariance claims
for each claim whose shape is not invariance:
    b = do("extract claim.before — see §Throwaway copy")
    do("copy the claim's test files from the tip into b, plus the test helpers they import
        that changed in before..tip")
    if a copied file fails to load in b because it imports what the change added:
        do("trim it to the claim's tests and the imports they use; keep their assertions verbatim;
            name the trimmed file in the claim's item")    // §The right red
    red = Bash(<runner> <test files> <filter>, cwd = b)
    do("check red executed (§Executed) and is the right red (§The right red)")
    green = Bash(<runner> <test files> <filter>, cwd = t)
    do("check green executed and passed")

// 3. Condition removal (Force 2)
for each claim:
    conditions = do("each condition added or moved in before..tip in the claim's production files:
        a guard, a comparison, an early return, a `&&` or `||` term, a refusal")
    for each condition:
        do("in t, remove it: make the guard always pass, so its refusal never fires")
        run = Bash(timeout -k 10 <limit> <runner> <claim's tests>, cwd = t)    // §Bounded run
        do("check run executed; expect red. A crash counts as red: record it as red (crash).
            A run the limit killed counts as red: record it as red (hang)")
        do("restore the file from the tip: git archive <tip> <file> | tar -x -C <t>")
        if run is green:
            do("record a survivor: a missing test, or a condition with no ground (route to /justify)")

// 4. Differential (Force 3) — conditional
if claim.shape == agreement or step 1 found a sibling that decides the same predicate
        through the same helper:
    do("follow references/differential.md")

// 5. State matrix (Force 3) — conditional
if claim.shape == state-space:
    do("follow references/matrix.md")

// 6. Review (Force 4)
Bash(git diff <base>..<tip> > <t>.diff)
findings = Agent(general-purpose, prompt = §Reviewer brief filled with the claim sentences,
    the diff path and t)    // claims only: no evidence, no verdicts
if the Agent tool is unavailable: do("write the filled brief to a file, report its path, and stop")
for each finding:
    do("run its reproducing input in t, or in b when it compares with before;
        label it verified or hypothesis")

// 7. Stop (Force 5)
work = do("collect the verified defects this change introduced or whose failures break its paths")
if this is an assigned draft and the author may repair and work is nonempty:
    do("request one reservation for the in-scope causes through §Prove one repair in the deliver skill")
for each finding from steps 2 to 6:
    if the assigned author may repair it and it belongs to work and (local or admitted in this draft round):
        do("fix it within this single round")
    else:
        do("list it under Left open, with a reason")

// Checks (Force 6)
for each result a deterministic check can hold — see §Checks:
    rung = do("the highest rung that can hold it: the code's form, a type,
        a lint or source-scan rule, a test")
    if its finding is fixed in this change:
        do("run the same check from the repaired tip on the defective revision and on the fix.
            Require the intended assertion to fail before and pass after. Run a valid neighbor on the fix.
            Link all three receipts to the cause. Keep the minimal input or seed.")
    else:
        do("name the check as proposed on the Left open item it would close: what it asserts")

for each fix:
    do("rerun steps 2 and 3 for its claim only; defer its differential or matrix work, with a reason")
if this is a reserved draft repair:
    do("finish that round through the host. Refresh the affected guide and verification sections.
        Name the reviewed revision separately from the repaired revision. Keep unproved results under Left open.")
// uncovered behavior from step 6 stays under Left open; it becomes no new claim
// there is no second review
done = every claim has a verdict and every review finding is triaged

// Output
section = do("fill §State section")
Bash(mkdir -p "$(dirname "$TMPDIR/verify/<repo>/<branch>.md")")    // a branch name may hold a slash
Write("$TMPDIR/verify/<repo>/<branch>.md", section)    // repo: the git root's folder name; /git pr reads this path
do("show the section in chat; list the extracts left under the scratch root")
if the PR is open or not yet opened:
    do("offer to carry the section into the PR body through /git pr")
```

## Reference

### Falsifiability test

A claim is falsifiable if and only if: running the same method on twin systems (identical setup, identical inputs) could produce the opposite verdict. The test fails when the claim is decided by its wording alone (tautology), too vague for any single method to decide it, or asks "is X good" without a measurable criterion.

- Fails: "gap closed". No run can decide it.
- Passes: "`opensWith` and `seed` accept the same chains". A chain one accepts and the other refuses refutes it.

### Claim shapes

The shape picks the methods.

| Shape       | Form                                        | Methods |
| ----------- | ------------------------------------------- | ------- |
| behavior    | "X now does or refuses Y"                   | red→green, condition removal |
| agreement   | "X and X′ accept the same inputs"           | red→green, condition removal, differential |
| state-space | "for every step S and restore R, outcome O" | red→green, condition removal, matrix |
| invariance  | "behavior unchanged" (refactor, moved code) | condition removal on moved or rewritten conditions |

A claim no shape fits, such as a cost claim: name a method that could refute it, or end it `unverified (no method)`.

### Throwaway copy

```bash
dir=$(mktemp -d "<scratch>/verify.XXXXXX")
git archive <rev> | tar -x -C "$dir"
```

Install the copy's dependencies inside it, from its own lockfile, with the repo's package manager. For bun: `bun install --cwd "$dir" --frozen-lockfile`. Bun clones packages from its global cache, so the install takes seconds. If the install fails, report why; the claims that need this copy end unverified.

Before running tests, scan the copy for symlinks into the live checkout. Run this in Bash from the checkout with `dir` set to the extract. `--show-cdup` gives the relative path back to the root. Compare the link and each resolved parent by file identity so a different spelling on a case-insensitive volume still matches.

```bash
set -o pipefail
checkout=$(git rev-parse --show-cdup) || exit 1
checkout=${checkout:-.}
find "$dir" -type l -print0 | while IFS= read -r -d '' link; do
    target=$(realpath "$link") || exit 1
    ancestor=$link
    while [[ -n "$ancestor" ]]; do
        if [[ "$ancestor" -ef "$checkout" ]]; then
            printf 'Link into checkout: %s\n' "$link" >&2
            exit 1
        fi
        target=${target%/*}
        ancestor=$target
    done
done
```

Only exit 0 clears the copy for testing. For a link into the checkout, such as a symlinked `node_modules`, replace the link in the copy with a local install and repeat the scan. If the scan fails or cannot run, the claims that need this copy stay unverified.

A hook may refuse `rm -rf` outside the project. List the extracts left in the report, so the user can remove them.

### Scratch root

Pick the root once per run, before the first extract. It holds the extracts and the shared Rust build output:

```bash
scratch="$TMPDIR"; cargo="$HOME/.cache/verify-target"
if [[ -d /Volumes/phobos/caches ]] && mkdir -p /Volumes/phobos/caches/verify 2>/dev/null; then
    scratch=/Volumes/phobos/caches/verify; cargo="$scratch/cargo"
fi
echo "$scratch"
mkdir -p "$TMPDIR/verify/<repo>"
printf '%s\n' "CARGO_TARGET_DIR=$cargo/<repo>" "CARGO_BUILD_BUILD_DIR=$cargo/<repo>" \
    CARGO_BUILD_JOBS=4 RUST_TEST_THREADS=4 CARGO_PROFILE_DEV_DEBUG=line-tables-only \
    > "$TMPDIR/verify/<repo>/env"
```

The root lands on the phobos drive when the session can write there, else on the internal disk. Only vdrn-studio has phobos. Check the caches folder before any `mkdir`: with the drive unplugged, a folder made under `/Volumes/phobos` sits on the internal disk, and the drive then mounts as "phobos 1". A sandbox that cannot write to phobos also falls back. Name the root on the Assumed line.

Prefix every run with the env file: `env $(cat "$TMPDIR/verify/<repo>/env") <command>`. Each Bash call starts a fresh shell, so an `export` does not carry over. The variables do nothing in a repo without Cargo.

- `CARGO_TARGET_DIR` and `CARGO_BUILD_BUILD_DIR` give every extract of one repo the same build output. Cargo builds each dependency once, and its lock on that folder queues concurrent builds. On vdrn-studio, `~/.zshenv` sets `CARGO_BUILD_BUILD_DIR` to one folder per workspace path, so without the override each extract builds from scratch.
- `CARGO_BUILD_JOBS=4` caps parallel `rustc` jobs.
- `RUST_TEST_THREADS=4` caps libtest's test threads. It does not cap nextest.
- `CARGO_PROFILE_DEV_DEBUG=line-tables-only` cuts memory at link time. Test builds inherit the dev profile.

### Executed

Filter the run by claim, never by environment: no filter may leave out a test because it skips. Then read the runner's output:

- the claim's tests appear by name as passed or failed, so the filter matched them;
- errors = 0, because a file that fails to load reports a fail and runs no test;
- skip = 0 for the claim's tests.

A skipped test is neither red nor green. Its verdict is "unverified (skipped)", never a survivor. Name the missing environment beside it. A condition that survives while some of the claim's tests skipped is a `survivor (n skipped)`, and its claim cannot reach confirmed.

### Bounded run

A test runner starts the test binary as its child. A timeout that kills only the runner leaves that binary running under PID 1. A binary that spins can then fill swap for days.

Wrap each run in coreutils `timeout`, which kills the run's whole process group:

```bash
timeout -k 10 <limit> <runner> <args>    # exit 124: the limit killed the run
```

Set `<limit>` to a few times the run's normal duration. Never pass `--foreground`, because it signals only the direct child.

Put the env prefix before `timeout`: `env $(cat <env file>) timeout -k 10 <limit> <runner> <args>`.

A Rust run builds first, with `cargo test --no-run` under its own longer limit. Then the timed run only tests. Otherwise a cold build or a wait on Cargo's lock counts against `<limit>`, and a killed build reads as red (hang).

A script that runs tests itself starts each run in a new session and kills that group on timeout. `subprocess.run(..., timeout=)` kills only the direct child, so it leaks the binary:

```python
p = subprocess.Popen(cmd, cwd=cwd, start_new_session=True, stdout=PIPE, stderr=PIPE, text=True)
try:
    out, err = p.communicate(timeout=limit)
except subprocess.TimeoutExpired:
    os.killpg(p.pid, signal.SIGKILL)
    out, err = p.communicate()
```

When a run hits the limit, name the killed run in the report. The sandbox hides processes a command did not start, so give the user `pgrep -lf <test binary>` to confirm nothing outlived it.

### The right red

The before-run must fail on an assertion about the claim. A compile error, an import error or a missing export proves nothing. Record it as "wrong red". Then this method cannot confirm the claim, so its verdict is at best partial.

A test from the tip may name an error code, export or helper the before source lacks. Read each failure before counting it.

When the claim's own test calls what the change added, no right red is possible: record that, and the claim ends partial at best.

### Reviewer brief

Fill and send verbatim:

```
Refute these claims about a change. They are hypotheses, not findings.
For each claim, hunt for an input or state under which it is false.
Also list changed behavior inside the claimed files that no claim covers.

Claims:
C1 <sentence>
C2 <sentence>

Diff: <path to the base..tip diff>
Code: <path to the tip extract>. Read it; run anything there.
Keep every edit and scratch file inside it, and restore what you change.
Prefix every command with env $(cat <env file path>). It shares the build output
and caps its memory.

Return one finding per line:
<C-id or "uncovered"> — <what fails> — reproducing input: <exact input, state or command>
A finding without a reproducing input is a hypothesis: mark it so.
Write "none" for a claim you could not refute.
```

### Checks

A deterministic check gives the same pass or fail on every run, with no judgment. A result can become one when it has an oracle: an input with a known output, a state with a named refusal, or a structural rule a scan can read.

If you would explain a constraint in a comment, a higher rung was missed.

| Result                                                        | Usual check |
| ------------------------------------------------------------- | ----------- |
| survivor                                                      | a test that goes red with that condition removed |
| refuted claim, or a verified finding with a reproducing input | a regression test on that input |
| disagreement between siblings                                 | one shared function both call, or a test that feeds every disagreement input to both |
| matrix cell that ran                                          | a parameterized test over the repo's cell fixture |
| probe run outside the test runner                             | the same probe inside the runner; name the seam it needs when the repo blocks it |
| hand mutation                                                 | a mutation-testing gate, once the repo wires one |

No deterministic check fits a cost or timing claim, a prose-only finding, or a hypothesis without a reproducing input. Its Left open item says so, with the reason.

### Verdicts

- `confirmed`: every applicable method ran, could have failed, and left no survivor.
- `refuted`: a run produced a counterexample. One inferred from code is a hypothesis under Left open.
- `partial`: some methods or matrix cells did not run, or a removed condition survived.
- `unverified`: no method could run, no method fits the claim, or the claim's test skipped.

"Unverified" is a legal ending when the section says so.

### State section

The section has two readers. A PR reviewer reads from the top and stops once satisfied, so it opens with the verdict and says everything in plain words. The next `/vdrn:verify` pass reads what is left open, so every open item keeps its reason and every unrun matrix cell stays. The marker line names the tip the section verified, so `/git pr` can tell a stale section by comparing it with HEAD.

```markdown
## Verification
<!-- verify: tip <sha> -->

<How many claims hold, and the first gap a reviewer should weigh. The evidence every claim shares. Each applicable method that did not run, with its reason. What the review found: "A fresh review found <n> problems: <n> fixed, <n> left open below." or "A fresh review found no problem.">

**Claims**

1. **<Short lead.>** <Verdict>. <The step-1 sentence, verbatim.> <Evidence the other claims do not share.>

**Left open**

- <What fails, in plain words> — <reproduced | not reproduced> — <why it stays>. <The check that would close it, if one would.>

**Fixed while verifying** (each now has <the check that holds it>)

- <What failed> — <the fix>.

**Outside the claims:** <changed file or behavior no claim covers> — <why it needs none>.

**Assumed:** <what the repo does not name> — <what was used>.
```

- **Plain words.** Say what happened, not which method ran. Shape, method, red, green, survivor and rung stay out of the section. Keep the four verdict words.

  | Internal                       | In the section |
  | ------------------------------ | -------------- |
  | red before, green after        | its tests fail on the code before the change and pass after |
  | condition removal, no survivor | removing any check the change added makes a test fail |
  | red (crash)                    | removing `<condition>` crashes the tests |
  | red (hang)                     | removing `<condition>` makes the tests hang |
  | survivor                       | removing `<condition>` at `<file:line>` breaks no test |
  | survivor (n skipped)           | removing `<condition>` at `<file:line>` breaks no test that ran; <n> of its tests skipped |
  | wrong red, or no right red     | its tests cannot run on the code before the change, so they show only that it works now |
  | hand run                       | checked by hand, no test |
  | skipped                        | its tests skipped: <missing environment> |
  | verified, hypothesis           | reproduced, not reproduced |

- **No commands.** The PR's Check section tells a reviewer how to reproduce the change, and the next pass derives its own runs. So the section gives no command to run, only what each run showed. Inputs a finding names, such as a denied command line, stay.
- **Shared evidence once.** Evidence that several claims share goes in the opening, naming those claims: "C1–C3's tests fail…". A claim's item adds only what differs, such as a hand run or a count of cases that fail before the change.
- **A lead, then the exact claim.** Each claim opens with a bold lead of a few words a reviewer can skim. Then come its verdict and its step-1 sentence, verbatim. The list's numbers are the C-ids.
- **Open before fixed.** Left open comes before Fixed while verifying, because it is what the reviewer must judge. Findings that stay open for one reason share an item that lists their inputs. Where grouped findings differ in outcome or reason, each keeps its own beside its input.
- **A check joins its finding.** A proposed check goes on the open item it would close. An added check goes on its fixed item, or in the Fixed heading when every item shares it. A check that closes no listed item stays out.
- **An empty block is dropped.** A confirmed verdict already says every applicable method ran clean, and the opening names each applicable method that did not run. So a missing block never reads as unconsidered.
- **Matrix and disagreements sit under their claim.** See `references/matrix.md` and `references/differential.md`.
