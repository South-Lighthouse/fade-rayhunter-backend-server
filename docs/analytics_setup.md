# Server-side analysis modules (AM-01+)

The `analytics` app runs data-analysis modules directly on the server,
triggered from the Django admin and queued as a Celery task -- no SSH
tunnel, no Colab, results stored in the database and shown on the sensor
dashboard. Modules so far:

- **AM-01** (`dataset_integrity`) -- dataset completeness/ingestion
  integrity. Scope: a sensor list.
- **AM-02** (`alert_analysis`) -- RayHunter alert inventory and
  classification (detection categories, diagnostics, temporal
  eligibility). Scope: a sensor list *and* an explicit monitoring window
  (`start`/`end`) plus a wider plausibility window
  (`plausible_start`/`plausible_end`) for timestamp sanity-checking --
  all four required, no defaults baked into the module itself (by its own
  design: "No fixed country, device or calendar values in production
  logic"). The trigger form asks for all four each time.
- **AM-03** (`rrc_security_analysis`) -- RRC security algorithm (cipher
  suite) inventory, compared against AM-02's RH-C03 ("null cipher")
  detections at session level to surface agreements/discrepancies between
  the two independent sources. Same scope as AM-02 (sensor list + date
  window). Internally **runs AM-02 itself** on every call (the module's
  own default, `am02_result=None`) rather than reusing a previously stored
  AM-02 `AnalysisRun` -- avoids any staleness/version-mismatch risk from
  reusing stale results, at the cost of recomputing AM-02's own work each
  time. Reuses the exact same vendored `analytics/modules/alert_analysis.py`
  as AM-02 (one copy, not duplicated -- see that file's own module
  docstring), per the module's README: "In production import a single
  shared version of AM-02, with coordinated version/taxonomy changes."
  Needed no new MySQL grants -- `radio_radiopacket`/`radio_radiocapture`
  were already whole-table granted for AM-01, which covers every column
  this module reads.
- **AM-04** (`nas_security_analysis`) -- NAS-layer security: Security Mode
  Command / null-cipher (EEA0) and Attach Reject inventories, compared
  against RayHunter's own RH-C04 structured detection events at session
  level. Different scope shape from AM-02/03: a single `cutoff` date (plus
  optional, here-omitted year bounds the module defaults sensibly from the
  cutoff's own year) rather than a four-date window, and an explicit
  `scope` (sensor-id -> country label) mapping instead of a separate
  sensor-id list. Pure pandas/numpy in-memory analysis (no shared-module
  reuse, unlike AM-03) -- the only cross-app-boundary modules so far to
  need those two as real dependencies, added to `requirements.txt`.
  **Two deliberate deviations from the vendored file**, both in our own
  glue code or a documented in-file change, not silent: (1) `ALERT_SQL`'s
  SELECT list drops `log_entry` -- never read by the module's own logic,
  and excluded for the same privacy reason as AM-02; (2) the Celery task
  renames the module's own `metrics` key to `summary` and converts every
  returned DataFrame to plain JSON-safe records (numpy ints/floats/bools,
  NaN/NaT -> `None`) before storing, since `AnalysisRun.result` is a
  JSONField and AM-04, unlike AM-01/02/03, returns real pandas DataFrames,
  not plain dicts/lists.

New modules register in `analytics/admin.py`'s `MODULE_REGISTRY` (label,
version, Celery task) and `analytics/models.py`'s `HEADLINE_METRICS`
(which two summary fields to show in the changelist/dashboard) -- adding a
module doesn't touch the generic `AnalysisRun` model, task-running, or
dashboard-rendering code.

## 1. Set two passwords in `.env` (once)

The dedicated read-only MySQL account analysis modules run through
(`fade_analytics`, used by `analytics/db.py`'s SQLAlchemy engine) is
**auto-provisioned** -- no manual SQL session needed. `web`'s startup
command (`docker-compose.yml`) runs `python manage.py
ensure_analytics_db_user` right after `migrate`, every time the container
starts. That management command is idempotent (`CREATE USER IF NOT EXISTS`
+ re-issuing the same `GRANT`s is a safe no-op once they're already in
place), so this isn't a one-time bootstrap step -- it genuinely self-heals
on every `web` restart, for both a brand-new deployment and an
already-running one.

It's deliberately a **separate** account from the app's own `fade` user
(full read/write) and from the external analyst's own account (see
`docs/analyst_db_access.md`) -- scoped to SELECT-only, on exactly the
tables AM-01 touches, so a bug in an analysis module (this one or a future
one) can never write to the database or touch credential tables, even
running server-side with no SSH tunnel involved.

All that's needed in `.env`:
```
DB_ROOT_PASSWORD=<your MySQL root password>
ANALYTICS_DB_USER=fade_analytics
ANALYTICS_DB_PASSWORD=<pick a strong password>
```
`DB_ROOT_PASSWORD` is used only transiently, by that one management
command, to issue the `CREATE USER`/`GRANT` statements -- it's the same
value already used to set `MYSQL_ROOT_PASSWORD` on the `db` service.

If a future module (AM-03+) needs another table, add it to `_TABLE_GRANTS`
(whole-table) or `_COLUMN_GRANTS` (specific columns only -- used for
`sensors_sensor` and `captures_rayhunterlogentry`, both of which have
columns no analysis module should ever read) in
`analytics/management/commands/ensure_analytics_db_user.py`, checking for
sensitive columns first (same discipline as `docs/analyst_db_access.md`) --
the next `web` restart picks it up automatically, nothing to run by hand.

**Why this isn't done via MySQL's own first-boot init scripts**
(`docker-entrypoint-initdb.d`): tested directly and confirmed MySQL
rejects `GRANT SELECT` on a table that doesn't exist yet
(`ERROR 1146: Table doesn't exist`) -- and those scripts run during the
database's own bootstrap, before Django has ever run `migrate`, so the
app's tables don't exist yet at that point. Running this as a Django
management command after `migrate` sidesteps the ordering problem
entirely, and as a bonus works identically for fresh and existing
deployments instead of only fresh ones.

**Verified** (2026-12-19, dev, via the real management command, including a
full drop-and-recreate to simulate a fresh deployment): reads against the
granted tables succeed; writes and reading `sensors_sensor.webdav_password`
are both rejected with MySQL privilege errors; a real AM-01 run against the
full dev dataset (902 sessions, 5.7M packets) completed correctly end to
end both before and after the account was recreated from scratch.

**AM-02 verified** (2026-12-30, dev): `captures_rayhunterlogentry`'s
`log_entry` and `latitude`/`longitude` columns confirmed rejected for
`fade_analytics` (`SELECT command denied ... for column`) while the
granted columns work; the vendor's own 22-test pytest suite passes
unmodified in this environment; a real run against dev's full alert
history (16 alert rows) matched an independent raw-SQL count exactly.

**AM-03 verified** (2026-12-30, dev): the vendor's own 31-test pytest
suite passes unmodified in this environment; a real run against dev's full
dataset (74,725 RRC securityModeCommand packets across 659 sessions)
matched independent raw-SQL counts exactly for both the command total and
the EEA0 (null-cipher) count. Dev's data happened to have zero EEA0
packets and zero RH-C03 alerts, so the actual cross-source comparison
logic (discrepancy detection, session overlap) wasn't exercised against
real non-trivial data here -- worth a closer look the first time it's run
against production, where a genuine overlap/discrepancy is more likely to
exist.

**AM-04 verified** (2026-12-30, dev): the vendor's own 9-test unittest
suite passes unmodified in this environment (copied into a scratch path
since test files aren't vendored into `analytics/modules/`, only the
module itself is); a real run against dev's full dataset (1,020 Security
Mode Commands, 817 Attach Rejects) matched independent raw-SQL counts
exactly for `nas_security_commands`, `attach_rejects`,
`emm19_esm33` and `eea0_commands`, and all four of the module's own
reconciliation invariants passed. Caught and fixed one real grant gap in
the process: `captures_rayhunterlogentry.line_number` (used in the
module's `ORDER BY`, needed even though not read by the Python logic
itself) wasn't in `_COLUMN_GRANTS` -- added (not sensitive, just a
within-file sequence number, unlike `log_entry`).

