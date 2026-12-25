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

## 1. Inventory

1. List the languages by `git ls-files` extension, and the lint, format and CI setup.
2. Leave out code the project plans to delete, and vendored or generated files.
3. Read `dir/references/kinds.md` for each language in scope. For a language it lacks, or after an ast-grep upgrade, dump a sample's tree and count each kind on the real files, as that file shows. Never assume a kind.
4. Count comments per kind and per directory.

## 2. Decide the exceptions

Ask the person once, with a recommendation. Candidates: docs on public items of library packages that other packages link; `// SAFETY:` before `unsafe`; license headers and tool directives the toolchain reads (`//go:`, `#!`, `# type:`). Prefer exceptions a rule can check by shape. "An external system's quirk" has no shape, so it goes to a test named for the quirk.

## 3. Write the rules

Copy `dir/templates/rust/` for Rust or `dir/templates/blood/` for Blood, then set each rule's `files` and `ignores` to the repo's layout. They resolve against the folder that holds `sgconfig.yml`, while a scan covers only the directory it runs from, so scan from the root. For another language, write the same rules against its kinds. Put `sgconfig.yml` at the repo root with `ruleDirs: [lint/rules]` and `testConfigs: [{testDir: lint/rule-tests}]`.

One rule per reason a comment exists, each `severity: error`:

- `no-comment`: every comment except the exact exceptions, and hidden prose such as Rust's `#[doc = "…"]`.
- Doc scope: docs only on public items of library packages (`no-private-doc`, `no-module-doc`, `no-doc-in-binary`). Only Rust marks a doc in its tree. Elsewhere, match the doc by its text and the node it `precedes`.
- Doc shape, for the docs that survive. `doc-states-contract` bans reasoning words and tracker ids. `doc-length` allows three lines at most. `doc-sections` allows only Errors, Panics and Safety.
- `no-lint-suppression`: `#[allow]`, `#[expect]`, `eslint-disable`, `@ts-ignore`, `# noqa`, `//nolint`.

Each `message` states the ban in one sentence. Each `note` maps the reason for the comment to its fix: rename or extract (what it does), a type (an invariant), a test ("do not change"), the commit message (why), a module split (a section banner), the tracker (a limit to lift later). Avoid `*` in notes, because the renderer reads it as Markdown.

Write valid and invalid cases for every rule, including a comment-like string and a comment inside a macro body. Run `ast-grep test --skip-snapshot-tests` until every rule fails on a real violation. Tune word lists against the real hits: "until" alone flags "until it ends", so narrow it to "until we".

## 4. Sweep

1. Run `ast-grep scan --json=compact` from the repo root and keep the JSON.
2. Delete each hit by byte range, from the end of each file backwards. A Rust doc node's text ends in its newline, so subtract 1 from its end offset first. A Blood doc's range already stops before the newline, so use its end offset as it is. For another grammar, check whether `.text` ends in `\n` before deleting. Drop the line when it becomes blank, and otherwise trim its trailing whitespace.
3. Remove the blank lines this leaves after an opening bracket, before a closing one, or next to another blank line.
4. Run the formatter's check before and after, and fix only the diffs that are new. A formatter on a dirty baseline rewrites code nobody touched.
5. Rescan until clean. Build and test what the environment can run, and name what it cannot.

## 5. Encode what the deleted comments knew

Read the deleted plain comments in the diff (doc lines mostly restate names), and sort each one:

- Already pinned by a test or an error message: nothing to do.
- A magic number with an outside source: a named constant.
- A claim inside a test: the assertion's message.
- An open condition: an item in the tracker.
- An ordering or timing rule with no test: the test, or a tracker item for it.
- A section banner: a module split, reported as open work.

## 6. List the comments that stay

Add one inventory rule per language under `lint/inventory/`, outside `ruleDirs`, with `severity: hint`, matching every allowed comment (Rust: `dir/templates/rust/lint/inventory/kept-comment.yml`). Copy `dir/scripts/changed-comments.sh` to `scripts/`. It intersects the `git diff -U0 base...HEAD` line ranges with each inventory rule's hits.

On pull requests, a CI step writes the list to `$GITHUB_STEP_SUMMARY`, prints a `::notice` per row, and sets a `comments-changed` label, which it removes when the list is empty. The label needs `pull-requests: write`:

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

## 7. Wire it in

1. Add ast-grep and jq to the dev shell or CI image, and a CI step: `ast-grep test --skip-snapshot-tests && ast-grep scan`. A custom grammar such as Blood's also needs its build step before this one, and `--custom-languages allow` on ast-grep 0.50.0 or later (`references/kinds.md`).
2. Replace the repo's comment-policy prose with one line that points to the rules and the script.
3. Open a draft PR that lists the rules, the sweep counts, what was encoded, and what is left open.
