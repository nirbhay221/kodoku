# Drain: design

## Flow

```
jar/crisis.yaml
     │  validate, clone, pin SHA, read license
     ▼
 ┌─────────── per organ, in parallel ───────────┐
 │ 1. Index      tree-sitter → symbols, routes,  │
 │               tables, handlers                │
 │ 2. Deps       manifests → OSV-Scanner         │
 │ 3. Extract    model reads index + excerpts    │
 │               → rules, entities, workflows    │
 │ 4. Verify     every source ref re-checked;    │
 │               bad refs rejected               │
 │ 5. Write      dossier.json, dossier.md,       │
 │               requirements.md                 │
 └───────────────────────────────────────────────┘
     ▼
 runs/<run-id>/<organ>/...
```

## Components

| Component | Job |
|---|---|
| `jar` | Load and validate the jar, clone organs, pin commits, read licenses. |
| `index` | tree-sitter parsing into a symbol index stored as JSON per organ. |
| `deps` | Find manifests and lockfiles, run OSV-Scanner, normalize results. |
| `assessor` | The agent. Tools: `search_index`, `read_excerpt(file, start, end)`, `list_tests`, `read_docs`. It has no tool that runs organ code. |
| `verify` | Re-open every cited file and line range at the pinned commit. Drop rules whose citations fail. |
| `render` | JSON to Markdown and to Kiro requirements. |

## Dossier shape (summary)

```json
{
  "organ": "personfinder",
  "repo": "https://github.com/google/personfinder",
  "commit": "<sha>",
  "license": "Apache-2.0",
  "status": "complete | incomplete | unreachable",
  "purpose": "plain-words summary",
  "rules": [{
    "id": "PF-R-012",
    "ears": "WHEN two person records share ... THE SYSTEM SHALL ...",
    "sources": [{"file": "app/...", "lines": [120, 164]}],
    "confidence": "high | medium | low",
    "evidence": ["code", "test", "docs"]
  }],
  "entities": [{"name": "Person", "fields": [], "relations": []}],
  "workflows": [{"name": "report missing person", "trigger": "", "steps": [], "outcome": ""}],
  "interfaces": [{"kind": "http | sms | email | feed | api", "detail": ""}],
  "dependencies": [{"name": "", "version": "", "vulns": [{"id": "", "severity": ""}]}],
  "code_security": [{"problem": "", "sources": []}],
  "obsolete": [{"what": "Python 2.7 on App Engine standard", "why": ""}],
  "open_questions": [{"question": "", "why_unresolved": ""}],
  "not_analyzed": ["path/..."]
}
```

The full JSON Schema lives in `schemas/dossier.schema.json`.

## Decisions

- **Parse first.** Research on rule extraction from legacy code (AgentModernize, ACL 2026 industry track, Reversa) points the same way: structural parsing plus model extraction with traceability and confidence marks, and gaps left open for people.
- **No code execution in Drain.** Running dead code belongs to Burn, inside containers.
- **Rejected citations are a feature.** A rule the verifier cannot find in the code does not reach the Judge.
- **Definition kinds come from each grammar's own tags query**, so they differ by language: Python reports methods as `function` and module-level assignments as `constant`; Java, JavaScript and Ruby report `method`. The index keeps the grammar's label rather than inventing one.
- **No checkout.** Organs are fetched into bare repos and read from git objects. Symlinks are recorded but never followed, submodules are recorded but never fetched, and file names Windows cannot store are still read. Only dependency manifests are written to disk, into a sandbox laid out by number.
- **Determinism.** Fixed model settings, sorted inputs and a cache keyed by commit and prompt, so a re-run gives the same dossier.

## Testing

- Unit tests for the jar loader, index builder and verifier.
- Property tests: every rule in every dossier has at least one source reference that resolves at the pinned commit; dossier JSON always validates against the schema.
- Fixture organ: a tiny repo with known rules, used to measure extraction recall and precision.
