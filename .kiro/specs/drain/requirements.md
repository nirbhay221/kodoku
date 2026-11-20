# Drain: requirements

Drain sends one assessor agent into each dead repo in a jar. Each assessor writes a dossier: what the organ did, the rules it enforced, its data model and workflows, its dependencies and security problems, and what is obsolete. Every claim points back to the source.

## Glossary
- **Jar**: a YAML file listing dead repos from one field.
- **Organ**: one repo in the jar.
- **Dossier**: the assessor's structured report on one organ.
- **Rule**: one behavior the organ enforced, stated as an EARS requirement.

## Requirement 1: Load the jar
**User story:** As an operator, I want to point Kodoku at a jar file so every organ is assessed without manual setup.

1. WHEN the operator runs Drain on a jar file THE SYSTEM SHALL validate it against the jar schema and report every invalid field before doing any work.
2. WHEN the jar is valid THE SYSTEM SHALL clone each organ and record the exact commit SHA analyzed.
3. IF an organ cannot be cloned THEN THE SYSTEM SHALL mark that organ `unreachable` in the run report and continue with the others.
4. THE SYSTEM SHALL read each organ's license from its license file and record it in the dossier.

## Requirement 2: One assessor per organ, in parallel
**User story:** As an operator, I want each organ assessed independently so one large or broken repo does not block the rest.

1. WHEN the jar is loaded THE SYSTEM SHALL start one assessor per reachable organ and run them concurrently.
2. IF an assessor fails or exceeds its time budget THEN THE SYSTEM SHALL save its partial dossier marked `incomplete` with the reason.
3. THE SYSTEM SHALL never execute code from an organ outside an isolated container.

## Requirement 3: Parse before prompting
**User story:** As a judge of the output, I want extraction grounded in the real structure of the code, not a model's guess about it.

1. THE SYSTEM SHALL parse every source file in a supported language with tree-sitter and build an index of modules, classes, functions, routes, database tables and message handlers.
2. WHEN an assessor asks the model about the organ THE SYSTEM SHALL supply parsed structure and the exact source excerpts, never an entire repo.
3. THE SYSTEM SHALL list files in unsupported languages in the dossier as `not analyzed`.

## Requirement 4: Extract rules with evidence
**User story:** As a reviewer, I want every extracted rule traceable to code so I can check it in seconds.

1. THE SYSTEM SHALL state each rule as an EARS requirement.
2. THE SYSTEM SHALL attach to every rule at least one source reference: file path, line range and commit SHA.
3. THE SYSTEM SHALL mark each rule's confidence: `high` when code and a test agree, `medium` when only code supports it, `low` when only docs or inference support it.
4. WHEN the evidence does not settle what the organ did THE SYSTEM SHALL record an open question instead of a rule.
5. IF a cited file or line range does not exist at the recorded commit THEN THE SYSTEM SHALL reject the rule.

## Requirement 5: Data model and workflows
**User story:** As the Judge, I need each organ's entities and workflows in one shape so I can compare organs.

1. THE SYSTEM SHALL extract each entity the organ stores, with its fields, types, constraints and relations, from schema files, migrations and model classes.
2. THE SYSTEM SHALL extract each workflow as an ordered list of steps with its trigger and outcome.
3. THE SYSTEM SHALL record each external interface the organ exposed or used: HTTP routes, SMS, email, feeds, third-party APIs.

## Requirement 6: Dependencies and security
**User story:** As the Judge, I need to know what is broken or unsafe in each organ before deciding its future.

1. THE SYSTEM SHALL list every dependency and version found in manifests and lockfiles.
2. THE SYSTEM SHALL check those dependencies with OSV-Scanner and record each known vulnerability with its ID and severity.
3. THE SYSTEM SHALL record security problems in the organ's own code, such as missing authorization, injection risks, plaintext secrets and unencrypted personal data, each with a source reference.
4. THE SYSTEM SHALL record obsolete runtimes and platforms, such as Python 2 or a retired hosting service.

## Requirement 7: Output
**User story:** As an operator, I want a dossier both machines and people can read.

1. THE SYSTEM SHALL write each dossier as JSON that validates against the dossier schema.
2. THE SYSTEM SHALL render each dossier as Markdown for people.
3. THE SYSTEM SHALL write each organ's rules as a Kiro requirements file so Burn can turn them into property-based tests.
4. Re-running Drain on the same commit and model settings SHALL produce the same rules and source references.
