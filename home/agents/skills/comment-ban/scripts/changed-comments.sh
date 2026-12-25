#!/usr/bin/env bash
set -euo pipefail

base=${1:-origin/main}
inventory=${2:-lint/inventory}

ranges=$(git diff -U0 --no-color "$base"...HEAD | awk '
  /^\+\+\+ / { file = ($2 == "/dev/null") ? "" : substr($2, 3) }
  /^@@ / && file != "" {
    split(substr($3, 2), span, ",")
    count = (span[2] == "") ? 1 : span[2]
    if (count > 0) print file "\t" span[1] "\t" span[1] + count - 1
  }')
test -n "$ranges" || exit 0

files=()
while IFS= read -r f; do files+=("$f"); done < <(cut -f1 <<<"$ranges" | sort -u)
read -ra scan_args <<<"${AST_GREP_SCAN_ARGS:-}"

for rule in "$inventory"/*.yml; do
  ast-grep scan ${scan_args[@]+"${scan_args[@]}"} -r "$rule" --json=stream "${files[@]}"
done |
  jq -r '
    .range as $r
    | (if $r.end.column == 0 and $r.end.line > $r.start.line then $r.end.line else $r.end.line + 1 end) as $last
    | [.file, $r.start.line + 1, $last, (.text | split("\n")[0])] | @tsv' |
  RANGES=$ranges awk -F'\t' '
    BEGIN {
      n = split(ENVIRON["RANGES"], rows, "\n")
      for (i = 1; i <= n; i++) { split(rows[i], f, "\t"); file[i] = f[1]; lo[i] = f[2]; hi[i] = f[3] }
    }
    {
      for (i = 1; i <= n; i++) if ($1 == file[i] && $2 <= hi[i] && $3 >= lo[i]) { print $1 ":" $2 ": " $4; next }
    }' | sort -u | sort -t: -k1,1 -k2,2n
