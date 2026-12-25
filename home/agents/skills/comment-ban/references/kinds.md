# Comment node kinds

Verified with ast-grep 0.42.1 on 2026-12-18. Recheck after an ast-grep upgrade, since a grammar bump can rename a kind.

| Language   | `--lang`     | Plain comment                                                    | Doc comment                                                                                                                     | Other prose |
| ---------- | ------------ | ---------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------- | ----------- |
| Rust       | `rust`       | `line_comment`, `block_comment`                                  | the same nodes with a `doc_comment` child, plus `outer_doc_comment_marker` (`///`, `/**`) or `inner_doc_comment_marker` (`//!`) | `#[doc = "…"]` is an `attribute_item`; `#[allow]` is an `attribute_item`, `#![allow]` an `inner_attribute_item` |
| TypeScript | `typescript` | `comment`                                                        | `comment`; tell JSDoc apart by `regex: '^/\*\*'`                                                                                | none |
| TSX        | `tsx`        | `comment`                                                        | as TypeScript                                                                                                                   | `{/* … */}` in JSX is a `comment` |
| Python     | `python`     | `comment`                                                        | a docstring is an `expression_statement` holding a `string`, as `nthChild: 1` inside a `block` or `module`                      | a bare string statement elsewhere |
| Go         | `go`         | `comment`                                                        | `comment`; a doc comment is one that `precedes` a declaration                                                                   | `//go:` directives are `comment` too |
| Swift      | `swift`      | `comment` (`//`, `///`), `multiline_comment` (`/* */`, `/** */`) | the same nodes; tell docs apart by text, as below                                                                               | none |

Only Rust's grammar marks a doc as a doc. In the other languages the doc-scope and doc-shape rules match on the comment's text and its position.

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
