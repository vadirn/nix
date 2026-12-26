# GitHub without `gh pr`

Prefer `gh pr` and `gh repo view` wherever they work. They call GitHub's GraphQL API, and a Claude Code cloud session's proxy refuses it with a 403: `GitHub GraphQL is not available from Claude Code sessions`. Only on that refusal, run the REST call below in place of the command. Any other failure (a hook's refusal, no login, no network) keeps `gh pr`: fix its cause or tell the user.

For a PR URL, go straight to the numbered calls. Use its owner, repository and number for every request, even in a fork. For `https://github.com/upstream/project/pull/42`, `<repo>` is `upstream/project` and `<n>` is `42`. For checks, read `<head sha>` from that PR's `.head.sha`.

Without a URL, take `<repo>` from `git remote get-url origin` (the final `owner/name` without `.git`). For a branch lookup, `<owner>` owns the head branch, which may live in a fork.

In the shell running the call, set `branch` to the branch being looked up or opened and `base` to the target from `pr.md`. Read the current branch with `branch=$(git branch --show-current)`. Shell-quote any literal values and keep the quoted expansions below so names like `feat/a&b` pass intact.

| Command                                   | REST call |
| ----------------------------------------- | --------- |
| `gh repo view --json defaultBranchRef`    | `gh api repos/<repo> -q .default_branch` |
| `gh pr list --head <branch> --state open` | `gh api -X GET repos/<repo>/pulls -f state=open -f head="<owner>:$branch" -q '.[0].number // empty'` |
| `gh pr view` (this branch's latest PR)    | `gh api -X GET repos/<repo>/pulls -f state=all -f head="<owner>:$branch" -q '.[0].html_url // empty'` |
| `gh pr view <n>`                          | `gh api repos/<repo>/pulls/<n>` |
| `gh pr view <n> --json commits`           | `gh api --paginate repos/<repo>/pulls/<n>/commits` |
| `gh pr view <n> --comments`               | `gh api --paginate` on `repos/<repo>/issues/<n>/comments`, `repos/<repo>/pulls/<n>/comments` and `repos/<repo>/pulls/<n>/reviews` |
| `gh pr diff <n>`                          | `gh api -H "Accept: application/vnd.github.diff" repos/<repo>/pulls/<n>` |
| `gh pr checks <n>`                        | `gh api --paginate repos/<repo>/commits/<head sha>/check-runs --template '{{range .check_runs}}{{.name}} {{.status}} {{.conclusion}} {{.html_url}}{{"\n"}}{{end}}'` |
| `gh pr create --draft`                    | `gh api repos/<repo>/pulls -f title="<title>" -f head="$branch" -f base="$base" -F body=@"<artifact_dir>/pr.md" -F draft=true -q .html_url` |
| `gh pr edit <n>`                          | `gh api -X PATCH repos/<repo>/pulls/<n> -f title="<title>" -F body=@"<artifact_dir>/pr.md" -q .html_url` |

- **Snapshots.** Save `gh api repos/<repo>/pulls/<n>` as `before.json`. The composer reads that answer as it stands, and its `check` makes the same switch to REST by itself.
- **Readback of an assigned draft.** The host matches `gh pr view` field names. Build them with `gh api repos/<repo>/pulls/<n> -q '{url: .html_url, number, state: (.state | ascii_upcase), isDraft: .draft, baseRefName: .base.ref, baseRefOid: .base.sha, headRefName: .head.ref, headRefOid: .head.sha, title, body}'`.
- **Fields that differ.** `state` is `closed` for a merged PR, so read `.merged`. Older CI systems report through `repos/<repo>/commits/<head sha>/status` instead of check runs.
- **No REST form:** marking a draft ready, and `gh stack link`. Leave each to the user and say so. A stacked PR still gets its base from `base=`.
- **The message hook still applies.** Where it is installed, it reads the create and edit calls too, so pass the title as literal text and the body with it. A cloud session has no hook: check the title and the body against `pr.md` yourself before the call.

## Review decisions

GitHub [lists reviews in chronological order](https://docs.github.com/en/rest/pulls/reviews#list-reviews-for-a-pull-request). Keep each reviewer's last undismissed approval or request for changes across all pages. A later `COMMENTED` or `PENDING` review leaves that decision in place. Group by user ID across login changes. When GitHub omits the user, keep that review separate and report its author as unknown.

```bash
set -o pipefail
gh api --paginate --slurp repos/<repo>/pulls/<n>/reviews |
  jq '[.[][] | select(.state == "APPROVED" or .state == "CHANGES_REQUESTED")]
      | group_by(.user.id // .user.login // [.id])
      | map(last | {reviewer: .user.login, state})'
```

Report those decisions only if the call succeeds. REST omits `reviewDecision`. Report the overall decision as unavailable when you cannot verify the [repository's review requirements](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/reviewing-changes-in-pull-requests/about-pull-request-reviews) and which reviews count.
