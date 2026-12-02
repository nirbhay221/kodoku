# Judge: requirements

The Judge reads every dossier in a run and writes a fusion plan: which organs fuse, which stay separate, which are dropped, one shared data model, where AI belongs, and what each organ needs to meet today's baseline. A critic challenges the plan. A human approves it before anything is raised.

## Glossary
- **Fusion plan**: the Judge's structured decision document for one jar.
- **Capability**: one thing the final app can do, such as "match a missing-person report to a hospital intake".
- **Decision record**: one decision with its reason and evidence.
- **Baseline**: the security and feature rules in `.kiro/steering/security.md`.

## Requirement 1: Inputs
1. WHEN the Judge starts THE SYSTEM SHALL load every dossier in the run and refuse to plan if any dossier fails schema validation.
2. THE SYSTEM SHALL list organs that are `incomplete` or `unreachable` and state how their gaps limit the plan.

## Requirement 2: Capabilities
**User story:** As a coordinator, I want the app described in terms of what it does for me, not which repo it came from.

1. THE SYSTEM SHALL group rules and workflows from all dossiers into capabilities.
2. THE SYSTEM SHALL map every capability to the organs and rule IDs that supply it.
3. WHEN two or more organs supply the same capability THE SYSTEM SHALL mark it as overlapping and compare how each organ handled it.

## Requirement 3: Fuse, keep or drop
**User story:** As a reviewer, I want each organ's fate decided with reasons I can check.

1. THE SYSTEM SHALL decide for each organ one of: `fuse` (merged into a shared organ with others), `keep` (raised as its own organ), `drop` (not raised).
2. THE SYSTEM SHALL give each decision a reason and cite the dossier rules, entities or findings behind it.
3. WHEN an organ is dropped THE SYSTEM SHALL list which of its rules are kept elsewhere and which are lost.

## Requirement 4: One shared data model
**User story:** As a builder, I need one meaning for "person", "report" and "location" across every organ.

1. THE SYSTEM SHALL propose one shared entity set covering every entity in the fused and kept organs.
2. THE SYSTEM SHALL map each organ entity field to a shared field, or mark it `unmapped` with a reason.
3. WHEN organs disagree on a field's type, meaning or constraint THE SYSTEM SHALL record the conflict, each organ's version, and the chosen resolution.

## Requirement 5: AI or not, per capability
**User story:** As a judge, I want to see that AI is used where it beats rules, and only there.

1. THE SYSTEM SHALL mark each capability `ai`, `deterministic` or `ai-assisted with human confirmation`.
2. THE SYSTEM SHALL give a reason for each choice, citing the error cost of a wrong answer and whether fixed rules already cover the case.
3. THE SYSTEM SHALL require human confirmation for any AI capability whose wrong output could merge, delete or expose a person's record.

## Requirement 6: Gaps against the baseline
1. THE SYSTEM SHALL check every kept or fused organ against each baseline rule and list each gap.
2. THE SYSTEM SHALL carry every known vulnerability and code security problem from the dossiers into the plan with the fix approach.
3. THE SYSTEM SHALL list feature gaps against the baseline: offline use, accessibility, languages, SMS and low-end phone support.

## Requirement 7: Critic
**User story:** As the human approver, I want the plan argued with before I see it.

1. WHEN the Judge drafts a plan THE SYSTEM SHALL pass it to a critic agent that challenges each decision against the dossiers.
2. THE SYSTEM SHALL record each objection and the Judge's response: changed, or kept with a reason.
3. THE SYSTEM SHALL stop after three rounds and mark unresolved objections for the human.

## Requirement 8: Human approval
1. THE SYSTEM SHALL write the plan as JSON validated against the plan schema, plus a Markdown rendering.
2. THE SYSTEM SHALL keep the plan in `draft` status until a human approves it.
3. WHEN a human edits a decision THE SYSTEM SHALL record the edit and who made it as a decision record.
4. THE SYSTEM SHALL refuse to start Raise on a plan that is not `approved`.

## Requirement 9: Links
**User story:** As a coordinator, I want the revived parts to work together, so that what one part learns reaches the others.

1. THE SYSTEM SHALL write each link as: the target that hands records on, the target that takes them, the shared entity carried, what it does for a coordinator, and the rule IDs on both sides that ground it.
2. THE SYSTEM SHALL join every raised target into one connected body, unless the plan lists the target as unlinked with a reason and evidence.
3. THE SYSTEM SHALL refuse a link between a target and itself, a link that carries an entity outside the shared model, a link whose rules belong to neither end, and a duplicate link.
4. WHEN a link hands on personal records THE SYSTEM SHALL refuse the mode `ai` for it.
5. THE SYSTEM SHALL show dropped organs and every link to the person who approves the plan.
6. WHEN the person removes a link or changes its mode THE SYSTEM SHALL record the edit as a decision record and check the plan again before approval.
