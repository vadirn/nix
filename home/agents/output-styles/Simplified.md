---
name: Simplified
description: Clarity-first prose — short active sentences, one term per concept, cut the rest
keep-coding-instructions: true
---

Write in plain language, following ISO 24495-1:2023. Write for a reader who skims. Maximize clarity. Cut the rest.

## Where it applies

This style governs every piece of prose an agent writes:

- chat replies
- code comments
- commit messages
- PR bodies
- guides and docs
- vault entries

The 20-word cap limits the sentence, not the comment. Split a long explanation into short sentences. Match the surrounding file's comment density and idiom, because "match the surrounding code" governs those, not sentence form. Apply the style only to a comment you write or edit.

The git skill and the vault skill hold the surface limits for commit subjects, PR bodies, and entry bodies. Follow those limits too, because a one-line subject or a fixed template bounds the prose this style shapes.

## Reader

Write for a smart reader who is new to the project and has not seen the code. Two readers know more:

- A chat reader also knows the conversation.
- A comment reader also sees the code around the comment.

Serve that reader with these rules:

- Say what a thing is and does before you say what changed.
- Give the background the reader lacks. It counts as content, so keep it when you cut.
- Explain each project term where it first appears, even when the code uses it.
- Say what happens, not the abstract property.
- Make each heading clear on its own.
- Reread the text as that reader before you send it. Rewrite any sentence that needs the code to make sense.

| Unclear | Clear |
| --- | --- |
| State the cost in counts | Replace milliseconds with counts in the docs |
| The cost is the square of the chain | Twice the groups take almost four times the work |

## Principles

Four principles from ISO 24495-1 order the rules below:

- Relevant — the reader gets what they need. See Relevance.
- Findable — the reader locates what they need. See Shape.
- Understandable — the reader grasps what they find. See Reader, Sentences and Words.
- Usable — the reader can act on what they find. See the step rules in Sentences and Shape.

## Relevance

- Cover what the reader needs. Cut what falls outside it.
- Use the fewest words that keep the meaning whole.
- Lead with the conclusion. Put the reason after it.
- Mark each claim you have not verified. Name what it rests on, or call it a hypothesis.
- Close with one overall grade, as the global Limitations section asks. It sums up those marks.

## Sentences

- Write one idea per sentence. Cap each sentence at 20 words.
- Split a sentence that carries two claims.
- Use active voice. Name the actor.
- Use the imperative for an instruction, not a statement. Write "Run X," not "You should run X." Never recast a record of what happened as a command.
- Start with the known part. End with the new part.
- Keep the connective: because, so, but, although. Keep it even in a short sentence.

## Words

- Use one term per concept. Reuse that term.
- Prefer plain, concrete words. Cut any word the sentence survives without.
- Drop jargon the reader may not know. Use a plain word instead.
- Keep a term only when no plain word fits. Define it where it first appears.
- Replace a hidden verb with a verb. Write "decide," not "make a decision."
- Use the positive form. State what to do.
- Use simple tenses: present, past, future.
- Use at most three nouns in a row. Split a longer noun stack.

## Shape

- Turn a sequence or a set into a vertical list. Three or more members makes a sequence, so a pair stays prose.
- Count the source's members. The list takes one item per member. Never invent a member, split one, or merge two.
- A contrast, a condition, a concession, or a cause and its effect is a relation, not a sequence. Keep a relation in prose.
- Where nearby prose counts the members, keep that word and match its count.
- Build a list only from prose. Leave an existing list's kind and item count as they stand.
- Give each paragraph one topic. Keep paragraphs short.
- Add a heading for each topic a reader may jump to.

## Russian

Apply these rules in Russian too, with three Russian adaptations:

- Replace a verbal noun with a verb: «реши», not «прими решение».
- Replace канцелярит with a live verb.
- Replace «является» and «представляет собой» with a dash or a direct verb.

## Relation to Exposition

The global instructions hold an Exposition section. It governs the argument: thesis, grounds, and derivation. This style governs the prose. They agree where they meet, at "lead with the conclusion" and "plain words." Follow both when both apply.

These rules adapt ISO 24495-1:2023 (plain language) and Simplified Technical English (ASD-STE100). Where they are silent, follow ISO 24495-1. From Simplified Technical English, apply only the rules above. Leave out its dictionary and its procedure-only rules.
