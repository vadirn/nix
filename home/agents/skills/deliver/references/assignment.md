# Write an assignment for the delivery worker

Commit the change, fetch the parent branch, then save a file like this and run `deliver assign <file>`:

```json
{
  "checkout": "/path/to/the/worktree",
  "base_branch": "main",
  "work": "CRUX-280",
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

- **`kind`** decides the evidence. A `fix` needs `assertion-red` and `tip` on the same test and input. A `behavior` needs `boundary` and `neighbor`. A `refactor` needs `comparison`, a `visual` needs `render`.
- **`test`** is the full name in the JUnit report. A test in a `describe` block reads `block > test`.
- **`carry`** lists other test files the old source needs, such as a changed helper.
- **`work`** and **`exclusions`** can be left out.

The worker cannot inspect prose, remove guards or run a full verification. It refuses an assignment that asks for those.
