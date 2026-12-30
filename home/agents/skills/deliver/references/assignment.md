# Write an assignment for the delivery worker

Commit the change, fetch the parent branch, then save a file like this and run `deliver assign <file>`:

```json
{
  "checkout": "/path/to/the/worktree",
  "base_branch": "main",
  "work": "CRUX-280",
  "lessons": {
    "surprise": "The renderer already escapes inline HTML in paragraphs.",
    "discarded": "Changing the renderer would exceed the test-only scope.",
    "assumption": "A passing paragraph test alone does not cover nested blocks."
  },
  "conditions": [
    { "text": "Raw HTML in a list item comes out as text", "kind": "behavior" }
  ],
  "exclusions": ["the sanitizer's rules"],
  "tests": [
    {
      "check": "tests",
      "file": "test/markdown.test.ts",
      "proofs": [
        {
          "condition": "Raw HTML in a list item comes out as text",
          "method": "boundary",
          "test": "raw html in a list item is escaped",
          "input": "- <b>x</b>"
        }
      ]
    }
  ],
  "draft": {
    "title": "fix: escape raw html inside list items",
    "description": "The filled PR template.",
    "parts": [
      {
        "title": "Cover nested html",
        "text": "Why this part exists.",
        "files": ["test/markdown.test.ts"],
        "check": "Is a nested list covered?"
      }
    ]
  }
}
```

- **`lessons`** records what surprised you, which approach you discarded and why, and which assumption changed. Use one factual line each, up to 600 characters. Say “None” where appropriate. Omit secrets, chat excerpts and private personal details. The worker saves these locally and sends them to Codex for design advice after the independent review.
- **`kind`** decides the evidence. A `fix` needs `assertion-red` and `tip` on the same test and input. A `behavior` needs `boundary` and `neighbor`. A `refactor` needs `comparison`. The worker alone adds `visual` conditions and produces `render` evidence.
- **`test`** is the full name in the JUnit report. A test in a `describe` block reads `block > test`.
- **`carry`** lists other test files the old source needs, such as a changed helper.
- **`work`** selects any required visual check. Include the work reference whenever you have one. **`exclusions`** can be left out.

For Crux quotation styling, set `"work": "CRUX-36"`. Use `"conditions": []` and `"tests": []` when the visual change is the whole assignment. Include the usual conditions and tests for any other agreed behavior. The worker checks types and adds four observations of its own. It looks for a visible line and indented quotation in the item body and a log entry, each in light and dark mode. Leave the browser command, measurements and screenshots to the worker.

For a different visual change, stop before assignment and report which render is missing. A passing unit test cannot establish a visual result.

The worker cannot inspect prose, remove guards or run a full verification. It refuses an assignment that asks for those.
