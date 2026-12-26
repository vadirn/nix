# TypeScript and JavaScript

Stryker mutates line ranges, `perTest` coverage picks the tests, fast-check carries the add-ons, and the TypeScript language server maps lines to functions.

Flags and report fields below were checked against the StrykerJS configuration and vitest-runner docs and the mutation-testing report schema on 2026-12-01; re-check them after a Stryker major release.

## Requirements

- `@stryker-mutator/core` and the runner plugin for the repo's test runner, as dev dependencies. When either is missing, stop and name the packages; the user decides whether to add them.
- A runner plugin that reports per-test coverage: jest, mocha, jasmine or karma, or vitest, which always runs `perTest` and ignores `coverageAnalysis`. The `command` runner cannot report it, so `perTest` and minimality are out of reach: stop and say so.
- `typescript-language-server` on `PATH`, for the LSP tool.
- Run Stryker through the repo's package manager: `npx`, `pnpm exec`, `yarn` or `bunx`.

## Scope

1. For each production hunk, keep its new-side lines as a range `file:start-end`. Stryker mutates by line, so a changed function contributes its changed lines, not its whole body.
2. Call LSP `documentSymbol` on each changed file. The innermost function or method symbol whose range holds a hunk is a changed function. A hunk outside every function, such as top-level code, still keeps its range; Stryker treats its mutants as static and runs every test against them.
3. Call LSP `incomingCalls` at each changed function's name. Each result's `from.range` is a caller's whole body: add it as `file:start-end`. Drop results outside the workspace, such as `node_modules`.
4. For a test-only diff, take the production functions the changed tests call (LSP `outgoingCalls`), each as its whole range. Test helpers stay out of scope.
5. Merge overlapping ranges per file.

## Validate

```bash
npx stryker run \
  --mutate "src/a.ts:10-42,src/b.ts:5-9" \
  --coverageAnalysis perTest \
  --disableBail \
  --force \
  --reporters json,clear-text \
  --jsonReporter.fileName "$TMPDIR/select-tests/<repo>/stryker.json"
```

- `--mutate` replaces the config's `mutate` list. Give each range, and each glob, its own comma-separated entry.
- `perTest` runs only the tests that cover each mutant, so every test covering the changed lines runs. It needs tests that pass alone and in any order.
- `--disableBail` reports every failing test per mutant. Without it, `killedBy` names one test, and minimality reads a needed test as redundant.
- `--force` runs every mutant even when the config turns `incremental` on.
- When `@stryker-mutator/typescript-checker` is installed, add `--checkers typescript`. It marks mutants that fail type-checking as compile errors. Without it they can survive and ask for an edge case outside what any typed caller can pass.

Read the JSON report:

- `files[<path>].mutants[]` holds `id`, `location`, `status` (`Killed`, `Survived`, `NoCoverage`, `Timeout`, `CompileError`, `RuntimeError`, `Ignored`) and `killedBy`, a list of test ids.
- `testFiles[<path>].tests[]` maps each test id to its name.
- Each test's killed set is the mutants whose `killedBy` holds its id.
- Check that each range in `--mutate` owns at least one mutant. A range with none, such as a comment-only hunk, goes into the report under Unchecked.

## Audit

```bash
npx stryker run --mutate "<module glob>" --coverageAnalysis perTest --disableBail --incremental \
  --reporters json,clear-text --jsonReporter.fileName "$TMPDIR/select-tests/<repo>/audit.json"
```

The incremental file defaults to `reports/stryker-incremental.json`.

## Full-module run (calibration)

The module is the package that owns each changed file (its nearest `package.json`), mutated whole: the Validate command run from that package, with `--mutate` left to the package's config or Stryker's default production globs. Calibration reads statuses only, so drop `--disableBail`.
