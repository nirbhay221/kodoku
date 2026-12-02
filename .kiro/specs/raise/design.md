# Raise, Burn, Fuse, Live, Heartbeat: design

## Flow

```
approved plan (hash checked)
     ▼  one LangGraph Send per target
 contract writer ──► code checks (rules covered, schemas, confirmation, baseline gaps)
     ▼
 test writer (rules + contract only) ──► static checks + null implementation must fail
     ▼
 implementer (sees tests, cannot edit them) ──► static checks + tests must pass
     ▼
 Burn: tests, vacuity, mutation score ──► low score: test writer strengthens once
     ▼
 raised.json lock (contract, code, tests hashes)
     ▼
 link check per plan link: both ends locked, fields fit, generated records really handed over (links.json)
     ▼
 gateway: locked targets only, find_tools / describe_tool / call_tool / app_status,
          checked links only, list_links / pass_link
     ▼
 Live assistant (MCP client)        Kiro (MCP client, .kiro/settings/mcp.json)
     ▼
 heartbeat: locks, spec tests, MCP version, OSV scan
```

## Choices and why
- **Three agents, three views.** Tests written from code track the code (arXiv 2603.23443), so the test writer never sees the implementation. Spec-driven property tests follow arXiv 2611.15920.
- **Null implementation gate.** A rule whose tests all pass when every tool raises `NotImplementedError` has proved nothing. Checked before any implementation exists.
- **Mutation gate.** Comparisons flipped, `and`/`or` swapped, `not` removed, numbers shifted by one; mutants spread evenly over the sites and run in parallel. TDD-Agent (arXiv 2608.16742) scores tests the same way.
- **Static checks are a guard, not a sandbox.** The real boundary is the separate process with a stripped environment. Only locked code is ever loaded by the gateway.
- **On-demand tools.** MCP leaves name collisions to the aggregator, and many look-alike tools hurt tool choice, so the gateway exposes four meta-tools and namespaces `<target>__<tool>`.
- **Confirmation through elicitation.** MCP 2026-07-28 returns an `InputRequiredResult`; the client asks the person and retries. A client without elicitation gets an error and nothing changes.
- **Links have a fixed shape, and are proved by handing records over.** The from end returns `records`, the to end takes a `record`, both in shared-model field names, so any two targets can plug together without either knowing the other. A link is served only after records generated from the from end's own output schema were handed to the to end in a scratch store through the isolated worker, with none that do not fit and none that crash it. A person's yes covers exactly the records they were shown: the confirmation's request state carries a hash of them.
- **Kiro as the model.** `KiroModel` runs `kiro-cli chat --no-interactive` per turn with an agent that has no tools, in an empty folder, without secrets in its environment, so Kiro reasons while Kodoku's own tools and code checks do the rest.
- **Pinned CI.** Actions are pinned to commit SHAs looked up from each repo's latest release; Renovate's `helpers:pinGitHubActionDigests` keeps them current with a 7 day minimum release age.
