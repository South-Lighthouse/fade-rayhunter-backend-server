# Server-side analysis modules (AM-01+)

The `analytics` app runs data-analysis modules (starting with AM-01, dataset
completeness/integrity) directly on the server, triggered from the Django
admin and queued as a Celery task -- no SSH tunnel, no Colab, results stored
in the database and shown on the sensor dashboard.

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

If a future module (AM-02+) needs another table, add it to
`_TABLE_GRANTS`/`_SENSOR_COLUMNS` in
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

## 2. Deploy

```bash
git pull
docker compose build
docker compose up -d
docker compose exec web python manage.py migrate analytics
```
(The `migrate analytics` is only needed the very first time this feature
is deployed, to create the `AnalysisRun` table -- every subsequent restart
picks it up automatically since it's a normal Django migration.)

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
