# Kodoku

> Seal the dead in one jar. What crawls out carries all of them.

**Kiroween 2026, Frankenstein category.**

In Japanese folklore, *kodoku* is a curse: poisonous creatures are sealed in a jar until they devour each other, and the one that survives holds the poison of all the rest.

Kodoku does that to dead software. Feed it several abandoned open-source projects from the same field. It drains what each one knew, decides what should be fused, kept or dropped, raises the survivors as new code with today's security, proves the new code with tests written blind, and joins them into one app behind one MCP gateway.

Other tools bring one dead project back. Kodoku makes one living app out of many.

## Results on the first jar

Seven dead crisis-response projects went in. Everything below ran for real through the Kiro CLI under a credit cap (Drain on Claude Haiku 4.5; Judge, Raise, Ask and automate on Claude Sonnet 4.5), not on a scripted model.

| Stage | What happened on the real run |
|---|---|
| **Drain** | 7 projects read at pinned commits without running them. **795 rules** kept, each pointing to the file and lines it came from. **1,496 claims rejected** by code because the cited file, lines or quote did not check out. |
| **Judge** | 38 capabilities, 5 links between parts, 123 decision records, 252 critic objections argued. Person Finder and Sahana Vesuvius **fused** into one person locator. SwiftRiver **dropped** ("a general-purpose content aggregator, not crisis-specific"). Plan approved and hashed. |
| **Raise + Burn** | 3 of 5 targets passed every gate (table below). 2 did not, and are not served. |
| **Fused app** | One MCP gateway serves the 3 raised parts: 65 tools, found on demand. Records about people needed a person's yes before they were written; map layers did not. |
| **Ask** | *"Who is still missing, what are people texting in about, and which map layers show shelters?"* One answer, drawn from all three parts, citing only the 3 tools it called. |
| **Automate** | A background job read the person-search tools, found real gaps (no search by description) and changed nothing: it may only propose. |
| **Heartbeat** | All 3 raised parts re-checked and alive, 0 known vulnerabilities in their dependencies, audit log hash chain intact. |

### Raised parts

Each part was rebuilt by three agents that never see each other's work in full: a contract writer, a test writer that never sees the code, and an implementer that cannot change the tests. Burn then plants 40 bugs (mutants) in the code; the tests must catch at least half, and must fail on code that does nothing.

| Part | Raised from | Tools | Rules | Blind tests | Mutants caught |
|---|---|---|---|---|---|
| crisismap | Google Crisis Map | 19 | 39 | 70 | **27 of 40** |
| person-locator | Person Finder + Sahana Vesuvius | 22 | 34 | 67 | **21 of 40** |
| smssync | SMSSync | 24 | 37 | 58 | **29 of 40** |
| aidr | AIDR | 40 | 71 | 199 | 19 of 40, failed (needs 20) |
| ushahidi-v2 | Ushahidi v2 | 33 | 74 | 90 | 18 of 40 at best over 4 rounds, failed |

The 5 links all pass through Ushahidi (a text becomes a report, a report reaches the map and the person locator), so **no link is served yet**. Kodoku refuses them and shows why, instead of joining parts that did not pass.

## The first jar: crisis response

When the next earthquake hits, the software that helped find people in Haiti, Japan and Nepal is dead. The first jar holds it.

