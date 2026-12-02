# Golden master: the old app's own answers (2026-11-27)

A raised organ should do what the old app did. To know what that was without trusting anyone's reading
of the code, the old app is booted for real and asked. Its answers become the golden file the raised
organ is held to.

Method, after Twitter's Diffy: the same requests go to two separate, freshly booted copies of the old
app. A field that differs between the two is noise (a clock, a timer, an order the database does not
promise) and is left out. Everything else is the old app's behaviour, quirks and bugs included.

## Ushahidi v2 (the jar's ushahidi-v2 organ)

- Built from the authors' own `Dockerfile` and `docker/entrypoint.sh` at the pinned commit
  `1d9d46bf8f792fb104b889795c31ddf32d3e73a9`: PHP 5.5, Apache 2.4, Kohana 2.3.1, Ushahidi 2.7.4.
  One fix: the committed entrypoint has CRLF line endings, which bash cannot run.
- Database: MySQL 5.5 loaded from the repo's own `sql/ushahidi.sql`, as the authors' compose file does.
- Both run on an internal Docker network with no route out and no port on the host. The recorder runs
  in a third, locked-down container on that network.
- 33 read-only requests: every lookup the API's handlers offer, plus missing ids, bad ids, an unknown
  task, no task, and the XML format.
- Two fresh copies recorded; a third fresh copy then matched the golden file on 33 of 33 cases.
  Noise found: one field (the "Loaded in 0.03 seconds" footer of an error page).

Files: `golden/ushahidi-v2/cases.json`, `golden/ushahidi-v2/golden.json`,
`tools/golden/ushahidi_v2.py <work dir>` (record) and `--verify <work dir>` (third copy).

### What the old app does that a rewrite must match or knowingly change

- Errors come back as HTTP 200 with the code as a string (`"007"`, `"002"`, `"999"`).
- `success` is the string `"true"`.
- `task=countries&limit=2` ignores the limit and returns all 249 countries.
- `task=mapcenter` fails with a database error (HTTP 500).
- `task=comments` answers HTTP 401 in JSON.
- `by=locname` puts the `name` parameter into SQL unescaped
  (`application/libraries/api/MY_Incidents_Api_Object.php`): an SQL injection the rewrite must not copy.

## Limits

- Only reading is recorded. Requests that change data need the old app reset between cases; not done.
- The starter dump is small (1 report, 4 categories, 1 location), so list behaviour is thinly covered.
- The comparison against a raised Ushahidi organ waits for that organ: Raise has not run on the jar.
  `golden.check` takes the organ's answers in the same shape; the adapter from tool results to the
  old API's JSON is written once the organ's contract exists.
- Tests for `golden.py` catch 41 of 48 planted bugs; the 7 missed are one setting that changes nothing
  and the Docker recorder, which only the real runs above exercise.
