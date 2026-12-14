"""
Django settings for zecpath project (production-ready for Render).

Everything environment-specific comes from environment variables.
Locally they are read from .env; on Render set them in the dashboard.
"""

import os
import sys
from datetime import timedelta
from pathlib import Path

import dj_database_url
import environ
from celery.schedules import crontab

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env(
    DEBUG=(bool, False),
)
environ.Env.read_env(BASE_DIR / ".env")

# ---------------------------------------------------------------------------
# Core
# ---------------------------------------------------------------------------

SECRET_KEY = env("SECRET_KEY")
DEBUG = env("DEBUG")

# Render sets RENDER_EXTERNAL_HOSTNAME (e.g. zecpath-web.onrender.com) itself.
RENDER_EXTERNAL_HOSTNAME = env("RENDER_EXTERNAL_HOSTNAME", default="")

ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=[])
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])

if RENDER_EXTERNAL_HOSTNAME:
    ALLOWED_HOSTS.append(RENDER_EXTERNAL_HOSTNAME)
    CSRF_TRUSTED_ORIGINS.append(f"https://{RENDER_EXTERNAL_HOSTNAME}")

if DEBUG and not ALLOWED_HOSTS:
    ALLOWED_HOSTS = ["localhost", "127.0.0.1"]

# ---------------------------------------------------------------------------
# Third-party credentials
# Required ones have no default, so a missing value fails at startup.
# Optional integrations default to "" so the app still boots without them.
# ---------------------------------------------------------------------------

GEMINI_API_KEY = env("GEMINI_API_KEY")

OPENAI_API_KEY = env("OPENAI_API_KEY", default="")

TWILIO_ACCOUNT_SID = env("TWILIO_ACCOUNT_SID", default="")
TWILIO_AUTH_TOKEN = env("TWILIO_AUTH_TOKEN", default="")
TWILIO_PHONE_NUMBER = env("TWILIO_PHONE_NUMBER", default="")

RAZORPAY_WEBHOOK_SECRET = env("RAZORPAY_WEBHOOK_SECRET", default="")
RAZORPAY_KEY_ID = env("RAZORPAY_KEY_ID", default="")
RAZORPAY_KEY_SECRET = env("RAZORPAY_KEY_SECRET", default="")

VONAGE_APPLICATION_ID = env("VONAGE_APPLICATION_ID", default="")
VONAGE_PRIVATE_KEY_PATH = env("VONAGE_PRIVATE_KEY_PATH", default="")
VONAGE_FROM_NUMBER = env("VONAGE_FROM_NUMBER", default="")
VONAGE_LANGUAGE = env("VONAGE_LANGUAGE", default="en-IN")

EXOTEL_ACCOUNT_SID = env("EXOTEL_ACCOUNT_SID", default="")
EXOTEL_API_KEY = env("EXOTEL_API_KEY", default="")
EXOTEL_API_TOKEN = env("EXOTEL_API_TOKEN", default="")
EXOTEL_BASE_URL = env("EXOTEL_BASE_URL", default="https://api.in.exotel.com")
EXOTEL_CALLER_ID = env("EXOTEL_CALLER_ID", default="")

# ---------------------------------------------------------------------------
# Cloud storage (Supabase S3-compatible)
# ---------------------------------------------------------------------------

AWS_ACCESS_KEY_ID = env("AWS_ACCESS_KEY_ID")
AWS_SECRET_ACCESS_KEY = env("AWS_SECRET_ACCESS_KEY")
AWS_STORAGE_BUCKET_NAME = env("AWS_STORAGE_BUCKET_NAME", default="resumes")
AWS_S3_REGION_NAME = env("AWS_S3_REGION_NAME", default="ap-south-1")
AWS_S3_ENDPOINT_URL = env("AWS_S3_ENDPOINT_URL")

AWS_S3_ADDRESSING_STYLE = "path"   # required for Supabase S3 endpoints
AWS_S3_SIGNATURE_VERSION = "s3v4"  # required for temporary signed URLs
AWS_DEFAULT_ACL = None             # private bucket policy
AWS_S3_FILE_OVERWRITE = False
AWS_QUERYSTRING_AUTH = True        # temporary signed access URLs
AWS_QUERYSTRING_EXPIRE = 300       # 5 minutes

