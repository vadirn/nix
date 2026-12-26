# Rust

rust-analyzer maps diff lines to functions and finds their callers. cargo-mutants runs once, filtered by a `--re` regex on the file path and function name of each changed function and caller.

Flags and the `mutants.out` layout below were checked against the cargo-mutants book on 2026-12-01. The book says the layout may change between versions, so re-check it after upgrading cargo-mutants.

## Requirements

- `cargo-mutants` (`cargo mutants --version`). When it is missing, stop and name it; the user decides whether to install it.
- `rust-analyzer` on `PATH`, for the LSP tool.

## Scope

1. Call LSP `documentSymbol` on each changed `.rs` file. The innermost function or method whose range holds a hunk is a changed function. Record its file, name, range, and the package that owns the file.
2. Call LSP `incomingCalls` at each changed function's name. Each result's `from` item is a caller. Keep callers inside workspace crates. Drop results under `~/.cargo/registry`, `~/.rustup` or a vendored directory.
3. For a test-only diff, take the production functions the changed tests call (LSP `outgoingCalls`), kept to workspace crates. Test helpers stay out of scope.
4. Calibration must cover the blind spots: `incomingCalls` misses dispatch through `dyn Trait`, calls through a closure value, or calls inside a macro invocation.

## Validate

Mutant packages are the packages owning a changed function or caller. Test packages are those packages plus every workspace member that depends on one of them, directly or transitively. A test that covers a changed line can only live in such a package. Read the dependency graph from `cargo metadata --format-version 1`.

Build one regex per target function from the file path and function name, as `cargo mutants --list` prints them:

```text
^crates/core/src/filter\.rs:[0-9]+(:[0-9]+)?: .*\bevaluate\b
```

A function-level mutant names the function as `Type::name` or `<impl Trait for Type>::name`. An operator-level mutant ends in `in name`. `\bname\b` matches both forms.

Confirm the selection before the run:

```bash
cargo mutants --list --json --package <a> --package <b> --re '<r1>' --re '<r2>'
```

Check that every listed mutant falls inside a target function's range, and that every target function owns at least one mutant. Tighten a regex that selects extras, such as a same-named function in another file. Widen one that misses its function. A target with no mutant goes into the report under Unchecked.

Then run once:

```bash
cargo mutants \
  --package <a> --package <b> \
  --test-package <a>,<b>,<dependents> \
  --re '<r1>' --re '<r2>' \
  --output "$TMPDIR/select-tests/<repo>" \
  -- --no-fail-fast
```

- `--test-package` replaces the default, which tests only the mutated package, so a caller's tests in another crate run against the mutant too.
- `-- --no-fail-fast` goes to `cargo test`, so every test target runs and each mutant's log names every failing test. The cargo-mutants book advises against it for speed: each caught mutant now runs the whole test set instead of stopping at the first failing target. Minimality needs the full list, so pay that cost here.
- Leave `--iterate` and `--in-place` off.

Read the `mutants.out` directory that `--output` places:

- `caught.txt`, `missed.txt`, `timeout.txt` and `unviable.txt` list the mutants by outcome.
- `outcomes.json` names each mutant's log file under `logs/`.
- Each log holds the mutation's diff and the `cargo test` output. Its `test <path> ... FAILED` lines name the tests that killed the mutant. Under `--test-tool=nextest`, read nextest's `FAIL` lines instead, and give nextest `--no-fail-fast` too.
- For the score, `caught` counts as killed and `missed` as survived. Uncovered code also shows as `missed`, since cargo-mutants reports no coverage. `unviable` mutants leave the count.

## Audit

```bash
cargo mutants --package <p> --file '<module path>' --iterate --output "$TMPDIR/select-tests/<repo>/audit"
```

`--iterate` skips mutants caught or unviable in the last run under the same output directory.

## Full-module run (calibration)

The module is the package that owns each changed file, mutated whole: the Validate command with `--package` for each owning package in place of `--re`. Calibration reads outcomes only, so drop `-- --no-fail-fast`.
