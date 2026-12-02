# Pre-AI hardening: tasks

Order: foundation first, because every later part writes logs, uses the store or runs organ code.
Numbers below were measured on 2026-11-22. "Tuned" means the repos were also used while fixing, so they
no longer count as unseen.

- [x] A3 Store: WAL, busy timeout, BEGIN IMMEDIATE; a two-process write test
- [x] A2 Audit chain: seq + prev hash per line; `audit.verify_chain`; Heartbeat reports breaks
- [x] A1 Logs to stderr as JSON with run, stage, target; trace spans to `runs/<run>/trace/*.jsonl`
- [x] A4 Organ worker process: JSON lines over pipes, empty env, call timeout, job object on Windows;
      the gateway uses it (Burn already runs in its own stripped subprocess); hostile-organ tests
- [~] B1 Data model facts: works on every framework family tried, checked against real MariaDB and Postgres
  - [x] SQL dumps and upgrade scripts, ALTER TABLE across files replayed in migration order, DROP and RENAME
  - [x] Rails, Django, SQLAlchemy, Alembic (batch too), web2py, Laravel, Phinx, Kohana, Eloquent, JPA,
        Hibernate, Liquibase, Grails, Entity Framework, SQL inside PHP and Java strings
  - [x] first run on unseen repos: replayed columns 93 to 99% recall, 99 to 100% precision against
        schema.rb, makemigrations and framework catalogs (then tuned on)
  - [x] reader tests catch 332 of 399 planted bugs (was 132 of 350)
  - [x] compared with real MariaDB and Postgres catalogs: 2,468 columns, no differences (commit 719b565)
  - [ ] Clojure, Kotlin, Node ORMs, MongoEngine are not read (openelections gave 0 entities)
- [~] B2 Interface facts: many frameworks, no outside answer key
  - [x] Rails, Django, Flask, DRF, webapp2, web2py, Laravel, Lumen, Sahana, xajax, servlets, Grails, ASP.NET
  - [ ] included URL prefixes (Django include) are reported, not applied
  - [ ] no outside answer key for routes yet (OWASP Noir is a candidate)
- [~] B3 Old tests inventory: written, not measured against an outside answer key
- [x] B4 gitleaks 8.30.1, run on the seven organs at their pinned commits, full history (2026-11-27)
  - [x] 507 findings, 107 of them in files still present at the pinned commit (AIDR Twitter and Facebook
        keys, Google API keys in SMSSync, Person Finder and Vesuvius). Only rule, file, line and commit kept
  - [x] secrets are hidden before any reader sees a file: the model could read 29 secret values, now 0
  - [x] the scanned repo cannot silence gitleaks: pinned rules, no inline allow comments, no ignore file,
        no GITLEAKS_* or git settings of this machine (Git for Windows' docx converter crashed git half
        way through Ushahidi's history, and gitleaks still exited 0); git errors count as a failed scan
  - [ ] Opengrep: not done
- [x] B5 History facts: `drain --history` run on all seven real repos, counts only, no emails in the output
- [x] C1 Standards pack (PFIF 1.4, CAP 1.2, EDXL-HAVE 2.0, HXL 1.1 marked retired) and the Judge check
- [x] C2 Contract fuzzing in Burn: inputs from each tool's schema, no crash, output schema kept, invalid
      input refused, refused and read-only calls change nothing; 7 planted bugs, each caught for its reason
- [x] C3 Generic stateful check: create then read, list, delete; tools it cannot pair are reported
- [~] C4 Golden master (docs/golden-master.md): Ushahidi v2 booted offline from the authors' own Docker
      setup, 33 read-only cases recorded on two fresh copies (Diffy-style noise), a third copy matched
      33 of 33. Old-app quirks on record (errors as HTTP 200 with string codes, limit ignored, a crash, an
      SQL injection). Still open: write requests, and the comparison with a raised organ (needs Raise)
- [x] D1 Hand-raised PFIF reference organ: 10 tools, 13 rules, Burn passed, mutation 78 of 80,
      run through Fuse, Live (scripted model), Heartbeat and real stdio
- [~] Test strength: facts.py 84 of 100, verify.py 52 of 52, readers 332 of 399; burn, isolation, fuse,
      judge and raising not measured (their mutants could switch off guards while hostile tests run)

- [x] A5 Docker organ sandbox (KODOKU_SANDBOX=docker): python:3.12-slim pinned by digest, no network,
      read-only root, no capabilities, no privilege gain, user nobody, 16 processes, memory and CPU caps,
      only impl.py and the worker visible. 14 attack tests from inside the box. Containers are removed by
      name (killing the docker client leaves them running, and on Windows its helper holds the pipes),
      and a worker ends as soon as Kodoku's pipe closes, even mid-loop.
      The sandbox checks runc for the November 2025 escape fixes (1.2.8, 1.3.3, 1.4.0 and later). This
      machine was on runc 1.1.12; updated 2026-11-27 to Docker Desktop 4.100.1 (Engine 29.9.3, runc 1.5.3),
      and the attack tests pass on it.
