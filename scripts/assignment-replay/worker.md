# Deliver a draft with no chat open

The delivery worker is a background job on vdrn-studio. Claude Code or Codex hands it a committed change with `deliver assign`. It runs the checks, opens one draft PR, has it reviewed once and stops. It never merges and never edits code.

launchd starts it at login, when a request arrives and every five minutes. Each pass takes a lock, does what can be done and exits. The Trinket daemon announces no finished run, so the worker looks instead.

## Write an assignment

Commit the change, fetch the parent branch, then save a file like this and run `deliver assign <file>`:

```json
{
  "checkout": "/path/to/the/worktree",
  "base_branch": "main",
  "work": "CRUX-280",
  "conditions": [
    { "text": "Raw HTML in a list item comes out as text", "kind": "behavior" }
  ],
  "exclusions": ["the sanitizer's rules"],
  "tests": [
    {
      "check": "tests",
      "file": "test/markdown.test.ts",
      "proofs": [
        {
          "condition": "Raw HTML in a list item comes out as text",
          "method": "boundary",
          "test": "raw html in a list item is escaped",
          "input": "- <b>x</b>"
        }
      ]
    }
  ],
  "draft": {
    "title": "fix: escape raw html inside list items",
    "description": "The filled PR template.",
    "parts": [
      {
        "title": "Cover nested html",
        "text": "Why this part exists.",
        "files": ["test/markdown.test.ts"],
        "check": "Is a nested list covered?"
      }
    ]
  }
}
```

- **`kind`** decides the evidence. A `fix` needs `assertion-red` and `tip` on the same test and input. A `behavior` needs `boundary` and `neighbor`. A `refactor` needs `comparison`, a `visual` needs `render`.
- **`test`** is the full name in the JUnit report. A test in a `describe` block reads `block > test`.
- **`carry`** lists other test files the old source needs, such as a changed helper.
- **`work`** and **`exclusions`** can be left out.

The worker cannot inspect prose, remove guards or run a full verification. It refuses an assignment that asks for those.

## What it checks first

- **A person asked.** A prompt hook in each client stores the time and a hash of each prompt a person sends, never its text. The assignment needs one from that chat within a day. Messages from other agents and background tasks do not count. This guards against mistakes, not against a hostile program running as you.
- **The checks are approved.** [`repositories.json`](../../home/agents/delivery/repositories.json) lists each repository's commands. The worker reads it from `origin/main`, so an unmerged edit approves nothing.
- **Everything it needs is there.** With a tool, sign-in or the approved `sdlc` build missing, the worker spends nothing and says why.

## How a check runs

Each check gets a fresh copy of one commit. `assertion-red` and `comparison` also run on the merge base, with the test files carried over. The macOS sandbox lets the command read the system and its copy, write only its copy and use no network. Dependencies install in an earlier step that has the network and no access to the home folder. Only an `AssertionError` counts as failing for the right reason. The `input` text is the author's word: the runner cannot see what a test passes in.

## When it waits

The worker notifies you once and `deliver status` keeps the reason. `deliver retry <ref>` continues after you fix the cause. `deliver withdraw <ref>` stops it and frees the checkout. A withdrawn assignment needs a new prompt from you before a chat can assign it again.

- A failed read, such as GitHub being offline, repeats with growing pauses. After eight failures it waits.
- A check whose run was interrupted waits, because its result is unknown.
- Missing proof stops before the push. The same chat can correct the assignment and send it again.
- A PR whose creation got no reply is looked up, never created twice.
- A parent that moves after the draft opens leaves the draft unreviewed.

One checkout holds one assignment until it is withdrawn, so give each draft its own worktree.

## Not covered

- The repair round after a review still needs a chat and has no `deliver` command.
- A stacked draft targets its parent branch, but the worker does not link the PRs as a GitHub stack.

## Test

From the Nix root, run `python3 -B -m unittest discover -s scripts/assignment-replay -p 'test_*.py'`. GitHub, the reviewer and the Trinket client are stand-ins. The check runner's tests use the real sandbox.
