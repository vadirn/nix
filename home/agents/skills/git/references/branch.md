# /git branch

Create a feature branch named `<prefix>/<slug>`, cut from an up-to-date default branch.

```
// Gather state (parallel)
status  = Bash(git status)
branch  = Bash(git rev-parse --abbrev-ref HEAD)
default = Bash(gh repo view --json defaultBranchRef -q .defaultBranchRef.name)   // refused for GraphQL: github-rest.md

// Name
prefix = do("pick feat | fix | chore by the contract test in prefix.md, applied to the branch's planned work as a whole")
slug   = do("kebab-case the intended work in 2-4 words; name the work, not the files")
name   = "<prefix>/<slug>"

// Pick the base
clean = do("true if status shows no uncommitted changes")
Bash(git fetch origin <default>)       // fetch before any base decision so origin/<default> is never stale
if branch == default and clean:
    base = "origin/<default>"          // start even with origin
else if branch != default:
    AskUserQuestion("on <branch>, not <default> — stack the new branch here, or cut from <default>?")
    base = current HEAD, or origin/<default> per the answer
else:                                  // on default with uncommitted changes
    AskUserQuestion("uncommitted changes — commit them on <branch> first, or carry them onto the new branch?")
    if commit first: follow commit.md, base = "origin/<default>"
    else:            base = current HEAD   // checkout -b carries the working tree along

// Confirm
if user supplied explicit branch name: skip
else: AskUserQuestion("create <name> off <base>?")

// Create
if base == "origin/<default>": Bash(git checkout --no-track -b <name> origin/<default>)
else:                          Bash(git checkout -b <name>)
```

## Slug style

- 2-4 lowercase words joined by hyphens, appended to the prefix: `feat/retry-transient-failures`.
- Name the work, not the files touched: `fix/retry-transient-failures`, not `fix/edit-api-client`.
- Add dates, ticket numbers, or author names only when the user asks.

## Base branch

- Default: cut from the updated default branch so the new branch starts even with `origin`. `git fetch origin <default>` followed by `git checkout --no-track -b <name> origin/<default>` branches from the fetched ref without checking out the default branch first.
- Pass `--no-track`. Without it, the new branch tracks `origin/<default>`. Recording that writes `.git/config`, which the sandbox refuses. A tracked `origin/<default>` would also mislead `/git pr`, which pushes with `-u` only when the branch has no upstream.
- When the user is already on a feature branch, ask before choosing. Stacking the new branch on the current one is sometimes intended.

## Uncommitted changes

- `git checkout -b` carries the working tree onto the new branch. Uncommitted work is carried intact. When the tree is dirty, branch from current HEAD rather than `origin/<default>`. The checkout then carries the changes free of a "would be overwritten" conflict.
- Suggest committing on the current branch first only when the user says those changes belong there.

## Rules

- **Confirm the name before creating.** Show `<name>` and the base. Skip only when the user supplied an explicit branch name.
- **Create only.** This subcommand cuts new branches. Switching to an existing branch is a plain `git checkout`.
