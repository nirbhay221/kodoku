# Raise, Burn, Fuse, Live, Heartbeat: requirements

After a person approves the fusion plan, every kept organ and every fuse group (a target) comes back as a small service with a contract, spec tests and code. Burn decides what survives. The survivors are fused behind one MCP gateway, an assistant answers through it, and a heartbeat keeps it alive.

## Glossary
- **Target**: one thing to raise: a kept organ, or a group of fused organs under its new name.
- **Contract**: the target's tools, each with a JSON input schema, output schema and the rule IDs it serves.
- **Lock**: `raised.json`, hashes of the contract, code and tests that passed Burn.

## Requirement 1: Gate
1. WHEN Raise starts THE SYSTEM SHALL refuse unless the plan is approved and unchanged since approval.
2. THE SYSTEM SHALL refuse a plan made for a different run.
3. WHEN a target was already raised THE SYSTEM SHALL refuse to raise it again unless asked to restart.

## Requirement 2: Contract
**User story:** As a coordinator, I want each service to do only what the drained rules say.

1. THE SYSTEM SHALL serve every rule of the target that the plan keeps, and only those rules.
2. THE SYSTEM SHALL require strict input schemas (no extra properties).
3. WHEN a tool changes records for a capability that touches personal records or needs human confirmation THE SYSTEM SHALL mark it as needing confirmation.
4. THE SYSTEM SHALL answer every baseline gap the plan found for the target exactly once.

## Requirement 3: Spec tests
**User story:** As a reviewer, I want tests that check the rules, not tests that copy the code.

1. THE SYSTEM SHALL write the tests from the rules and the contract only, without the implementation.
2. THE SYSTEM SHALL require at least one property-based test per rule.
3. WHEN all tests of a rule pass against an implementation that does nothing THE SYSTEM SHALL refuse the tests.

## Requirement 4: Implementation
1. THE SYSTEM SHALL refuse code that imports outside an allowed list, opens files, runs code from strings or reaches private attributes.
2. THE SYSTEM SHALL require one function per tool with the contract's parameters.
3. THE SYSTEM SHALL not let the implementer change the tests.

## Requirement 5: Burn
1. THE SYSTEM SHALL run tests in a separate, time-limited process with no secrets in its environment.
2. THE SYSTEM SHALL pass a target only when every test passes, no rule's tests are vacuous, and the mutation score reaches the threshold.
3. WHEN the mutation score is too low THE SYSTEM SHALL give the test writer one round to strengthen the tests.
4. WHEN a target passes THE SYSTEM SHALL write its lock; WHEN it fails THE SYSTEM SHALL write the reason and no lock.

## Requirement 6: Fuse
**User story:** As a coordinator, I want one app, not seven services.

1. THE SYSTEM SHALL serve only targets whose lock matches their files, and list refused targets with the reason.
2. THE SYSTEM SHALL namespace tools by target and load them on demand (find, describe, call).
3. WHEN a tool needs confirmation THE SYSTEM SHALL ask a person through MCP elicitation, and change nothing if the person declines or cannot be asked.
4. THE SYSTEM SHALL log every call without argument values.

## Requirement 7: Live
1. THE SYSTEM SHALL answer only through the gateway.
2. THE SYSTEM SHALL refuse an answer that cites a tool it did not call successfully.

## Requirement 8: Heartbeat
1. THE SYSTEM SHALL re-check every lock, re-run every target's spec tests and compare the MCP protocol version on each beat.
2. THE SYSTEM SHALL scan installed dependencies with OSV-Scanner and count a missing scanner as a failed beat.
3. THE SYSTEM SHALL offer a CI workflow with every action pinned to a full commit SHA, and a Renovate config.
4. THE SYSTEM SHALL check every link again on each beat, and count a broken link as a failed beat.

## Requirement 9: Links between targets
**User story:** As a coordinator, I want records to flow from one revived part to the next (a message becomes a report, an admission answers a search).

1. THE SYSTEM SHALL give each end of a link one tool of a fixed shape: the from side reads, needs no input and returns `records`; the to side takes one `record`; both in the carried entity's field names.
2. WHEN a link hands on personal records or needs human confirmation THE SYSTEM SHALL mark its to side as needing confirmation.
3. THE SYSTEM SHALL check a link by code: both ends locked, every field the to side requires always given by the from side, and records generated from the from side's output schema handed to the to side in a scratch store through the isolated worker. Any record that does not fit or crashes fails the link; at least one must be taken in.
4. THE SYSTEM SHALL serve only links that passed their check with both ends unchanged since.
5. WHEN a person passes a link THE SYSTEM SHALL confirm once per pass where needed, hand on at most 200 records, and audit each record under the link's name.