STORAGES = {
    "default": {
        "BACKEND": "storages.backends.s3.S3Storage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}

# ---------------------------------------------------------------------------
# Applications
# ---------------------------------------------------------------------------

INSTALLED_APPS = [
    "daphne",

    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # channels
    "channels",
    # third party apps
    "rest_framework",
    "rest_framework_simplejwt",
    "rest_framework_simplejwt.token_blacklist",
    "django_filters",
    # local apps
    "apps.users",
    "apps.jobs",
    "apps.applications",
    "apps.payments",
    "drf_spectacular",
    "django_celery_results",
    "django_celery_beat",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "apps.payments.middleware.SubscriptionEnforcementMiddleware",
]

# django-silk profiles every request and stores it in the database.
# Keep it to local development; if urls.py includes silk.urls, wrap that
# include in `if settings.ENABLE_SILK:` too.
ENABLE_SILK = env.bool("ENABLE_SILK", default=DEBUG)
if ENABLE_SILK:
    INSTALLED_APPS.append("silk")
    MIDDLEWARE.insert(0, "silk.middleware.SilkyMiddleware")

ROOT_URLCONF = "zecpath.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "zecpath.wsgi.application"
ASGI_APPLICATION = "zecpath.asgi.application"

# ---------------------------------------------------------------------------
# Static / media
# ---------------------------------------------------------------------------

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

# ---------------------------------------------------------------------------
# Django REST framework / JWT
# ---------------------------------------------------------------------------

REST_FRAMEWORK = {
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ),
    "EXCEPTION_HANDLER": "apps.users.exceptions.standardized_exception_handler",
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 5,
    "DEFAULT_FILTER_BACKENDS": (
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ),
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": "60/minute",
        "user": "120/minute",
        "ai_report": "10/day",
        "login": "5/minute",
    },
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Zecpath AI Job Portal API",
    "DESCRIPTION": (
        "REST API documentation for Zecpath: Authentication, Jobs, "
        "AI Interviews, Resume Parsing, and Razorpay Payments."
    ),
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    "SECURITY": [{"BearerAuth": []}],
    "APPEND_COMPONENTS": {
        "securitySchemes": {
            "BearerAuth": {
                "type": "http",
                "scheme": "bearer",
                "bearerFormat": "JWT",
            }
        }
    },
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=15),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
    "ROTATE_REFRESH_TOKEN": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "UPDATE_LAST_LOGIN": True,
    "ALGORITHM": "HS256",
    "SIGNING_KEY": SECRET_KEY,
    "AUTH_HEADER_TYPES": ("Bearer",),
}

# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

DATABASE_URL = env("DATABASE_URL")
IS_LOCAL_DB = "localhost" in DATABASE_URL or "127.0.0.1" in DATABASE_URL

# Persistent connections and ASGI do not mix well: Channels runs database code
# in worker threads, and each thread would keep its own idle connection open.
# 0 closes the connection after every request. Raise it only if you also use
# a connection pooler.
DB_CONN_MAX_AGE = env.int("DB_CONN_MAX_AGE", default=0)

DATABASES = {
    "default": dj_database_url.config(
        default=DATABASE_URL,
        conn_max_age=DB_CONN_MAX_AGE,
        conn_health_checks=True,
        ssl_require=not IS_LOCAL_DB,
    )
}

# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------

AUTH_USER_MODEL = "users.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# ---------------------------------------------------------------------------
# Internationalization
# ---------------------------------------------------------------------------

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

# ---------------------------------------------------------------------------
# Email
# ---------------------------------------------------------------------------

EMAIL_BACKEND = env("EMAIL_BACKEND", default="django.core.mail.backends.smtp.EmailBackend")
EMAIL_HOST = env("EMAIL_HOST", default="smtp.gmail.com")
EMAIL_PORT = env.int("EMAIL_PORT", default=587)
EMAIL_USE_TLS = env.bool("EMAIL_USE_TLS", default=True)
EMAIL_HOST_USER = env("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", default="")
DEFAULT_FROM_EMAIL = env(
    "DEFAULT_FROM_EMAIL", default=EMAIL_HOST_USER or "noreply@zecpath.local"
)

PUBLIC_BASE_URL = env("PUBLIC_BASE_URL", default="")

# ---------------------------------------------------------------------------
# Redis / Celery / cache
# On Render, REDIS_URL comes from the Key Value instance (see render.yaml).
# ---------------------------------------------------------------------------

REDIS_URL = env("REDIS_URL", default="redis://127.0.0.1:6379/1")

CELERY_TASK_ALWAYS_EAGER = False
CELERY_BROKER_URL = REDIS_URL

# Upstash gives a rediss:// (TLS) URL. Celery refuses such a URL unless it is
# told how to verify the certificate, so say it here. Verification stays ON.
if REDIS_URL.startswith("rediss://"):
    import ssl as _ssl

    CELERY_BROKER_USE_SSL = {"ssl_cert_reqs": _ssl.CERT_REQUIRED}
CELERY_RESULT_BACKEND = "django-db"
CELERY_ACCEPT_CONTENT = ["application/json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = "Asia/Kolkata"

CELERY_BEAT_SCHEDULE = {
    # Run application automation every 5 minutes
    "run-application-automation": {
        "task": "apps.jobs.tasks.run_application_automation",
        "schedule": crontab(minute="*/5"),
    },
    # Check upcoming interviews every 5 minutes
    "process-interview-reminders": {
        "task": "apps.jobs.tasks.process_interview_reminders",
        "schedule": crontab(minute="*/5"),
    },
}

# Emailing each candidate their link shortly before the interview.
# Celery workers poll Redis all day, and Upstash's free plan allows only 500K
# commands a month, so by default this runs as a small loop inside the web
# service (see link_scheduler.py) and costs Redis nothing. Set
# RUN_LINK_SCHEDULER=False and use the Celery entry instead if you prefer.
RUN_LINK_SCHEDULER = env.bool("RUN_LINK_SCHEDULER", default=True)

if not RUN_LINK_SCHEDULER:
    CELERY_BEAT_SCHEDULE["send-interview-links"] = {
        "task": "apps.jobs.tasks.send_due_interview_links",
        "schedule": crontab(minute="*"),
    }

if "test" in sys.argv:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "zecpath-test-cache",
        }
    }
