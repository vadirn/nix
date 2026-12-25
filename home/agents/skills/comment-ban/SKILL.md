---
name: comment-ban
description: >
  Set up a lint-enforced ban on code comments in a repo with ast-grep: rules whose messages name
  the fix, a sweep that deletes the existing comments and encodes what they knew, and a CI list of
  the comments the ban still allows. Polyglot; Rust and Blood templates included. Triggers: /comment-ban,
  "ban comments", "lint comments away", "comment sweep", "enforce no comments". Skip for judging
  one comment in review (read the diff) and for detecting missing docs on public APIs.
---

# Comment ban

Ban code comments with deterministic checks, not prose. A comment is an unenforced claim, and the next agent copies it as precedent. This skill sets the ban up in a repo, sweeps the existing comments, and leaves a CI list of the comments the ban still allows, for a reviewer to judge.

The tool is ast-grep: one binary, tree-sitter grammars for most languages, a `message` and `note` per rule, and `ast-grep test` for rule tests.

Bundled with this skill, at `dir` (this file's folder):

- `references/kinds.md`: the verified comment node kinds per language, and how to check them.
- `templates/rust/`: `sgconfig.yml`, 8 rules with tests, and the inventory rule, from the first run (vadirn/writer-harness#372). `ast-grep test --skip-snapshot-tests` passes inside it.
- `templates/blood/`: 4 rules with tests and the inventory rule for Blood, a language ast-grep loads as a custom grammar. `references/kinds.md` says how to build `lint/grammars/blood.so`; the tests pass once it is built.
- `scripts/changed-comments.sh [base] [inventory-dir]`: prints `file:line: text` for each allowed comment a branch adds or changes. `AST_GREP_SCAN_ARGS` passes extra flags to each `ast-grep scan`.

## Flow

```
dir = this skill's folder

// Gather state (parallel)
extensions = Bash(git ls-files | sed -n 's/.*\.//p' | sort | uniq -c | sort -rn)
setup      = do("read the repo's lint, format and CI config")
version    = Bash(ast-grep --version)

// Guards
if ast-grep is missing: do("add ast-grep and jq to the dev shell or CI image"), then gather state again
scope = do("the languages in extensions, leaving out code the project plans to delete and vendored or generated files")
if scope is empty: stop

// Inventory
kinds_ref = Read(dir/references/kinds.md)
for lang in scope:
    if kinds_ref has no row for lang, or version is newer than the one kinds_ref names:
        do("dump a sample's tree and count each kind on the real files, per kinds_ref § Dump a tree and § Count a kind")
    if lang has no built-in grammar:
        do("build and register its grammar, per kinds_ref § A custom grammar")
custom_flag = "--custom-languages allow" if a custom grammar is in scope and version >= 0.50.0, else ""
counts = do("count comments per kind and per directory")

// Exceptions
exceptions = AskUserQuestion("which comments stay allowed? <recommendation, per § Exceptions>")

// Rules
for lang in scope:
    if dir/templates/<lang>/ exists: Bash(cp -R dir/templates/<lang>/. .)
    else: do("write the rules in § Rules against lang's kinds")
    do("set each rule's files and ignores to the repo's layout, per § Rules")
do("write valid and invalid cases for every rule, per § Rules")
loop:
    tested = Bash(ast-grep test --skip-snapshot-tests <custom_flag>)
    if every rule passes its valid cases and fails on each invalid one: break
    do("fix the failing rule, or tune its word list against the real hits")

// Sweep
baseline = Bash(<the repo's formatter check>)
loop:
    hits = Bash(ast-grep scan --json=compact <custom_flag>)    // from the repo root
    if hits is empty: break
    do("delete each hit by byte range, per § Sweep")
do("fix only the formatter diffs that baseline did not already show")
do("build and test what the environment can run, and name what it cannot")

// Encode what the deleted comments knew
for comment in do("the deleted plain comments in the diff; doc lines mostly restate names"):
    do("sort it and encode it, per § Encode")

// Kept-comment list
do("add one inventory rule per language under lint/inventory/, per § Kept-comment list")
Bash(cp dir/scripts/changed-comments.sh scripts/)
do("add the changed-comments CI step, per § Kept-comment list")

// Wire in
do("add the lint CI step, per § Wire in")
do("replace the repo's comment-policy prose with one line that points to the rules and the script")
do("open a draft PR that lists the rules, the sweep counts, what was encoded, and what is left open")
```

## Reference

### Exceptions

Ask once, with a recommendation. Candidates: docs on public items of library packages that other packages link; `// SAFETY:` before `unsafe`; license headers and tool directives the toolchain reads (`//go:`, `#!`, `# type:`). Prefer exceptions a rule can check by shape. "An external system's quirk" has no shape, so it goes to a test named for the quirk.

### Rules

Put `sgconfig.yml` at the repo root with `ruleDirs: [lint/rules]` and `testConfigs: [{testDir: lint/rule-tests}]`. Rule `files` and `ignores` resolve against the folder that holds `sgconfig.yml`, while a scan covers only the directory it runs from, so scan from the root.

One rule per reason a comment exists, each `severity: error`:

- `no-comment`: every comment except the exact exceptions, and hidden prose such as Rust's `#[doc = "…"]`.
- Doc scope: docs only on public items of library packages (`no-private-doc`, `no-module-doc`, `no-doc-in-binary`). Only Rust and Blood mark a doc in their trees. Elsewhere, match the doc by its text and the node it `precedes`.
- Doc shape, for the docs that survive. `doc-states-contract` bans reasoning words and tracker ids. `doc-length` allows three lines at most. `doc-sections` allows only Errors, Panics and Safety.
- `no-lint-suppression`: `#[allow]`, `#[expect]`, `eslint-disable`, `@ts-ignore`, `# noqa`, `//nolint`.

Each `message` states the ban in one sentence. Each `note` maps the reason for the comment to its fix: rename or extract (what it does), a type (an invariant), a test ("do not change"), the commit message (why), a module split (a section banner), the tracker (a limit to lift later). Avoid `*` in notes, because the renderer reads it as Markdown.

Test cases include a comment-like string and a comment inside a macro body. Tune word lists against the real hits: "until" alone flags "until it ends", so narrow it to "until we".

### Sweep

Delete each hit by byte range, from the end of each file backwards:

- A Rust doc node's text ends in its newline, so subtract 1 from its end offset first. A Blood doc's range already stops before the newline, so use its end offset as it is. For another grammar, check whether `.text` ends in `\n` before deleting.
- Drop the line when it becomes blank, and otherwise trim its trailing whitespace.
- Remove the blank lines this leaves after an opening bracket, before a closing one, or next to another blank line.

Take the formatter baseline before the sweep. A formatter on a dirty baseline rewrites code nobody touched.

### Encode

Sort each deleted plain comment:

- Already pinned by a test or an error message: nothing to do.
- A magic number with an outside source: a named constant.
- A claim inside a test: the assertion's message.
- An open condition: an item in the tracker.
- An ordering or timing rule with no test: the test, or a tracker item for it.
- A section banner: a module split, reported as open work.

### Kept-comment list

Each inventory rule sits outside `ruleDirs`, with `severity: hint`, and matches every allowed comment (Rust: `dir/templates/rust/lint/inventory/kept-comment.yml`). `changed-comments.sh` intersects the `git diff -U0 base...HEAD` line ranges with each inventory rule's hits. For a custom grammar on ast-grep 0.50.0 or later, run it with `AST_GREP_SCAN_ARGS='--custom-languages allow'`.

On pull requests, the CI step writes the list to `$GITHUB_STEP_SUMMARY`, prints a `::notice` per row, and sets a `comments-changed` label, which it removes when the list is empty. The label needs `pull-requests: write`:

```yaml
- name: changed comments
  if: ${{ github.event_name == 'pull_request' }}
  run: |
    list=$(scripts/changed-comments.sh "origin/$BASE") || exit 1
    if test -z "$list"; then
      gh api -X DELETE "repos/$GITHUB_REPOSITORY/issues/$PR/labels/comments-changed" >/dev/null 2>&1
      exit 0
    fi
    { echo '### Comments this PR adds or changes'; echo; echo '```'; echo "$list"; echo '```'; } >> "$GITHUB_STEP_SUMMARY"
    while IFS= read -r row; do
      file=${row%%:*}; rest=${row#*:}; text=${rest#*: }
      echo "::notice file=$file,line=${rest%%:*},title=Kept comment::${text//\%/%25}"
    done <<<"$list"
    gh api "repos/$GITHUB_REPOSITORY/issues/$PR/labels" -f 'labels[]=comments-changed' >/dev/null
  env:
    GH_TOKEN: ${{ github.token }}
    PR: ${{ github.event.pull_request.number }}
    BASE: ${{ github.base_ref }}
```

The checkout step needs `fetch-depth: 0`, or the base ref is missing.

### Wire in

The lint CI step runs `ast-grep test --skip-snapshot-tests && ast-grep scan`, with ast-grep and jq in the dev shell or CI image. A custom grammar such as Blood's needs its build step before this one, and `--custom-languages allow` on ast-grep 0.50.0 or later (`references/kinds.md`).
