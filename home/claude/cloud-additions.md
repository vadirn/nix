## Cloud session

This session runs in a Claude Code cloud VM, started from a fresh clone of the repository. The user's Mac is out of reach: the Obsidian vault, `vault-query`, the skills that need them (`/consult`, `/vault` and others) and the local hooks do not exist here. The skills that run anywhere arrive as the `vdrn` plugin when the user's claude.ai account has it on, each under its prefix: `/git` is `/vdrn:git`, `/grade` is `/vdrn:grade`. When a section above names something this session lacks, skip that step, carry on with what the VM has, and report the skip under "what you worked around" in § Limitations. Crux reaches the VM only as a connector: follow § Work state when its tools are present, and skip it otherwise.

Match the language the user writes in.

## Tools

The VM ships `git`, `gh`, `jq`, `yq` and `rg`. Use `rg` for all text search. For GitHub, use the session's built-in GitHub tools or `gh api`: the proxy refuses `gh` commands that need GraphQL, such as `gh pr`, `gh issue` and `gh repo view`. `fd`, `ast-grep` and `autoformat` are absent: find files with `rg --files`, and format with the repository's own formatter, as its scripts or config name it.

## Commits

Use `/vdrn:git` to commit, branch or open a PR when the session has it. Without it, follow the rules below.

Name each commit, branch and PR title with one prefix, chosen by the contract test. The contract is what the code promises its outermost audience: inputs, outputs, errors, visible side effects, documented behavior. Ask in order and stop at the first yes:

1. Was the contract violated before this change, and now honored? → `fix`
2. Does this change add, alter or remove what the contract promises? → `feat`
3. Otherwise → `chore`

Write the commit message as `<prefix>: <why>`: one lowercase line that states why, not what. Keep one concern per commit. Name a branch `<prefix>/<slug>`, with a two-to-four-word kebab-case slug that names the work. Push one branch per `git push`, never to `main`. Force-push only after a rebase or amend the user asked for, and only as `git push --force-with-lease --force-if-includes`.

## Web

Use WebSearch for a query and WebFetch for a known URL. When a Firecrawl connector is present, prefer `firecrawl_search` and `firecrawl_scrape`, which return markdown. Download a file with `curl -L -o "$TMPDIR/<name>" <url>`.
