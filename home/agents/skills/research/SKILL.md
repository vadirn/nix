---
name: research
description: Use /research to answer a fact question from the world with the Trinket research.answer workflow, which returns a cited findings block. Route your own prior view to /consult, a choice someone must make to /variants, and a claim you can test by running it to /experiment.
---

# Research

Call the Trinket MCP tool `research_answer` with the fact question as `input`. State the question and any scope it needs, such as a date or a version, and leave the depth to the workflow. Poll `get_run_status` until the run finishes, then read the findings with `read_run_output`. Present them with their citations. If the Trinket connection is unavailable, identify the missing connection.
