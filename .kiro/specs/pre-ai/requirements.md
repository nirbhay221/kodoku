# Pre-AI hardening: requirements

Goal: everything that can be built, checked and proven without calling a model is finished before the
first paid run. The model then only fills in what code cannot know.

Requirements use EARS wording. Each one names the research it rests on.

## A. Foundation

**A1 Logs and traces.** WHEN any command runs, the system SHALL write JSON log lines to stderr (never
stdout, which the MCP stdio servers use for the protocol), each carrying the run id and, where known,
the stage and target. The system SHALL write one trace per run as JSON lines under `runs/<run>/trace/`,
with spans named after the OpenTelemetry GenAI and MCP conventions (`tools/call <tool>`), and SHALL
never put tool argument values or record contents in a log line or span.
(structlog guidance; OTel MCP semantic conventions, Development status; OCHA data responsibility.)

**A2 Tamper-evident audit.** WHEN the gateway writes an audit line, the line SHALL carry a sequence
number and the SHA-256 of the previous line. Heartbeat SHALL verify the chain and report the first
broken line. (Hash-chained audit logs, arXiv 2607.05518.)

**A3 Store under concurrency.** The store SHALL use WAL mode, a busy timeout on every connection and
`BEGIN IMMEDIATE` for every write, so the gateway and `kodoku ask` can share one database file without
"database is locked" errors. (SQLite WAL and BEGIN IMMEDIATE guidance.)

**A4 Organ isolation.** The gateway and Burn SHALL run organ code only in a separate worker process
with an empty environment (no API keys), a per-call time limit, a memory limit where the platform
allows it, and no way to reach the store except through calls the worker sends back to the parent.
IF a worker crashes, hangs or breaks the protocol, THEN that call SHALL fail with an error and the
gateway SHALL keep serving. Static code checks stay as a first filter and are not the boundary.
(PEP 578 says audit hooks are not a sandbox; str.format escapes; Windows job objects; Docker flags.)

## B. Drain facts without a model

**B1 Data model facts.** Drain SHALL extract entities and fields deterministically from SQL DDL,
App Engine `db.Model`/`ndb.Model` classes and JPA `@Entity` classes, with required flags, choices and
lengths where the code states them, each cited to file and line.

**B2 Interface facts.** Drain SHALL extract entry points deterministically: App Engine `app.yaml`
handlers, Kohana routes, Spring request mappings, and Android manifest receivers and permissions.

**B3 Old tests.** Drain SHALL list each organ's own test files and test functions as behavior oracles.

**B4 Security facts.** Drain SHALL record secrets found in history (gitleaks) and static findings
(Opengrep, LGPL engine) when those tools are present, and say so when they are not.

**B5 History facts.** Drain SHALL record last commit date, commit count, contributor count and the
most changed files.

The assessor SHALL receive these facts as cited, already verified input, and its claims about the
data model SHALL be checked against them.

## C. Burn without a model

**C1 Standards pack.** The repository SHALL ship machine-readable field lists for PFIF 1.4,
EDXL-HAVE, CAP 1.2 and HXL core hashtags (HXL was retired by OCHA on 2026-01-31; kept read-only for old data), and the Judge SHALL check that each shared entity says which
standard fields it maps to.

**C2 Contract fuzzing.** Burn SHALL generate inputs from every tool's input schema
(hypothesis-jsonschema) and check, with no model and no written test: the tool never crashes, every
result matches the output schema, and inputs that break the schema are refused.

**C3 Stateful checks.** Burn SHALL run a generic state machine over create, read, update and delete
style tools: what was created can be read back, and what was deleted is gone.

**C4 Golden master.** WHERE an organ's original app can boot in Docker, the system SHALL record its
responses to a fixed input set and replay the same inputs against the raised organ.

## D. A hand-raised reference organ

**D1** The repository SHALL include one organ written by hand from PFIF 1.4 (missing-person records
and notes), with contract, tests and lock, so Fuse, Live and Heartbeat run end to end with no model,
and so the first AI-raised organ has a baseline to beat.