| Organ | What it did in real disasters | License | Status |
|---|---|---|---|
| [Google Person Finder](https://github.com/google/personfinder) | Missing-person registry for Haiti 2010, Japan 2011, Nepal 2015 | Apache-2.0 | Archived 2024 |
| [Ushahidi v2](https://github.com/ushahidi/Ushahidi_Web) | Crowd crisis reports on a map, Kenya 2008 onward | LGPL | Abandoned for v3 |
| [SMSSync](https://github.com/ushahidi/SMSSync) | Turned an Android phone into an SMS gateway for people without internet | LGPL-3.0 | Dead since 2021 |
| [Google Crisis Map](https://github.com/googlearchive/googlecrisismap) | Layered emergency maps: shelters, closures, fire lines | Apache-2.0 | Archived 2021 |
| [SwiftRiver](https://github.com/ushahidi/SwiftRiver) | Filtered floods of posts into verified reports | AGPL-3.0 | Dead since 2013 |
| [AIDR](https://github.com/qcri-social/AIDR) | Sorted disaster messages (trapped, injured, damage) for responders | AGPL-3.0 | Dead since 2018 |
| [Sahana Vesuvius](https://github.com/sahana/vesuvius) | Hospital patient locator for mass casualties | MIT | Dead since 2015 |

What crawls out is one crisis command app. A coordinator asks *"Who is still unaccounted for in sector 4, and which shelters have space?"* and one answer draws on every part.

Kodoku drains the rules and behavior of each project into specs. The agents that write the new code are given those rules and never the old source. Every project is disclosed above with its license.

## How it works

| Stage | What happens |
|---|---|
| **Drain** | One assessor agent per dead repo pulls out rules, data model and workflows. Code re-checks every claim at the pinned commit: the file must exist, the lines must be in range, the quote must be in those lines. Confidence is computed from what was cited, never taken from the model. |
| **Judge** | An orchestrator writes a fusion plan: what fuses, what stays separate, what is dropped, one shared data model, and the links that make the parts work together. A critic agent argues every decision. Code checks the plan rule by rule. A person approves it, and the plan's hash is stored so a changed plan cannot reach Raise. |
| **Raise** | Per target: a contract writer (tools, JSON schemas, rule IDs), a test writer that sees only the spec, an implementer that sees the tests but cannot edit them. A test that is wrong goes back to its writer as a dispute, not into the code. |
| **Burn** | In a separate process: spec tests must pass, must fail on code that does nothing, and must catch at least half of the planted bugs. Contract checks make sure what was created can be read back and what was deleted is gone. Held-out random seeds catch code bent to one test run. Only what passes gets a lock (hashes of contract, code and tests). |
| **Fuse** | Every locked part joins one MCP gateway. Tools load on demand, namespaced per part. Each part runs in its own worker process with no secrets, a time limit and a memory cap (or a locked-down Docker container). Any change to people's records is confirmed by a person first, through MCP elicitation, and written to a hash-chained audit log. |
| **Live** | Ask once, and the AI uses every part to answer. It cannot cite a tool it did not call. Background jobs read the app and queue proposals; a person approves or rejects each one. |
| **Heartbeat** | Re-checks every lock, spec test and link, scans dependencies against OSV, and can add a pinned CI workflow and Renovate config. |

## Built with Kiro

- **Kiro CLI as the model.** Every agent in the real run (assessors, orchestrator, critic, contract writers, test writers, implementers, Ask, automate) ran through the Kiro CLI in headless mode with `--provider kiro`. Kiro gets Kodoku's tools as a real MCP server (`kiro_bridge.py`) through a custom agent that has nothing else, so a model cannot write a tool's result itself. Every command runs under a credit cap (`KODOKU_MAX_KIRO_CREDITS`), read back from Kiro's own usage report.
- **Specs.** Every dossier and the fusion plan are written as Kiro specs; Kodoku's own stages are specced in `.kiro/specs/` (drain, judge, raise, pre-ai).
- **Steering.** The security and feature baselines live in `.kiro/steering/`, so every agent and every generated line follows them.
- **Hooks.** Saving a jar file under `jar/` runs Drain on it (`.kiro/hooks/drain-on-jar-save.json`).
- **MCP.** Kiro connects to two Kodoku servers (`.kiro/settings/mcp.json`): dossiers and plans read-only, and the fused app itself.
- **Agents and skills.** `.kiro/agents/coroner.json` and `.kiro/skills/read-a-dossier`.
- **Property-based testing.** Burn turns every spec rule into Hypothesis property tests, the same idea as Kiro's spec property tests, and adds mutation testing and a do-nothing check on top.

## How Kodoku is tested

- **The pipeline itself:** 701 tests with scripted models, all passing, cover every stage, including the failure paths found on real runs (a model that quits, a test the schema refuses, a contract that cannot be met, code bent to one random seed). No network calls except one marked test.
- **The raised code:** tests written blind to the code, a do-nothing check, mutation testing, contract checks, held-out seeds, then a lock.
- **A hand-written bar:** `reference/raise/pfif` is a PFIF 1.4 part written by hand from the spec. It passes the same gates as a raised one (78 of 80 mutants caught) and is the bar raised parts are measured against.
- **Against the old apps:** the old Ushahidi v2 was booted for real, offline, and its answers recorded on two fresh copies so noise can be told from behavior (33 cases; a third copy matched all 33). See `docs/golden-master.md`.

## Honest limits

- 2 of 5 targets (AIDR, Ushahidi v2) did not pass Burn, so the 5 links are not served yet. Kodoku shows why rather than serving them.
- 3 of 5 raised parts pass the 50% mutation bar, with room to go higher (52% to 72%).
- The fusion plan was approved by an automated operator on the owner's instruction for this end-to-end run, not by a domain expert. It still has open critic objections.
- No raised part has been compared against the golden master of its old app yet; Burn does not require it.
- Review was run, but had no proposal to decide on in this run.

## Architecture


```mermaid
flowchart TD
    JAR[/"jar/crisis.yaml<br/>7 dead repos, pinned commits"/]

    subgraph DRAIN["Drain"]
        D1["fetch at pinned commit<br/>license check, tree-sitter index, OSV scan<br/>no checkout, no code run"]
        D2["assessor agent per organ<br/>LangGraph Send map-reduce"]
        D3{"claim verifier<br/>file exists, lines in range,<br/>quote in those lines"}
        D4[("dossiers<br/>runs/run/")]
        D1 --> D2 --> D3
        D3 -- "kept" --> D4
        D3 -- "rejected, with reason" --> D4
    end

    subgraph JUDGE["Judge"]
        J1["orchestrator drafts fusion plan<br/>and the links between parts"]
        J2["critic objects<br/>up to 3 rounds"]
        J3{"code checks<br/>rule by rule"}
        J4(["person: kodoku answer<br/>approve, edit, revise, reject"])
        J5[("approved plan + SHA-256<br/>SQLite checkpoint")]
        J1 <--> J2
        J2 --> J3 --> J4 --> J5
    end

    subgraph RAISE["Raise, one branch per target"]
        R1["contract writer<br/>tools, JSON schemas, rule IDs"]
        R2["test writer<br/>sees the spec only"]
        R3["implementer<br/>sees tests, cannot edit them"]
        R1 --> R2 --> R3
    end

    subgraph BURN["Burn, separate process"]
        B1{"spec tests pass?<br/>pytest + Hypothesis"}
        B2{"tests fail on a<br/>do-nothing impl?"}
        B3{"mutation score<br/>at least threshold?"}
        B4[("raised.json lock<br/>hashes of contract, code, tests")]
        B1 --> B2 --> B3 --> B4
    end

    subgraph FUSE["Fuse: one MCP gateway"]
        F1{"lock still matches?"}
        F2["find_tools, describe_tool,<br/>call_tool, app_status,<br/>list_links, pass_link<br/>target__tool namespaces"]
        F3(["person confirms changes<br/>MCP elicitation"])
        F4[("shared store.sqlite<br/>audit.jsonl")]
        F1 -- "yes" --> F2
        F2 --> F3 --> F4
        F2 --> F4
    end

    subgraph LIVE["Live"]
        L1["kodoku ask<br/>cites only tools it called"]
        L2["Kiro, or any MCP client"]
    end

    subgraph HEART["Heartbeat"]
        H1["re-check locks and spec tests<br/>MCP version, OSV scan<br/>pinned CI + Renovate"]
    end

    JAR --> D1
    D4 --> J1
    J5 -- "hash must match" --> R1
    R3 --> B1
    B1 -- "fail" --> R3
    B3 -- "weak tests: strengthen round" --> R2
    B4 --> F1
    B4 --> K1{"link check<br/>records one part gives,<br/>handed to the other for real"}
    K1 -- "joined" --> F2
    F1 -- "no: refused, with reason" --> X["not served"]
    L1 --> F2
    L2 --> F2
    H1 -. "watches" .-> B4
    H1 -. "watches" .-> F1
    H1 -. "watches" .-> K1
```

Every arrow into a diamond is a check done by code, not by a model. Ovals are the two places a person decides: the fusion plan, and any change to records.

## Run it

The fused app from the real run is committed in `app/`: the approved plan, and for each raised part its contract, code, blind tests, Burn report and lock. Try it with no model and no cost:

```
pip install -e ".[test]"
kodoku web app                                  # the fused app in a browser at http://127.0.0.1:8008/
kodoku gateway app                              # the same app over MCP, for Kiro or any MCP client
kodoku heartbeat app                            # re-check every lock, test and link
```

Run the whole pipeline on a jar:

```
kodoku drain jar/crisis.yaml                    # deterministic stages, no model
kodoku drain jar/crisis.yaml --history          # plus full git history for history facts
kodoku drain jar/crisis.yaml --assess           # plus assessors (Claude via the Anthropic API or Bedrock,
                                                #   or --provider kiro: the Kiro CLI on your own Kiro credits)
kodoku drain jar/crisis.yaml --assess --base-run runs/<run>   # reuse what an earlier run found, and send an
                                                #   assessor only to code folders that no finding cites
kodoku judge runs/<run>                         # draft, critic rounds, then waits for you
kodoku answer runs/<run> --by "Your Name" --approve
kodoku raise runs/<run>                         # contract, spec tests and code per target; Burn gates each one
kodoku links runs/<run>                         # can the linked parts really hand records to each other?
kodoku ask runs "Who is still unaccounted for in sector 4?"
kodoku web runs                                 # the fused app as a web page at http://127.0.0.1:8008/
kodoku export runs app                          # copy what it needs to a folder to commit; `kodoku web app` runs it
kodoku gateway runs                             # the fused app over MCP (stdio), also wired into Kiro
kodoku heartbeat runs                           # no model, no cost
kodoku automate runs --every 30                 # AI jobs read the app and queue proposals; they change nothing
kodoku review runs                              # a person approves or rejects each one (no model)
kodoku mcp --runs runs                          # dossiers and plans, read-only
pytest                                          # scripted models; no network calls except one marked test
```

## License

MIT, see `LICENSE`. The dead projects keep their own licenses, listed above; Raised code is written from drained rules by agents that are not shown the old source.
