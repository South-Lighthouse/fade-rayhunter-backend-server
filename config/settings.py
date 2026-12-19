import os
from decouple import config, Csv

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SECRET_KEY = config("SECRET_KEY")
DEBUG = config("DEBUG", default=False, cast=bool)
ALLOWED_HOSTS = config("ALLOWED_HOSTS", default="localhost", cast=Csv())

# Required when Django sits behind an SSL-terminating reverse proxy (nginx).
# Without these, Django sees all requests as HTTP and CSRF validation fails.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
CSRF_TRUSTED_ORIGINS = config("CSRF_TRUSTED_ORIGINS", default="", cast=Csv())

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "corsheaders",
    "django_extensions",
    "django_otp",
    "django_otp.plugins.otp_totp",
    "django_otp.plugins.otp_static",
    "two_factor",
    "sensors",
    "ingestion",
    "telemetry",
    "dashboard",
    "captures",
    "radio",
    "analytics",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django_otp.middleware.OTPMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [os.path.join(BASE_DIR, "templates")],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.mysql",
        "NAME": config("DB_NAME", default="fade"),
        "USER": config("DB_USER", default="fade"),
        "PASSWORD": config("DB_PASSWORD", default="changeme"),
        "HOST": config("DB_HOST", default="db"),
        "PORT": config("DB_PORT", default="3306"),
        "OPTIONS": {"charset": "utf8mb4"},
    }
}

# Dedicated, SELECT-only MySQL account for the analytics app's SQLAlchemy
# engine (analytics/db.py) -- deliberately separate from the DATABASES
# "default" connection above, which has full read/write privileges. See
# docs/analyst_db_access.md for the equivalent human-facing account this
# mirrors. Auto-provisioned by `manage.py ensure_analytics_db_user` (run
# from web's startup command, after migrate) using DB_ROOT_PASSWORD below --
# not used anywhere else, only for that one setup step.
ANALYTICS_DB_USER = config("ANALYTICS_DB_USER", default="fade_analytics")
ANALYTICS_DB_PASSWORD = config("ANALYTICS_DB_PASSWORD", default="")
DB_ROOT_PASSWORD = config("DB_ROOT_PASSWORD", default="")

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

LOGIN_URL = "two_factor:login"
TWO_FACTOR_PATCH_ADMIN = True
TWO_FACTOR_FORCE_OTP_ADMIN = True

STATIC_URL = "/static/"
STATIC_ROOT = os.path.join(BASE_DIR, "static")

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# File upload storage
UPLOAD_ROOT = config("UPLOAD_ROOT", default=os.path.join(BASE_DIR, "data", "uploads"))

# Generated radio-capture PCAPs. Deliberately separate from UPLOAD_ROOT: files
# written here must NOT be picked up by ingestion.tasks.scan_upload_directory.
RADIO_PCAP_ROOT = config("RADIO_PCAP_ROOT", default=os.path.join(BASE_DIR, "data", "radio_pcaps"))

# Path (or bare name, if on $PATH) to the qmdl2pcap binary built from
# tools/qmdl2pcap. The Docker image installs it to /usr/local/bin.
QMDL2PCAP_BIN = config("QMDL2PCAP_BIN", default="qmdl2pcap")

# Staging area for files an admin has confirmed are safe to pull off the
# server (see ingestion/archiving.py). Deliberately a separate directory
# from UPLOAD_ROOT/RADIO_PCAP_ROOT -- those stay Docker-managed and
# untouched; only this one is meant to be a host bind mount so it's
# directly scp/rsync-reachable without going through Docker.
ARCHIVE_ROOT = config("ARCHIVE_ROOT", default=os.path.join(BASE_DIR, "data", "archive"))

# Base URL shown in sensor QR codes — must end without a slash.
# Set this to the public-facing URL of this server (e.g. https://dashboard.fadeproject.org).
TELEMETRY_BASE_URL = config("TELEMETRY_BASE_URL", default="http://localhost:8000")

# Celery
REDIS_URL = config("REDIS_URL", default="redis://redis:6379/0")
CELERY_BROKER_URL = REDIS_URL
CELERY_RESULT_BACKEND = REDIS_URL
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = TIME_ZONE

FILE_SCAN_INTERVAL = config("FILE_SCAN_INTERVAL", default=30, cast=int)

# Hours of silence (no upload and no telemetry) before a sensor is flagged as
# "stale" on the monitoring dashboard. Adjustable per-request via ?stale_hours=.
SENSOR_STALE_HOURS = config("SENSOR_STALE_HOURS", default=96, cast=int)

# How often the general-log/GPS parsing pipeline looks for newly-uploaded
# monitoring sessions to process, and how many sessions it'll take per
# sensor per run (bounds a single task's runtime on a large backlog).
SESSION_PROCESSING_INTERVAL = config("SESSION_PROCESSING_INTERVAL", default=300, cast=int)
SESSION_PROCESSING_BATCH_SIZE = config("SESSION_PROCESSING_BATCH_SIZE", default=50, cast=int)

# How often the QMDL->PCAP->tshark radio pipeline looks for sessions left at
# IngestedFile.STATUS_AWAITING_FURTHER_PROCESSING by captures, and how many
# sessions it'll take per run.
RADIO_PROCESSING_INTERVAL = config("RADIO_PROCESSING_INTERVAL", default=600, cast=int)
RADIO_PROCESSING_BATCH_SIZE = config("RADIO_PROCESSING_BATCH_SIZE", default=20, cast=int)

CELERY_BEAT_SCHEDULE = {
    "scan-uploads": {
        "task": "ingestion.tasks.scan_upload_directory",
        "schedule": FILE_SCAN_INTERVAL,
    },
    "process-monitoring-sessions": {
        "task": "captures.tasks.process_pending_monitoring_sessions",
        "schedule": SESSION_PROCESSING_INTERVAL,
    },
    "process-radio-captures": {
        "task": "radio.tasks.process_pending_radio_captures",
        "schedule": RADIO_PROCESSING_INTERVAL,
    },
}

# Django REST Framework
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
        "rest_framework.authentication.BasicAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
}

CORS_ALLOWED_ORIGINS = config("CORS_ALLOWED_ORIGINS", default="", cast=Csv())

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {
        "console": {"class": "logging.StreamHandler"},
    },
    "root": {
        "handlers": ["console"],
        "level": "INFO",
    },
}
