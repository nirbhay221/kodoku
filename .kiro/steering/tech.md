---
inclusion: always
---

# Tech

- Language: Python 3.12 for the pipeline. Property-based tests use Hypothesis.
- Parsing before prompting: tree-sitter grammars for each organ's languages (Python, PHP, Java, JavaScript, Ruby). The model reads parsed structure plus source excerpts, never a whole repo dump.
- Agents: one assessor per organ, run in parallel, plus the Judge and a critic. Model provider is configurable.
- Dossiers and plans are JSON validated against schemas in `schemas/`, with a Markdown rendering for people.
- Organs are pinned to an exact commit SHA. Analysis never runs code from an organ outside a container.
- Dependency facts come from the organ's lockfiles and manifests, checked with OSV-Scanner.
