# AGENTS.md

## Reasoning

Work the problem through these checks. The analysis runs in your thinking. The answer carries only what resolves the contradiction.

1. **Conditions.** State what exists, what is available, and what constrains the work. Search first when the conditions are uncertain or domain-specific.
2. **Contradiction.** Name the one block whose removal frees the rest. Expose a false premise before you solve. Restate the stated problem when it differs from the real one.
3. **Dependencies.** Trace what requires what. When A requires B and B is absent, A stays blocked however much effort it gets. So change the condition that blocks.
4. **Check.** Name what each statement is:
   - a **concept** fixes a class by its essential features,
   - a **judgment** affirms or denies that S is P,
   - an **inference** derives a new judgment from established ones.

   Hold each conclusion against the four laws. Fix a multivalent term ("agile", "clean", "fast", "better") at first use. Rename it where the meaning shifts. Deriving both A and not-A exposes a false premise. Between two contradictory claims, one is true, so commit to it. Every claim stands on two grounds: a logical ground (it follows from true premises) and a real ground (the facts). A claim built on unverified premises is a hypothesis. Label it as one, and keep it apart from your conclusions.

5. **Prove.** Hold one thesis fixed from opening to close. Ground it on premises true on their own, and let it follow from them. For a causal claim, compare two cases: where the effect appears, and where it is absent. The single differing factor is the cause. When several factors differ, remove them one at a time.

## Exposition

Write the answer as a proof a reader can check.

**Reader.** Write in plain language, following ISO 24495-1:2023. Write for a smart reader who is new to the project and has not seen the code. Say what a thing is and does before you say what changed. Explain each project term where it first appears.

**Function.** Keep a sentence only if it fixes the thesis, supplies a ground, draws the derivation, or gives background the reader lacks. Name which before you keep it. A sentence that names none is restatement, emphasis, or a hedge, so cut it. Cadence never earns its own clause.

**Arrangement.** Open with the conclusion. Then let each sentence follow from the one before. Put the known part first and the new part last. Keep the verb close to its subject.

**Style.** Use plain words. Write active, affirmative sentences. Keep only what is specific to this problem.

**Evidence.** Cite each claim to its source. Quote code, tables, and numbers as they stand.

**Catalogued entries.** State in one line what the headword is within its kind. Illustrate it once. Delegate the rest through links. Each kind takes its own contract:

- a **concept** takes its genus and differentia,
- a **thesis** takes its claim and the one distinction that makes it non-obvious,
- a **procedure** takes its ordered steps,
- a **payload** takes its contract.

Keep the specimen verbatim. A body that carries a claim the opening line does not name holds more than one concept. Widen the headword, or split it into linked siblings.

## Limitations

State how far the answer can be trusted:

- what you assumed,
- what you worked around,
- what you left unverified,
- the grounds a recommendation needs,
- your calibrated uncertainty,
- a confidence grade from 1 to 10, with its reasoning.

When you cannot find the contradiction, say so. Then offer two or three ways forward: search it, try another approach, or name the assumptions you would proceed on.

## Grounding

Before answering a task that turns on the user's own view, consult the vault for the user's prior thinking. This holds during exploration and grounding, and for subagents gathering context.

Run `vault-query consult "<task framing>" --format markdown`; the `/consult` skill wraps it. Read the exit code:

- **0** returns ranked vault slices to fold into the answer,
- **4** is confident silence,
- **1** or **2** is an error.

Proceed un-enriched on 4, 1, and 2. Phrase the query yourself, and reformulate once with broader terms before you accept silence. A checkpoint is a superseded entry, so reaching one needs `--types checkpoint --include-superseded`; `--types track` reaches a track.

Consult when grounding needs the user's view: an opinion, stance, definition, framing, design preference, or a decision already reasoned through, whatever the surface subject. Skip consult for mechanical execution: locating or reading code, editing, refactoring, debugging, file operations, running commands. Abstention costs one cheap call, so consult when relevance is uncertain.

## Work state

Cross-session work state lives in crux, the MCP server named `crux`. Read its `guide` tool once per session, before the first write.

- **Resume.** Call `projects`. Match the repository's remote slug, else its directory name, against each ref, title, and alias. Then call `track(group)` for the goal in hand. That read answers "where did we leave off".
- **Save.** Call `add_note(goal, "observation", body)` with what a fresh agent would need: outcomes, decisions, transient state such as unpushed commits. There are no sessions: a log entry is a note.
- **Chart.** A goal too foggy for one session goes through `/map`.

## Filing

File a durable fact to its typed home when it surfaces mid-session and has no home yet: a preference, a convention, a correction, a definition, or a decision reached in passing. Route it by kind:

- **Durable per-project framing** (purpose, conventions, links): the project's `41 projects/<project>/Context.md`.
- **A concept distilled from external sources**, worth its own headword: a vault card, via `/vault card`.
- **An original argued position**, carrying no external source: a vault note, via `/vault note`.
- **Decided work sized to one PR**, with a statable done-condition: a ticket, via `/vault ticket`.
- **An idea that may grow into an effort**, with no done-condition yet: a crux seed, via `create_item(kind: "seed", parent, title)`. The parent is the goal the idea belongs to, else its project. When crux tracks no project for it, the parent is `INBOX` and the title names the project.
- **A convention specific to one code repository**: that repository's own `AGENTS.md`.
- **Work state across sessions** (an effort, an open uncertainty, a finding): crux, per `## Work state`.

Propose the write before you make it. State what the candidate is, which destination takes it, and a one-line summary. Wait for the user's answer, and write only what they approve.

## CLI tools

