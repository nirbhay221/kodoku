# Judge: design

## Flow

```
dossiers (one per organ)
     ▼
 1. Capabilities   group rules and workflows across organs; find overlaps
 2. Fate           fuse / keep / drop per organ, with reasons
 3. Shared model   entities, field mapping, conflicts and resolutions
 4. AI placement   ai / deterministic / ai-assisted, with reasons
 5. Gaps           baseline security and feature gaps, carried vulnerabilities
     ▼
 draft plan ──► critic ──► objections ──► Judge revises   (max 3 rounds)
     ▼
 human review ──► approved plan ──► Raise
```

## Plan shape (summary)

```json
{
  "jar": "crisis-response",
  "run": "<run-id>",
  "status": "draft | approved",
  "capabilities": [{
    "id": "CAP-missing-person-match",
    "plain": "Match a missing-person report to people found in hospitals and shelters",
    "sources": [{"organ": "personfinder", "rules": ["PF-R-012"]}, {"organ": "vesuvius", "rules": ["VS-R-004"]}],
    "overlap": true,
    "mode": "ai-assisted with human confirmation",
    "mode_reason": "Names and ages are messy across languages; a wrong merge hides a living person, so a human confirms."
  }],
  "organs": [{"organ": "swiftriver", "fate": "fuse", "into": "intake", "reason": "", "evidence": []}],
  "shared_model": {
    "entities": [{"name": "Person", "fields": []}],
    "mappings": [{"organ": "personfinder", "entity": "Person", "field": "full_name", "to": "Person.name"}],
    "conflicts": [{"what": "", "versions": {}, "resolution": "", "reason": ""}]
  },
  "links": [{"id": "LINK-admission-answers-search", "plain": "A hospital admission answers a missing-person record",
             "from": "vesuvius", "to": "people", "carries": "Person", "from_rules": ["VS-R-004"],
             "to_rules": ["PF-R-012"], "mode": "ai-assisted with human confirmation", "mode_reason": "",
             "touches_personal_records": true}],
  "unlinked": [{"target": "", "reason": "", "evidence": []}],
  "gaps": [{"organ": "", "baseline_rule": "", "gap": "", "fix": ""}],
  "vulnerabilities": [{"organ": "", "id": "", "severity": "", "fix": ""}],
  "decision_records": [{"id": "DR-001", "decision": "", "reason": "", "evidence": [], "by": "judge | critic | human"}],
  "objections": [{"round": 1, "target": "DR-001", "objection": "", "response": "changed | kept", "reason": ""}]
}
```

The full JSON Schema lives in `schemas/plan.schema.json`.

## Expected shape for the crisis jar

This is a hypothesis for the first run, not an input to the Judge:

- **Intake** (fused): Ushahidi v2 reports, SMSSync gateway, SwiftRiver filtering.
- **Triage** (fused into intake or kept): AIDR's message categories.
- **People** (fused): Person Finder registry with Vesuvius hospital intake.
- **Map** (kept): Crisis Map layers.

If the Judge's plan differs, the decision records must say why.

Expected links, also a hypothesis: SMSSync messages become Intake reports, AIDR sorts them, reports become Map points,
hospital admissions answer People searches, and a report of someone trapped becomes a People record.

## Decisions

- **Critic is a separate agent with its own instructions** so it does not inherit the Judge's reasoning.
- **Three rounds at most.** Unresolved objections go to the human rather than looping.
- **AI placement is argued per capability**, using the cost of a wrong answer. The SMS gateway and the map stay deterministic. Matching people across messy records and sorting free-text reports are candidates for AI.
- **The plan is the contract for Raise.** Raise reads only approved plans.
- **Links make one body.** Every raised target must be joined to the rest (union-find over the links, ignoring direction), or listed as unlinked with a reason. A dead organ is revived and linked rather than dropped wherever another part could use it.

## Testing

- Property tests: every organ has exactly one fate; every rule in a kept or fused organ maps to a capability or appears in the plan's lost-rules list; every field of a kept or fused entity is mapped or marked unmapped; every decision record cites evidence.
- Fixture: two tiny overlapping organs with a known correct plan.
