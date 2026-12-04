---
inclusion: always
---

# Product

Kodoku fuses several dead open-source projects from one field into one living, maintained app with AI on top.

- The unit of input is a **jar**: a list of dead repos from the same field. The first jar is crisis response (see `jar/crisis.yaml`); any field works, and nothing about one jar carries into another.
- The unit of output is **one app**, not one revived repo per input.
- The revived parts are **linked**: what one part hands on, another takes in (in a crisis jar a message becomes a report; in a code-review jar an uploaded patch becomes a review request). Every part joins one body unless the plan says why it stands alone.
- Pipeline: Drain → Judge → Raise → Burn → Fuse → Live → Heartbeat.
- A human approves the fusion plan before anything is raised.

## Rules for every agent

- Drain rules and behavior into specs. Never copy code from an organ into Kodoku.
- Every extracted rule cites its source (repo, commit, file, line range).
- Mark confidence on every claim: `high` (code and test agree), `medium` (code only), `low` (docs or inference only).
- When the evidence does not settle a question, record it as an open question. Do not guess.
- Every decision gets a reason and the evidence behind it.
- Use plain words in anything the app's users or a judge will read.