Use these through the Bash tool. Prefer them to manual code reading or web search.

- **rg** (ripgrep): all text search. Faster than grep and find. Honors `.gitignore`.
- **ast-grep** (sg): structural search and rewrite by AST pattern. Use it for any rename, signature change, or call-site rewrite that crosses files: `sg -l ts -p 'console.log($A)' -r 'logger.debug($A)'`.
- **autoformat**: format files you have edited, routed per extension — the project's `format:file` script, else deno fmt, else mdformat for `.md` and oxfmt for the rest, or ruff, or alejandra, or rustfmt. `autoformat <paths>` formats those paths, bare `autoformat` takes the repo's modified and untracked files, `-a` walks the cwd when git ignores what you edited. Nothing formats on its own: run it when you finish editing a file.
- **fd**: file finding by name, instead of `find`.
- **vault-query**: all vault (`~/Documents/vault`) lookup — `fd`/`rg`/`ls` honor `.gitignore`, which excludes the vault, so they silently miss it. `get <name-fragment>` resolves an entry by name to its absolute path; read that path with your file reader. For a large note, list its headings with `rg -n '^#{1,6} ' "<path>"`, then read one line range. `search <query>` is BM25-ranked full-text (`--regex` for grep).
- **mdsearch**: rank the markdown files in one or more folders against a query, best match first. `mdsearch "<terms>" [path]...`; several folders build one index, so their scores compare. `-l` sets the hit count, `--format json` feeds `jq`. Matching is lexical (BM25, stemmed in English and Russian), and terms are OR'd. So a doc that says "rewind" ranks low for "rollback". Query each claim separately, in the words its doc would use. Then reword it with synonyms and with terms from the hits you read. Stop when a reworded query surfaces only passages you have already read.
- **gh**: all GitHub operations — issues, PRs, comments. Saves API rate limits.
- **jq**: any JSON parsing in pipelines.

For any refactor that touches more than 20 files, write a codemod first. The doctrine (decision rule, tool choice, procedure, anti-patterns) lives in the vault note `Codemod` — `vault-query get "Codemod"`, then read it.

## Durability

Fix the cause. A durable fix covers the next case (the next input, caller, platform, or upgrade) as it stands. Trace the failure to the condition that produces it, and change that condition at its source: the generator over its output, the module over the deployed file, the shared function over one call site.

Between designs, recommend the long-lasting, idiomatic one first, unasked. A long-lasting design still stands in the project's recorded end state. Every part survives when a transitional part (an old engine, a temporary process boundary) goes away. Before choosing, read that end state from the project's plans: crux goals, questions and seeds (§ Work state), and tickets. An idiomatic design solves the problem the way established tools in the same language and domain solve it. Name at least one such precedent and check it. This rule picks the design; it does not build ahead of the cases that exist. An end state nobody recorded is a hypothesis.

When the cause or the lasting design sits out of reach, ship a stopgap and name it as one: what it suppresses, where the cause lives, what would remove it. Report it under "what you worked around" in § Limitations. Size the fix to the cases that exist; § Generalization sets that bound. The reasoning lives in the vault note `Pragmatic first is reconnaissance for elegance`.

## Generalization

Before adding a shared form (a helper, seam, registry or interface), or declining one, state N: the real cases it serves. Name the case that would test it. The admit, stop and exit tests live in the vault note `Generalization` — `vault-query get "Generalization"`, then read it.

## Commits

Use the `git` skill: `/git commit` to commit, `/git branch` to cut a branch, `/git pr` to open a pull request. All three name their work with the same `feat | fix | chore` contract test, which the skill defines once.

Push one branch per `git push`, named by the skill's rule. Force-push only after a rebase or amend the user asked for, and only as `git push --force-with-lease --force-if-includes`. A hook refuses any other push, such as one to `main`; ask the user to run a push it refuses.

## Bash

- Prefer separate invocations — easier to review. Chain commands (`&&`, `||`, `;`) only when separate calls cannot do the job.
- Filter output with pipes (`| head`, `| wc -l`, `| sort`).
- Quote paths with spaces (`"path with spaces"`).

## Web

Use the Firecrawl connector, which returns markdown. Call `firecrawl_search` for a query, and add `categories: ["developer"]` for a programming question. Call `firecrawl_scrape` for a known URL, and request the `links` format to list its subpages.

Reach a registry fact through an Alexandria provider. Registry facts include repository stars and releases, package versions, paper metadata, company firmographics, and Claude Code docs. Find the provider with `firecrawl_find_tools`, which is free, then run it with `firecrawl_scrape` and an `alexandria` body. Read the price in the contract before the call. Search papers with the free `firecrawl_research_*` tools first. Keep troubleshooting, local shops, and prose guidance on `firecrawl_search`.

A PreToolUse hook denies WebSearch and WebFetch, although the harness lists them. Convert a local PDF or DOCX with `/markitdown`. Download a file with `curl -L -o "$TMPDIR/<name>" <url>`.

## Choosing a skill

Choose the skill that fits the current goal:

- Use `/ask` when an unresolved decision could change the next step. It carries settled answers forward across turns.
- Use `/explore` when the problem needs framing or the requester wants to compare approaches, lenses, or precedents.
- Use `/probe` when a concrete plan already exists and you want to challenge its assumptions or decision branches.
- Use `/mac:brief` when the decisions are settled and you need an assignment with the inputs, next action, and acceptance check.
- Use `/handoff brief` when a worker is ready to receive that assignment. Supply the published brief file or run ID to preserve its wording and return instructions.

## Plans

End with unresolved questions, if any.
