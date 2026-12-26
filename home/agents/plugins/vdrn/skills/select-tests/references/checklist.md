# Edge-case checklist

The recommend step walks this list over each function in scope. A case becomes a risk when the function's code can reach it: a branch, a parameter type, or a state the function reads makes it possible. Name each risk in the list's terms, so a survivor in the validate step can name its missing case the same way.

## Cases

| Case         | Reach it when the function…                  | Typical inputs |
| ------------ | -------------------------------------------- | -------------- |
| Empty        | takes a collection, string or stream         | `[]`, `""`, an empty iterator |
| One and many | loops or aggregates                          | one item, two items, many |
| Boundary     | compares, indexes, slices or limits          | min − 1, min, min + 1, max − 1, max, max + 1 |
| Absent       | takes an optional, nullable or partial value | `null`, `undefined`, `None`, a missing key |
| Malformed    | parses or validates                          | wrong type, truncated, extra fields |
| Duplicate    | dedupes, keys or merges                      | the same item twice, equal keys |
| Order        | sorts, merges, or depends on input order     | sorted, reversed, shuffled |
| Text         | handles strings from users or files          | multibyte, combining marks, whitespace only |
| Number       | does arithmetic                              | 0, negative, overflow, NaN, float precision |
| Time         | reads clocks or dates                        | time zones, DST shift, leap day, epoch |
| Error path   | returns an error, throws, or retries         | each `Err` or `throw` it can produce |
| State        | reads or writes state across calls           | a repeated call, a call out of order, an idempotence check |
| Concurrency  | shares state across tasks or awaits          | interleaved calls, a cancellation mid-way |
| Resource     | allocates, opens or waits                    | an exhausted limit, a timeout, a closed handle |

## Add-ons

Every risk gets a baseline example test. Check each add-on on its own trigger, independently of the others: a risk may take none, one or several.

| Add-on                     | Trigger                                                                                        | TypeScript/JavaScript                             | Rust |
| -------------------------- | ---------------------------------------------------------------------------------------------- | ------------------------------------------------- | ---- |
| Property test              | a rule that must hold across a whole input class (an invariant, a round trip, an ordering law) | fast-check `fc.property`                          | proptest |
| Fuzzing                    | input from outside the trust boundary: network, files, users                                   | fast-check over broad arbitraries                 | cargo-fuzz |
| Model-based test           | behavior depends on call order or on state across calls                                        | fast-check `fc.commands` with `fc.modelRun`       | proptest-state-machine |
| Boundary table             | a limit, index or comparison with an off-by-one edge                                           | parameterized examples at the six boundary inputs | the same, as a table-driven test |
| Formal or exhaustive check | a catastrophic failure (data loss, money, security) whose spec is small and stable             | exhaustive enumeration of the small domain        | Kani proof harness |

Use the library the repo already has for an add-on before the one this table names. A formal check fits only a small, stable spec: when the spec changes often, the proof's upkeep exceeds its worth, so take a property test instead and say why.
