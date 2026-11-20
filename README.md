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

Kodoku drains the rules and behavior of each organ into specs. It does not copy their code. Every organ is disclosed above with its license.

## How it works

| Stage | What happens |
|---|---|
| **Drain** | One assessor agent per dead repo. It parses the code first, then uses a model to pull out rules, data model and workflows. Every rule points back to the file and line it came from and carries a confidence mark. Gaps stay open for a human. The result is a dossier and a Kiro spec. |
| **Judge** | An orchestrator reads every dossier and writes a fusion plan: which organs fuse, which stay separate, which are dropped, one shared data model, where AI helps and where plain rules are better, and what each organ needs to meet today's security and feature baseline. A critic agent challenges every decision. A human approves the plan. |
| **Raise** | Each surviving organ comes back as a typed API, and from that an MCP server that can do only what its spec allows. |
| **Burn** | Property-based tests generated from the spec check every raised organ. Where the dead app can still boot in a container, old and new run side by side on the same inputs. Anything that breaks the drained rules is burned and raised again. |
| **Fuse** | The organs join behind one MCP gateway with a shared data model. Tools load on demand so the model is never handed a pile of look-alike tools. |
| **Live** | One app with AI on top. Ask once, and it uses every organ to answer. |
| **Heartbeat** | Revival without upkeep is a short reprieve. Dependency upgrades are proposed continuously, every change is scanned against known vulnerabilities and must pass the Burn tests before it merges, and every organ is re-checked when the MCP spec changes. |

## Built with Kiro

- **Specs**: every dossier and the fusion plan are Kiro specs (`.kiro/specs/`).
- **Steering**: the security and feature baselines live in `.kiro/steering/`, so every agent and every generated line follows them.
- **Hooks**: dropping a repo into the jar starts its drain.
- **MCP**: every raised organ is an MCP server.
- **Property-based testing**: Burn uses Kiro's spec-to-property tests.

## Status

Early. The Drain and Judge specs are written. Nothing to run yet.

## License

To be added before the repository is made public.
