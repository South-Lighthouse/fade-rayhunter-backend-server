# Server-side analysis modules (AM-01+)

The `analytics` app runs data-analysis modules (starting with AM-01, dataset
completeness/integrity) directly on the server, triggered from the Django
admin and queued as a Celery task -- no SSH tunnel, no Colab, results stored
in the database and shown on the sensor dashboard.

## 1. Create the dedicated read-only MySQL account (once)

Analysis modules run through their own SQLAlchemy engine
(`analytics/db.py`), using a MySQL account separate from the app's own
`fade` user -- deliberately scoped to SELECT-only, so a bug in an analysis
module (this one or a future one) can never write to the database or touch
credential tables, even running server-side with no SSH tunnel involved.

This mirrors the external analyst's own account (see
`docs/analyst_db_access.md`) but is a **separate** account -- don't reuse
`analyst`'s credentials for this. Keeping them separate means revoking one
never affects the other, and MySQL's own connection logs tell you whether a
query came from the server itself or from an external analyst.

```bash
docker compose exec db mysql -u root -p
```
```sql
CREATE USER 'fade_analytics'@'%' IDENTIFIED BY '<pick a strong password>';

GRANT SELECT ON fade.captures_monitoringsession TO 'fade_analytics'@'%';
GRANT SELECT ON fade.radio_radiocapture TO 'fade_analytics'@'%';
GRANT SELECT ON fade.radio_radiopacket TO 'fade_analytics'@'%';
GRANT SELECT (id, name, slug, is_active, notes, created_at, updated_at, sensor_type_id, country_id)
  ON fade.sensors_sensor TO 'fade_analytics'@'%';

FLUSH PRIVILEGES;
```
This is exactly what AM-01 touches -- nothing more. If a future module
(AM-02+) needs another table, add it here deliberately, checking for
sensitive columns first (same discipline as `docs/analyst_db_access.md`).
`'%'` is fine: this account is only ever reached from `localhost` inside the
`db` container's own network, by the `web`/`worker` containers -- it's never
exposed externally.

**Verified** (2026-12-19, dev): reads against the granted tables succeed;
`DELETE` and reading `sensors_sensor.webdav_password` are both rejected with
MySQL privilege errors; a real AM-01 run against the full dev dataset
(902 sessions, 5.7M packets) completed correctly end to end.

## 2. Add the credentials to `.env`

```
ANALYTICS_DB_USER=fade_analytics
ANALYTICS_DB_PASSWORD=<the password from step 1>
```
Then `docker compose up -d web worker` to pick them up (no rebuild needed
for a `.env`-only change, but this feature's *code* does need the usual
`docker compose build && docker compose up -d` the first time it's
deployed, since it's new Python/template files + a new dependency
(`SQLAlchemy`) + a migration).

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
