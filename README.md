# Kodoku

> Seal the dead in one jar. What crawls out carries all of them.

In Japanese folklore, *kodoku* is a curse: poisonous creatures are sealed in a jar until they devour each other, and the one that survives holds the poison of all the rest.

Kodoku does that to dead software. Feed it several abandoned open-source projects. It drains what each one knew, raises them as servants with modern AI, and fuses them into one living app.

## How it works

| Stage | What happens |
|---|---|
| **Drain** | An agent takes each dead repo apart and pulls out its rules, data model and workflows. That knowledge becomes a spec. |
| **Raise** | Each dead project comes back as an MCP server that does only what its spec allows. |
| **Burn** | Property-based tests check the raised behavior against the drained rules. Anything that breaks them is burned and raised again. |
| **Fuse** | The drained models are merged into one body, and conflicts between them get resolved. |
| **Spread** | Drop a new dead repo into the jar and a hook starts the drain on its own. |
| **Live** | One app with AI on top: ask once, and it uses every organ to answer. |

## Status

Early. Nothing to run yet.
