# Pre-AI hardening: tasks

Order: foundation first, because every later part writes logs, uses the store or runs organ code.
Numbers below were measured on 2026-11-22. "Tuned" means the repos were also used while fixing, so they
no longer count as unseen.

- [x] A3 Store: WAL, busy timeout, BEGIN IMMEDIATE; a two-process write test
- [x] A2 Audit chain: seq + prev hash per line; `audit.verify_chain`; Heartbeat reports breaks
- [x] A1 Logs to stderr as JSON with run, stage, target; trace spans to `runs/<run>/trace/*.jsonl`
- [x] A4 Organ worker process: JSON lines over pipes, empty env, call timeout, job object on Windows;
      the gateway uses it (Burn already runs in its own stripped subprocess); hostile-organ tests
- [~] B1 Data model facts: works on every framework family tried, still not checked against a real database
  - [x] SQL dumps and upgrade scripts, ALTER TABLE across files replayed in migration order, DROP and RENAME
  - [x] Rails, Django, SQLAlchemy, Alembic (batch too), web2py, Laravel, Phinx, Kohana, Eloquent, JPA,
        Hibernate, Liquibase, Grails, Entity Framework, SQL inside PHP and Java strings
  - [x] first run on unseen repos: replayed columns 93 to 99% recall, 99 to 100% precision against
        schema.rb, makemigrations and framework catalogs (then tuned on)
  - [x] reader tests catch 332 of 399 planted bugs (was 132 of 350)
  - [ ] compare with real MariaDB and Postgres catalogs (blocked: needs the user's permission)
  - [ ] Clojure, Kotlin, Node ORMs, MongoEngine are not read (openelections gave 0 entities)
- [~] B2 Interface facts: many frameworks, no outside answer key
  - [x] Rails, Django, Flask, DRF, webapp2, web2py, Laravel, Lumen, Sahana, xajax, servlets, Grails, ASP.NET
  - [ ] included URL prefixes (Django include) are reported, not applied
  - [ ] no outside answer key for routes yet (OWASP Noir is a candidate)
- [~] B3 Old tests inventory: written, not measured against an outside answer key
- [~] B4 gitleaks: tested only with a stand-in tool, never run on a real repo. Opengrep: not done
- [x] B5 History facts: `drain --history` run on all seven real repos, counts only, no emails in the output
- [x] C1 Standards pack (PFIF 1.4, CAP 1.2, EDXL-HAVE 2.0, HXL 1.1 marked retired) and the Judge check
- [x] C2 Contract fuzzing in Burn: inputs from each tool's schema, no crash, output schema kept, invalid
      input refused, refused and read-only calls change nothing; 7 planted bugs, each caught for its reason
- [x] C3 Generic stateful check: create then read, list, delete; tools it cannot pair are reported
- [ ] C4 Golden master harness (needs Docker)
- [x] D1 Hand-raised PFIF reference organ: 10 tools, 13 rules, Burn passed, mutation 78 of 80,
      run through Fuse, Live (scripted model), Heartbeat and real stdio
- [~] Test strength: facts.py 84 of 100, verify.py 52 of 52, readers 332 of 399; burn, isolation, fuse,
      judge and raising not measured (their mutants could switch off guards while hostile tests run)

Known gap after A4: on Windows the worker can still read and write the user's files (job objects do
not limit the file system). Planned: a Docker backend (--network none, --read-only, --cap-drop ALL).