else:
    CACHES = {
        "default": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": REDIS_URL,
            "OPTIONS": {
                "CLIENT_CLASS": "django_redis.client.DefaultClient",
                "IGNORE_EXCEPTIONS": True,
                "SOCKET_CONNECT_TIMEOUT": 5,
                "SOCKET_TIMEOUT": 5,
            },
        }
    }

DJANGO_REDIS_IGNORE_EXCEPTIONS = True

# ---------------------------------------------------------------------------
# Channels (WebSockets)
# The interview consumer does not use groups, so the in-memory layer is enough
# for one web instance. Set CHANNEL_REDIS_URL only if other code of yours uses
# group_send / channel_layer.send across processes.
# ---------------------------------------------------------------------------

CHANNEL_REDIS_URL = env("CHANNEL_REDIS_URL", default="")

if CHANNEL_REDIS_URL:
    CHANNEL_LAYERS = {
        "default": {
            "BACKEND": "channels_redis.core.RedisChannelLayer",
            "CONFIG": {"hosts": [CHANNEL_REDIS_URL]},
        },
    }
else:
    CHANNEL_LAYERS = {
        "default": {"BACKEND": "channels.layers.InMemoryChannelLayer"},
    }

# ---------------------------------------------------------------------------
# AI interview
# ---------------------------------------------------------------------------

# Generated speech is short-lived. On Render the container disk is wiped on
# every deploy/restart, which is fine for these files. To keep them, attach a
# persistent disk and point this at its mount path (e.g. /var/data/interviews).
AI_INTERVIEW_AUDIO_DIR = Path(
    env("AI_INTERVIEW_AUDIO_DIR", default=str(BASE_DIR / "media" / "ai_interviews"))
)

AI_INTERVIEW_INVITATION_SALT = "jobs.ai_interview.invitation"

# How long a signed link stays valid after it is created. The link is created
# only INTERVIEW_LINK_LEAD_MINUTES before the interview, so 48 hours is plenty.
# The real access control is the scheduled time window stored on the session.
AI_INTERVIEW_INVITATION_MAX_AGE = env.int(
    "AI_INTERVIEW_INVITATION_MAX_AGE", default=60 * 60 * 48
)

# Where the link in the email points. Django itself serves the candidate page
# at /interview/, so locally this is http://localhost:8000/interview/ and on
# Render it is https://<your-service>.onrender.com/interview/ . Point it at
# your own frontend later if you build one.
AI_INTERVIEW_FRONTEND_URL = env(
    "AI_INTERVIEW_FRONTEND_URL", default="http://localhost:8000/interview/"
)

# Overall time limit for one interview, enforced by the WebSocket consumer.
INTERVIEW_MAX_MINUTES = env.int("INTERVIEW_MAX_MINUTES", default=45)

# The personal link is emailed this many minutes before the start
# (the confirmation with the time goes out when the interview is scheduled).
INTERVIEW_LINK_LEAD_MINUTES = env.int("INTERVIEW_LINK_LEAD_MINUTES", default=30)

# Scheduled interviews: the candidate may join from (start - early) until
# (start + grace). Once started, they can reconnect until the time limit.
INTERVIEW_JOIN_EARLY_MINUTES = env.int("INTERVIEW_JOIN_EARLY_MINUTES", default=10)
INTERVIEW_JOIN_GRACE_MINUTES = env.int("INTERVIEW_JOIN_GRACE_MINUTES", default=60)

# Timezone used in emails, and for times sent without an offset.
INTERVIEW_DISPLAY_TZ = env("INTERVIEW_DISPLAY_TZ", default="Asia/Kolkata")

# ---------------------------------------------------------------------------
# Logging: console only. Render collects stdout/stderr, and the container
# disk is not persistent, so log files would just be lost.
# ---------------------------------------------------------------------------

LOG_LEVEL = env("LOG_LEVEL", default="INFO")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "simple": {
            "format": "{levelname} {asctime} {name} - {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "simple",
        },
    },
    # The root logger also covers apps.jobs, voice_engine, etc.
    "root": {"handlers": ["console"], "level": LOG_LEVEL},
    "loggers": {
        "django": {
            "handlers": ["console"],
            "level": LOG_LEVEL,
            "propagate": False,
        },
        "zecpath.ai": {
            "handlers": ["console"],
            "level": LOG_LEVEL,
            "propagate": False,
        },
        "zecpath.security": {
            "handlers": ["console"],
            "level": "WARNING",
            "propagate": False,
        },
    },
}

# ---------------------------------------------------------------------------
# HTTPS / security (production only)
# ---------------------------------------------------------------------------

if not DEBUG:
    SECURE_SSL_REDIRECT = True
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")  # Render's proxy
    SECURE_REDIRECT_EXEMPT = [r"^healthz$"]  # health check must not be redirected
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    X_FRAME_OPTIONS = "DENY"