**Known limitation, not a bug**: AM-03 runs AM-02's queries and its own
RRC queries in separate transactions (two different `engine.connect()`
calls) -- there's no atomic snapshot across both, so on a live, actively-
ingesting deployment, a session could in principle gain new alerts between
the two. The module's own README calls this out explicitly ("No
cross-module atomic snapshot guarantee... for active deployments use an
agreed consistent snapshot or immutable session cohort") and defers it as
future work -- same spirit as AM-01's point-in-time snapshot note above,
just across two modules instead of one.

## 2. Deploy

```bash
git pull
docker compose build
docker compose up -d
docker compose exec web python manage.py migrate analytics
```
(`migrate analytics` is needed each time a module adds a migration --
AM-01 added the `AnalysisRun` table, AM-02 added its `params` field --
every subsequent restart with no new migration picks everything up
automatically since it's a normal Django migration. **Both `web` and
`worker` need the code** -- the dashboard/admin trigger runs in `web`, but
the actual analysis executes in `worker`'s Celery process; `docker compose
build`/`up -d` covers both since they share the same image, but if you
ever update code without a full rebuild, remember `worker` needs it too,
not just `web`.)

## 3. Running a module

From the sensor dashboard (`/admin/sensors/sensor/dashboard/`), the "Data
analysis" card has a **Run new analysis** link -- pick the module and
either "all active sensors" or a specific subset, submit, and it queues
immediately as a Celery task (same non-blocking pattern as archive/reclaim).
Results appear in that same card, and the full history is at
`/admin/analytics/analysisrun/`.

## Notes

- **When to run this during an active monitoring campaign vs. after it
  ends**: each run is a point-in-time snapshot (MySQL `REPEATABLE READ`) --
  sessions/captures created after a run starts simply aren't in that run,
  they'll appear in the next one. Captures still being processed
  (`status != done`) are deliberately excluded from completeness checks and
  bucketed separately (`other_status_captures`), not misreported as
  failures. During an active campaign, treat results as a rolling
  "is ingestion keeping up" signal, not a final answer -- the authoritative
  run is the one after monitoring ends and nothing new is still arriving.
  A nonzero `other_status_captures` mid-campaign is expected processing lag
  (bounded by `RADIO_PROCESSING_INTERVAL`), not a defect.
- Runtime scales with dataset size -- the current AM-01 module audits the
  full requested sensor scope in one pass. For a long-running or
  continuously-growing deployment, prefer a deliberate cadence (e.g.
  nightly) over running it as often as possible; this is a load/scheduling
  choice, not a correctness concern (reads never block ingestion writes).
- Revoke access the same way as the analyst account:
  `DROP USER 'fade_analytics'@'%';`.
