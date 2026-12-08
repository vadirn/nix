# Calibration

Calibration checks whether the diff-mode scope misses mutants the change made reachable. It compares, on real PRs, a scoped run with a full-module run.

## Record

Diff mode reads its hop count from this table. A run on an uncalibrated language says so in its report.

| Language   | Hops | Status       | PRs | Misses per PR | Date |
| ---------- | ---- | ------------ | --- | ------------- | ---- |
| typescript | 1    | uncalibrated | —   | —             | — |
| rust       | 1    | uncalibrated | —   | —             | — |

## Procedure

```
prs = AskUserQuestion("Name three real, merged PRs in <lang> that change production code.")
if lang == rust:
    do("check that the three PRs between them change code reached through a trait object,
        a closure, and a macro; ask for a replacement PR for each form left uncovered")
for each pr in prs:
    if pr is merged: tip = pr.mergeCommit; base = <tip>^1    // main before the merge, squash or not
    else: tip = pr.head; base = Bash(git merge-base <tip> origin/main)
    t = do("extract tip into a throwaway directory: git archive <tip> | tar -x -C <dir>;
        install its dependencies there from its lockfile")
    scoped = do("run diff mode's Scope on the hunks of `git diff -U0 <base> <tip>`, read in the checkout,
        then Validate in t, at the recorded hop count")
    full = do("run the language reference's full-module run in t: the packages owning the changed
        files, mutated whole")    // a module wider than the scope, so a caller the LSP missed can show
    for each mutant that survived in full and is absent from scoped:
        tied = do("is it tied to the change? It is when its function calls or is called by a changed
            function along any path in the module, or shares state a changed function reads or writes.
            Record the tie, or why the mutant is unrelated.")
        if tied: pr.misses += 1
average = sum(pr.misses) / 3
if average <= 1:
    do("record pass: language, hops, PRs, misses per PR, date")
else if hops == 1:
    do("record fail; set hops to 2; rerun this procedure on the same PRs")
else:
    do("record fail at 2 hops; stop and report the misses, since widening further is the user's call")
```

A miss is a surviving full-module mutant, tied to the change, that only the full-module run generated. A mutant that survives in both runs counts as a test gap: it goes into the PR's survivors, outside the miss count.

The calibration report lists, per PR, the scope sizes of both runs, each miss with its tie, and the blind spot behind each miss when one applies.
