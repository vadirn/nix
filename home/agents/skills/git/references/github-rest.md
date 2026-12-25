# GitHub without `gh pr`

Prefer `gh pr` and `gh repo view` wherever they work. They call GitHub's GraphQL API, and a Claude Code cloud session's proxy refuses it with a 403: `GitHub GraphQL is not available from Claude Code sessions`. Only on that refusal, run the REST call below in place of the command. Any other failure (a hook's refusal, no login, no network) keeps `gh pr`: fix its cause or tell the user.

`<repo>` is `owner/name`, the last two path segments of `git remote get-url origin` without `.git`. `<owner>` is its first half.

| Command                                   | REST call |
| ----------------------------------------- | --------- |
| `gh repo view --json defaultBranchRef`    | `gh api repos/<repo> -q .default_branch` |
| `gh pr list --head <branch> --state open` | `gh api -X GET repos/<repo>/pulls -f state=open -f head='<owner>:<branch>' -q '.[0].number // empty'` |
| `gh pr view` (this branch's latest PR)    | `gh api -X GET repos/<repo>/pulls -f state=all -f head='<owner>:<branch>' -q '.[0].html_url // empty'` |
| `gh pr view <n>`                          | `gh api repos/<repo>/pulls/<n>` |
| `gh pr view <n> --json commits`           | `gh api --paginate repos/<repo>/pulls/<n>/commits` |
| `gh pr view <n> --comments`               | `gh api --paginate` on `repos/<repo>/issues/<n>/comments`, `repos/<repo>/pulls/<n>/comments` and `repos/<repo>/pulls/<n>/reviews` |
| `gh pr diff <n>`                          | `gh api -H "Accept: application/vnd.github.diff" repos/<repo>/pulls/<n>` |
| `gh pr checks <n>`                        | `gh api --paginate repos/<repo>/commits/<head sha>/check-runs --template '{{range .check_runs}}{{.name}} {{.status}} {{.conclusion}} {{.html_url}}{{"\n"}}{{end}}'` |
| `gh pr create --draft`                    | `gh api repos/<repo>/pulls -f title="<title>" -f head=<branch> -f base=<base> -F body=@<artifact_dir>/pr.md -F draft=true -q .html_url` |
| `gh pr edit <n>`                          | `gh api -X PATCH repos/<repo>/pulls/<n> -f title="<title>" -F body=@<artifact_dir>/pr.md -q .html_url` |

- **Fields that differ:** `state` is `closed` for a merged PR, so read `.merged`. The review decision has no field: read the newest review of each reviewer from `/reviews`. Older CI systems report through `repos/<repo>/commits/<head sha>/status` instead of check runs.
- **No REST form:** marking a draft ready, and `gh stack link`. Leave each to the user and say so. A stacked PR still gets its base from `base=`.
- **The message hook still applies.** Where it is installed, it reads the create and edit calls too, so pass the title as literal text and the body with it. A cloud session has no hook: check the title and the body against `pr.md` yourself before the call.
