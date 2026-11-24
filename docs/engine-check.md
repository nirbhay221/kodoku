# Data model check against real databases (2026-11-23)

Kodoku reads an old app's SQL files and migrations and says which tables and columns it has. To check
that, the same SQL files were loaded into real database engines, and the engines' own catalogs
(`information_schema`) were compared with Kodoku's answer, column by column.

- Engines: MariaDB 12.3.3 and PostgreSQL 19.0 with PostGIS 3.7, each in a container with no network.
- Each dump goes into its own empty database. Upgrade histories are replayed on top of their dump, in
  the order Kodoku uses, rollback scripts left out. Each file goes to the engine of its own dialect.
- Script: `tools/engine_check/engine_check.py <workdir> <set>...`; `diag.py` shows the source lines
  behind one difference.

## Result

| | count |
|---|---|
| tables compared | 368 |
| columns that agree (name and not-null) | 2468 |
| columns or not-null flags that differ | 0 |
| tables only the engine built | 1 (explained below) |
| tables only Kodoku has | 1 (explained below) |
| tables not compared: SQL Server dialect, no engine | 6 |

Repos: the seven organs of the jar plus 30 repos outside it. Of the seven organs, Ushahidi, AIDR and
Vesuvius have SQL; Person Finder, CrisisMap, SMSSync and SwiftRiver have none to check.

## What the check found in Kodoku, now fixed

- Postgres `SERIAL` columns were not marked NOT NULL (planwise).
- `CREATE TABLE x LIKE y` was reported but not applied (Ushahidi `roles_old`, 20 columns).
- With two histories of one table (openmrs: a 2009 SQL upgrade path and the current Liquibase one),
  the file name that sorted last won and five columns were lost. Now the most complete history wins.

## The two differences left

- OpenVBX `installs`: renamed to `tenants` by `updates/19.sql`. The engine kept it only because the
  check loads the current dump, which already has `tenants`, before the history. Kodoku is right.
- AIDR `AIDR_COLLECTION_LOG`: the file ends its CREATE TABLE with `$$` before it sets that delimiter,
  so a real server rejects it. The app's trigger writes to the table, so Kodoku keeps it.

## Limits

- Only SQL files are checked this way. Tables from ORM models, Rails, Django, Laravel or Liquibase
  migrations are checked against those frameworks' own outputs (schema.rb, makemigrations), not here.
- Kodoku's choice of which SQL file is the current dump is its own rule; the engine checks the
  reading, not that choice.
