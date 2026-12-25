# Comment node kinds

Verified with ast-grep 0.42.1 on 2026-12-18. Recheck after an ast-grep upgrade, since a grammar bump can rename a kind.

| Language   | `--lang`                  | Plain comment                                                    | Doc comment                                                                                                                     | Other prose |
| ---------- | ------------------------- | ---------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------- | ----------- |
| Rust       | `rust`                    | `line_comment`, `block_comment`                                  | the same nodes with a `doc_comment` child, plus `outer_doc_comment_marker` (`///`, `/**`) or `inner_doc_comment_marker` (`//!`) | `#[doc = "…"]` is an `attribute_item`; `#[allow]` is an `attribute_item`, `#![allow]` an `inner_attribute_item` |
| TypeScript | `typescript`              | `comment`                                                        | `comment`; tell JSDoc apart by `regex: '^/\*\*'`                                                                                | none |
| TSX        | `tsx`                     | `comment`                                                        | as TypeScript                                                                                                                   | `{/* … */}` in JSX is a `comment` |
| Python     | `python`                  | `comment`                                                        | a docstring is an `expression_statement` holding a `string`, as `nthChild: 1` inside a `block` or `module`                      | a bare string statement elsewhere |
| Go         | `go`                      | `comment`                                                        | `comment`; a doc comment is one that `precedes` a declaration                                                                   | `//go:` directives are `comment` too |
| Swift      | `swift`                   | `comment` (`//`, `///`), `multiline_comment` (`/* */`, `/** */`) | the same nodes; tell docs apart by text, as below                                                                               | none |
| Blood      | `blood`, a custom grammar | `line_comment` (`//`); no block comments                         | `doc_comment` (`///`), a sibling node, not a child; its range ends before the newline                                           | `@inline` is an `attribute` inside the item; `pub`/`priv` is a `visibility` inside the item |

Only Rust's and Blood's grammars mark a doc as a doc. In the other languages the doc-scope and doc-shape rules match on the comment's text and its position.

A doc above a Blood `namespace` or `impl` item counts as private, because neither item carries a `visibility`. The same holds in Rust. Widen `no-private-doc` if the repo keeps those docs.

A `language: typescript` rule scans no `.tsx` file. Write each TypeScript rule twice, once per language, or keep the ban to one of them.

## Dump a tree

`--debug-query=cst` prints the tree of the pattern, not of a file, so pass the sample as the pattern:

```bash
ast-grep run --lang rust -p "$(cat sample.rs)" --debug-query=cst
```

The tree prints first. A sample with more than one top-level node then fails with "Multiple AST nodes are detected", which is harmless here. Keep the sample short, with one of each comment form.

## Count a kind on real files

A kind the grammar lacks matches nothing, so a zero count exposes a wrong guess:

```bash
ast-grep scan --inline-rules '{id: k, language: swift, rule: {kind: multiline_comment}}' --json=compact . | jq length
```

Compare the totals with a text count such as `rg -c '^\s*(//|/\*)'` before trusting the rules.

## A custom grammar

ast-grep ships no Blood grammar. Build the tree-sitter grammar into a library and register it. Verified with Blood's grammar at anomalyco/blood@81871255f78f, tree-sitter 0.26.8 and ast-grep 0.42.1:

1. Fetch the grammar folder (`editors/tree-sitter/` for Blood) at a pinned commit. Read `grammar.js` and any `scanner.c` first: generating runs the JavaScript, and ast-grep loads the compiled C into its own process.
2. Build it from that folder: `nix shell nixpkgs#tree-sitter --command sh -c 'tree-sitter generate && tree-sitter build -o blood.so'`. Blood commits no `parser.c`, so `generate` is required.
3. Put the library at the path `dir/templates/blood/sgconfig.yml` names, `lint/grammars/blood.so`, relative to `sgconfig.yml`. `libraryPath` takes one path. macOS loads a library built there under the `.so` name, so one name can serve every platform (Linux not yet run). Keep the binary out of git (the template's `lint/grammars/.gitignore`), and build it in CI the same way.
4. From ast-grep 0.50.0, a custom grammar loads only with `--custom-languages allow` on `scan`, `test` and `run`. Pass it to `changed-comments.sh` as `AST_GREP_SCAN_ARGS='--custom-languages allow'`. 0.42.1 has no such flag, so check `ast-grep --version` first.

## Swift docs

```yaml
rule:
  any: [{kind: comment}, {kind: multiline_comment}]
  regex: '^(///|/\*\*)'
```

## Python docstrings

```yaml
rule:
  kind: expression_statement
  nthChild: 1
  has: {kind: string}
  inside: {any: [{kind: block}, {kind: module}]}
```

This matches module, class and function docstrings, and skips a string assigned to a name.
