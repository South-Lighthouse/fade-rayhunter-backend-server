import MySQLdb
from django.conf import settings
from django.core.management.base import BaseCommand

# Tables AM-01/AM-02 touch -- add more here (checking for sensitive columns
# first, same discipline as docs/analyst_db_access.md) if a future module
# needs another table.
_TABLE_GRANTS = [
    "captures_monitoringsession",
    "radio_radiocapture",
    "radio_radiopacket",
]

# Tables where only specific (non-sensitive) columns are granted.
_COLUMN_GRANTS = {
    "sensors_sensor": "id, name, slug, is_active, notes, created_at, updated_at, sensor_type_id, country_id",
    # AM-02 deliberately excludes log_entry (raw message text) and
    # latitude/longitude (coordinates) -- see docs/analytics_setup.md and
    # the AM-02 module's own README ("No log_entry, coordinates,
    # RadioPacket or writes"). line_number (AM-04) is just a within-file
    # sequence number, not sensitive -- granted.
    "captures_rayhunterlogentry": (
        "id, sensor_id, session_id, line_number, is_alert, severity, "
        "qmdl_timestamp, gps_timestamp, raw_payload"
    ),
}


class Command(BaseCommand):
    help = (
        "Idempotently creates/grants the dedicated, SELECT-only "
        "fade_analytics MySQL account that the analytics app's SQLAlchemy "
        "engine uses (analytics/db.py) -- deliberately separate from the "
        "app's own full-privilege DB user. Safe to run on every startup: "
        "CREATE USER IF NOT EXISTS + re-issuing the same GRANTs is a "
        "no-op once they're already in place. Runs after `migrate` (see "
        "docker-compose.yml's web command) specifically because the "
        "GRANTs below require the target tables to already exist -- MySQL "
        "rejects GRANT SELECT on a table that doesn't exist yet, which is "
        "also why this can't be done via MySQL's own "
        "docker-entrypoint-initdb.d first-boot scripts (those run before "
        "Django has ever migrated anything)."
    )

    def handle(self, *args, **options):
        password = settings.ANALYTICS_DB_PASSWORD
        root_password = settings.DB_ROOT_PASSWORD
        if not password or not root_password:
            self.stdout.write(self.style.WARNING(
                "ANALYTICS_DB_PASSWORD and/or DB_ROOT_PASSWORD not set -- "
                "skipping fade_analytics account setup. Analysis modules "
                "will not be runnable until both are set in .env."
            ))
            return

        db = settings.DATABASES["default"]
        db_name = db["NAME"]
        conn = MySQLdb.connect(
            host=db["HOST"], port=int(db["PORT"]), user="root", passwd=root_password
        )
        try:
            cursor = conn.cursor()
            cursor.execute(
                "CREATE USER IF NOT EXISTS 'fade_analytics'@'%%' IDENTIFIED BY %s",
                (password,),
            )
            # These GRANTs are plain (unparameterized) statements, unlike
            # the CREATE USER above -- a literal single "%" here, not "%%"
            # (MySQLdb's %%-escaping only applies when a query has %s
            # parameters to substitute; sending "%%" on an unparameterized
            # query creates a bogus two-character host string instead of
            # the wildcard host).
            for table in _TABLE_GRANTS:
                cursor.execute(
                    f"GRANT SELECT ON `{db_name}`.`{table}` TO 'fade_analytics'@'%'"
                )
            for table, columns in _COLUMN_GRANTS.items():
                cursor.execute(
                    f"GRANT SELECT ({columns}) ON `{db_name}`.`{table}` TO 'fade_analytics'@'%'"
                )
            cursor.execute("FLUSH PRIVILEGES")
            conn.commit()
        finally:
            conn.close()

        self.stdout.write(self.style.SUCCESS("fade_analytics account ready."))
