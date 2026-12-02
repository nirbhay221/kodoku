# Kodoku

> Seal the dead in one jar. What crawls out carries all of them.

In Japanese folklore, *kodoku* is a curse: poisonous creatures are sealed in a jar until they devour each other, and the one that survives holds the poison of all the rest.

Kodoku does that to dead software. Feed it several abandoned open-source projects from the same field. It drains what each one knew, decides what should be fused, raises the survivors with modern AI and today's security, and keeps the result alive after the revival.

Other tools bring one dead project back. Kodoku makes one living app out of many.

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

What crawls out is one crisis command app. A coordinator asks: *"Who is still unaccounted for in sector 4, and which shelters have space?"* and one answer draws on every organ.

Kodoku drains the rules and behavior of each organ into specs. The agents that write the new code are given those rules and never the old source; nothing checks the result against the old source line by line. Every organ is disclosed above with its license.

## How it works

| Stage | What happens |
|---|---|
| **Drain** | One assessor agent per dead repo. It parses the code first and reads some facts with no model (this extractor is experimental: partial coverage, known errors, see the pre-AI task list), then uses a model to pull out rules, data model and workflows. Every rule points back to the file and line it came from and carries a confidence mark. Gaps stay open for a human. The result is a dossier and a Kiro spec. |
| **Judge** | An orchestrator reads every dossier and writes a fusion plan: which organs fuse, which stay separate, which are dropped, one shared data model, the links that make the revived parts work together (every part joined into one body), where AI helps and where plain rules are better, and what each organ needs to meet today's security and feature baseline. A critic agent challenges every decision. A human approves the plan. |
| **Raise** | Each surviving organ comes back as a typed API, and from that an MCP server that can do only what its spec allows. |
| **Burn** | Property-based tests generated from the spec check every raised organ, and must fail on an implementation that does nothing and kill most mutants. Anything that breaks the drained rules is burned and raised again. Planned: where the dead app can still boot in a container, old and new run side by side on the same inputs. |
| **Fuse** | The organs join behind one MCP gateway with a shared data model. Tools load on demand so the model is never handed a pile of look-alike tools. Links hand records from one part to the next: a text becomes a report, a hospital admission answers a missing-person record. |
| **Live** | One app with AI on top. Ask once, and it uses every organ to answer. |
| **Heartbeat** | Revival without upkeep is a short reprieve. Dependency upgrades are proposed continuously, every change is scanned against known vulnerabilities and must pass the Burn tests before it merges, and every organ is re-checked when the MCP spec changes. |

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

## Built with Kiro

- **Specs**: every dossier and the fusion plan are Kiro specs (`.kiro/specs/`).
- **Steering**: the security and feature baselines live in `.kiro/steering/`, so every agent and every generated line follows them.
- **Hooks**: saving a jar file under `jar/` runs Drain on it (`.kiro/hooks/drain-on-jar-save.json`).
- **MCP**: Kiro connects to two Kodoku servers (`.kiro/settings/mcp.json`): dossiers and plans read-only, and the fused app itself.
- **Kiro CLI as the model**: `--provider kiro` can run any agent through the Kiro CLI in headless mode, on your own Kiro sign-in, with Kiro's own tools switched off, under a credit cap (`KODOKU_MAX_KIRO_CREDITS`, default 100 per command, and `KODOKU_MAX_KIRO_TURNS`). What has run on it for real so far: small jobs, such as an automate job that read two parts of the app and proposed the right matches. Judge revision rounds on Kiro's Auto model did not finish: on prompts of tens of thousands of tokens it once claimed changes it had not made, once wrote one reply too long to finish, and once submitted without working. Kodoku accepted the first of these; the false answers were found by hand, the plan was restored from a backup, and the check that now refuses such answers was written because of it. The other two ended without a plan change.
- **Property-based testing**: Burn turns every spec rule into Hypothesis property tests, the same idea as Kiro's spec property tests, and adds a mutation score on top.

## Status

Every stage runs end to end with a scripted model in the tests. Drain and Judge have also run with a real model on the seven crisis organs; that plan is waiting for a person, with open objections. Raise, the fused app and automate have not yet run with a real model on the crisis organs.

