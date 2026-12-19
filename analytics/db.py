from django.conf import settings
from sqlalchemy import create_engine


def get_analytics_engine():
    """
    Read-only SQLAlchemy engine for analysis modules, using a dedicated
    MySQL account (ANALYTICS_DB_USER/ANALYTICS_DB_PASSWORD) scoped to
    SELECT-only grants -- deliberately separate from Django's own
    full-privilege `default` DB connection, so a bug in an analysis module
    can't write to or read credential tables even running server-side.

    Uses the mysqldb dialect (mysqlclient, already a Django dependency)
    instead of adding pymysql just for this.
    """
    db = settings.DATABASES["default"]
    return create_engine(
        f"mysql+mysqldb://{settings.ANALYTICS_DB_USER}:{settings.ANALYTICS_DB_PASSWORD}"
        f"@{db['HOST']}:{db['PORT']}/{db['NAME']}"
    )
