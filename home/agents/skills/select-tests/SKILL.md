---
name: select-tests
description: >
  Recommend the fewest tests that cover each risk in a change, then validate the set with mutation
  testing: baseline example tests for every risk, add-ons chosen per risk, a mutation score, and
  every surviving mutant named as a missing edge case. TypeScript/JavaScript (Stryker, fast-check)
  and Rust (cargo-mutants). Modes: diff (default), audit, calibrate. Invoke explicitly with
  /select-tests. Skip for writing tests first (use /tdd) or proving a finished change's claims
  (use /verify).
disable-model-invocation: true
---

# Select tests

Pick the fewest tests per risk, then let mutants judge the pick. The recommend step names risks from an edge-case checklist and assigns tests to them. The validate step mutates the code in scope and asks two questions. Does each kept test kill a mutant that only it kills? Does each surviving mutant point at an edge case the recommendation missed?

Input is a change on a branch, or a module for an audit. Output is a per-risk test set, a mutation score, and a named edge case for every survivor.

## Rules

- **Manual only.** The user runs this skill by hand. Keep the repo's CI config, workflow files and merge gates as they are.
- **Fresh mutants in diff mode.** Each diff run mutates from scratch. Pass Stryker `--force` and leave `--incremental` off; leave cargo-mutants `--iterate` off. Incremental mode belongs to audit mode only.
- **Mutation tools work on copies.** Stryker mutates in its sandbox, and cargo-mutants in its scratch tree. Leave cargo-mutants' `--in-place` off, so the checkout stays untouched.
- **Kill data per test.** Minimality needs every killing test per mutant, not the first. Pass Stryker `--disableBail`, and cargo `--no-fail-fast` (§Validate).
- **Pin found bugs.** When a property, fuzz or model test finds a real bug (it fails on unmutated code), shrink the counterexample and keep it as an example test beside the add-on.
- **The scope comes from calibration.** Use the hop count that `references/calibration.md` records for the language. It starts at one hop: changed functions plus their direct callers.

## Modes

| Mode      | Scope                                                                               | Mutation |
| --------- | ----------------------------------------------------------------------------------- | -------- |
| diff      | the diff against `merge-base(HEAD, main)`, plus direct callers of changed functions | fresh |
| audit     | one module, whole                                                                   | incremental |
| calibrate | three real PRs per language, scoped run against full-module run                     | fresh |

The default mode is diff. `audit <path>` and `calibrate <lang>` select the others; calibrate follows `references/calibration.md`.

## Workflow

```
lang = do("detect from the changed files: .ts/.tsx/.js/.jsx/.mjs/.cjs → typescript, .rs → rust;
    a diff in both runs the workflow once per language")
ref = references/<lang>.md                     // read it now; its steps fill the do() calls below
if mode == calibrate:
    do("follow references/calibration.md for <lang>") and stop
do("check ref §Requirements; stop on the first missing tool and name it")

// 1. Scope
if mode == diff:
    base = Bash(git merge-base HEAD origin/main)    // `main` when no origin
    hunks = do("parse `git diff -U0 <base>` into new-side line ranges per file")
    prod_hunks, test_hunks = do("split hunks into production and test files by the repo's test layout")
    probe = LSP(documentSymbol, the first changed file)
    if probe answers "Executable not found":
        do("stop; name the missing server (rust-analyzer or typescript-language-server)
            and how to install it")
    if prod_hunks is empty and test_hunks is not empty:    // test-only diff
        changed = do("the production functions the changed tests call directly: LSP outgoingCalls
            from each changed test function, kept to production files in the workspace")
        callers = []
    else:
        changed = do("the function enclosing each production hunk: LSP documentSymbol (ref §Scope)")
        callers = do("LSP incomingCalls on each changed function, kept to workspace files;
            repeat on the result for each extra hop the calibration record sets")
else if mode == audit:
    changed = do("every function in the module at <path>"); callers = []

do("show the scope: changed functions, callers, and each blind spot (§Blind spots) that touches them")

// 2. Recommend
risks = do("walk references/checklist.md over each changed function and caller;
    keep each edge case the code can reach; one risk per reachable case")
for each risk:
    risk.example = do("an existing example test that pins it, else a new one to write")
    risk.addons = do("each add-on whose trigger the risk meets (checklist §Add-ons), checked
        independently of the others and of the example")
recommendation = do("fill §Recommendation")
do("write the missing tests; show the recommendation with each new test marked")

// 3. Validate
if mode == diff: run = do("run the mutation tool over the scope, per ref §Validate")
else: run = do("run the mutation tool over the module, per ref §Audit")
score = (killed + timeout) / (killed + timeout + survived + no_coverage)
kept = do("minimize the scope's tests by §Minimality")
for each surviving or uncovered mutant:
    do("name the missing edge case it shows, in checklist terms, with the input that would kill it;
        or mark it equivalent, saying why it behaves like the original on every input")
for each bug an add-on found:
    do("pin its shrunk counterexample as an example test")

// 4. Report
report = do("fill §Report")
Bash(mkdir -p "$TMPDIR/select-tests/<repo>")
Write("$TMPDIR/select-tests/<repo>/<branch or module>.md", report)
do("show the report in chat")
```

## Reference

### Blind spots

Call hierarchy misses some callers, so the scope can miss them too:

- **Dynamic calls**: calls through a computed name, a callback registry, or `any`.
- **Trait objects**: `dyn Trait` dispatch, where the implementation is chosen at run time.
- **Closures**: a function passed as a value and called later.
- **Macros**: calls inside macro invocations or generated code.

For each changed function, `rg` its name across the workspace. A hit outside the LSP callers that sits in one of these four forms goes into the report under Scope as a possible caller, unmutated.

### Minimality

Each kept test must kill a mutant that only it kills among the kept tests.

```
if no killed mutant names a killing test:
    do("skip minimality; report it as not computed, with why the kill data is missing")
    return
candidates = do("the tests this run recommended or wrote, ordered by run time, slowest first")
for each test in candidates:
    others = kept - {test}
    if killed(test) ⊆ killed(others) and every risk mapped to test keeps another example test:
        kept = others
```

Recompute after each drop. Two tests that kill the same set are each non-unique, but dropping both loses the set. The risk guard keeps the baseline: every risk ends with at least one example test.

Minimality drops only tests this run recommended or wrote. A pre-existing test whose kills other tests all share goes into the report as redundant, for the user to judge.

Add-ons outside the test runner, such as a fuzz target, lack kill data. They stand on their risk trigger alone; the report says so.

### Recommendation

```markdown
## Recommendation

| Risk | Function | Example test | Add-ons |
| ---- | -------- | ------------ | ------- |
| <edge case, in checklist terms> | <file:fn> | <existing test id, or "new: <name>"> | <technique — trigger met>, or — |
```

### Report

```markdown
## Test selection: <branch or module>

<Mutation score, the scope's size, and the first survivor for a reviewer to weigh.>

**Scope**: <n> changed functions, <n> callers at <hops> hop(s). <Possible callers from §Blind spots, unmutated.>

**Recommendation**: <the §Recommendation table, after minimality>

**Survivors**

- <file:line> <mutant description> — missing edge case: <case> — input: <input that would kill it>
- <file:line> <mutant description> — equivalent: <why it behaves like the original on every input>

**Dropped**: <tests minimality removed, each with the tests that cover its kills>

**Redundant pre-existing tests**: <test — the tests that cover its kills>

**Pinned bugs**: <counterexample — the example test that now holds it>

**Unchecked**: <add-ons that lack kill data; anything the run skipped, with why>
```

Drop an empty block.