- **Drain** fetches, license-checks, indexes and scans every organ without checking it out or running it. Then one assessor agent per organ, orchestrated as a LangGraph map-reduce, reports what the organ did. Code re-checks every claim at the pinned commit: the file must exist, the line range must be inside it, and the quoted snippet must be in those lines. Claims that fail are kept under `rejected` with the reason. Confidence is computed from what was cited, never taken from the model.
- **Second look** (new, not yet run on a real model): code works out which folders of an organ no finding cites and sends an assessor to each. It exists because the first real Drain cited 16 of AIDR's 953 code files and none from its classifier. The first real tries (2026-12-01, AIDR only) did not finish: replies ran on past their first step, invented tool results and were read at the wrong end, so most steps and credits were lost. Replies are now streamed and ended at the first step, and only the first step is read; that has not been run yet. Findings lost that way were recovered from the CLI's own records and kept only where a reading of the real code agreed. The crisis dossiers still have most of that gap.
- **Native tools for Kiro** (new, not yet run): Kiro now gets Kodoku's tools as a real MCP server (`kiro_bridge.py`) through a custom agent that has nothing else, so it can no longer write a tool's result itself. One session replaces many replies. `KODOKU_KIRO_TOOLS=text` goes back to the old way.
- **Claim check** (`--check-claims`, new, not yet run): a quote in the cited lines does not prove the sentence about it. One recovered rule had its condition backwards and passed the source check. A second reader writes what the code does and compares. A rule is taken out only when two separate readings contradict it; a doubt becomes an open question. Rules drained before this have not been checked that way.
- **Numbers and old tests**: a rule that states a number its cited lines do not show gets an open question (a new one is refused). The second look and the claim check are shown the old project's own tests named after the cited files.
- **Small runs**: `kodoku drain jar/crisis.yaml --only aidr --folder aidr-tagger/` looks at one folder of one organ.
- **Judge** drafts a fusion plan, a separate critic argues with it for up to three rounds, and code checks it rule by rule. Then it waits for a person: a LangGraph `interrupt()` checkpointed to SQLite. Approval stores a hash of the plan, so a plan changed after approval cannot reach Raise.
- **Raise** gives every target of the approved plan three agents with separate views: a contract writer, a test writer that never sees the code, and an implementer that cannot change the tests.
- **Burn** runs the spec tests in a separate process, refuses tests that pass against an implementation that does nothing, and requires a mutation score. With no written test at all it also fuzzes every tool from its own schema and checks that what was created can be read back and what was deleted is gone. Only what passes gets a lock.
- **Reference organ**: `reference/raise/pfif` is a PFIF 1.4 organ written by hand from the spec. It passes the same gates as a raised one (mutation 78 of 80) and is the bar a raised organ has to meet.
- **Fuse** serves every locked target behind one MCP gateway: tools found on demand, namespaced per target, and any change to records confirmed by a person first. Each organ runs in its own worker process with no secrets, a time limit per call and, on Windows, a job object capping memory and processes. Store access goes through the gateway. With `KODOKU_SANDBOX=docker` each organ runs in a locked-down container instead: no network, read-only, no capabilities, an unprivileged user, and only its own code visible.
- **Links**: the plan says how the revived parts work together, and code checks that every part is joined into one body. Each link end gets a tool of a fixed shape, and a link is served only after records the one side may give are handed to the other side for real, in a scratch store, with none refused for not fitting and none crashing it. The gateway's `pass_link` hands records on, with a person's confirmation where people's records are involved, and Heartbeat checks every link again.
- **Golden master**: the old app is booted for real, offline, and its answers recorded on two fresh copies, so noise can be told from behaviour (Ushahidi v2: 33 cases, a third copy matched all 33). `golden.check` compares a raised organ's answers to them; no raised organ has been compared yet, and Burn does not require it. See `docs/golden-master.md`.
- **Web page** (new, not yet tried with a raised app): the gateway in a browser, standard library only. A change shows the gateway's own confirmation text first, and runs only if that exact text comes back.
- **Live** answers a coordinator's question through the gateway, and cannot cite a tool it did not call.
- **Heartbeat** re-checks locks, spec tests and the MCP version, scans dependencies, and can add a pinned CI workflow and Renovate config.

```
pip install -e ".[test]"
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
