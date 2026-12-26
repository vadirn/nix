# PR module diagrams

Use a module diagram when following a call across components explains the change. From the git skill directory, run `python3 pr-diagram.py < change.json > change.svg`. The CLI uses the Python standard library and accepts acyclic call graphs. Review the SVG locally. Embed a reviewer-accessible copy in the PR when publishing the asset is in scope.

| Element                   | Meaning |
| ------------------------- | ------- |
| Box title                 | One named module, configured component, or external handler. Equal widths carry no meaning. |
| Green `+ ` row            | Behavior added to this module by the PR. |
| Red `- ` row              | Behavior removed. For a replacement, put the old row immediately above the new one. |
| Plain row                 | Existing behavior needed to understand the change. |
| Solid arrow               | Caller waits for callee. Arrowhead points to the callee. |
| Dashed arrow              | Caller dispatches asynchronously. Arrowhead points to the callee. |
| Closely spaced arrowheads | Independent calls enter the same module. Trace each arrow back to its caller. Their proximity expresses neither ordering nor synchronization. |

The title is accessible text. Each module maps to an ordered array of single-line pseudocode. Each call names its source, mode (`wait` or `dispatch`), and target. Draw the call paths at the PR tip. Express removed behavior in its owning module. Use a screenshot for a visible state, a recording for a transition, and omit an optional visual when prose already answers the review question.

```json
{
  "title": "Worker begins waiting for storage",
  "modules": {
    "Worker": ["- dispatch write", "+ await write"],
    "Storage": ["Persist record"]
  },
  "calls": [["Worker", "wait", "Storage"]]
}
```
