---
inclusion: always
---

# Tech

- Language: Python 3.12 for the pipeline. Property-based tests use Hypothesis.
- Parsing before prompting: tree-sitter grammars for each organ's languages (Python, PHP, Java, JavaScript, Ruby). The model reads parsed structure plus source excerpts, never a whole repo dump.
- Orchestration: LangGraph. Drain fans out one `Send` per organ into an organ subgraph (inventory, assess, write) and reduces the summaries. The Judge graph runs draft, critic (at most three rounds) and a human `interrupt()`, checkpointed to SQLite so a person can approve later from another process. Graph edges are code; no model routes work.
- Agents: one assessor per organ, the Judge and a critic. Each runs one bounded tool loop (`agent.run_agent`): every tool input is schema-checked, every tool is read-only, and a budget of turns, seconds and output tokens ends the loop.
- Models: configurable through `llm.py`. Claude through the Anthropic API (default `claude-opus-5-5`, server-side refusal fallback on) or through Amazon Bedrock, or the Kiro CLI in headless mode on the person's own Kiro sign-in (`KiroModel`). Tests use a scripted model and never call a network.
- Trust comes from code, not from the model: every claim's file, line range and quote are re-checked at the pinned commit, confidence is computed from the kind of file cited, and the plan is checked rule by rule before a person sees it.
- MCP: Kodoku serves dossiers and plans through a read-only MCP server (MCP Python SDK v2, spec 2026-07-28), with tool annotations, an audit log and tool descriptions pinned by hash in `mcp_tools.lock.json`.
- Raise and Burn: three agents per target (contract, tests from the spec only, implementation). Tests run in a separate process with a stripped environment; a target passes only if its tests pass, fail against a null implementation, and kill enough mutants. Only locked (hashed) targets are served.
- Fuse: one MCP gateway with on-demand tools (find, describe, call), namespaced per target, confirmation through MCP elicitation, audit log without argument values.
- Dossiers and plans are JSON validated against schemas in `src/kodoku/schemas/`, with a Markdown rendering for people.
- Organs are pinned to an exact commit SHA. Analysis never runs code from an organ outside a container.
- Dependency facts come from the organ's lockfiles and manifests, checked with OSV-Scanner.
