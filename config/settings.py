"""Django settings for WESKA INK. Secrets and deploy-specific values come from env."""
import os
import sys
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def env_bool(name, default=False):
    return os.environ.get(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def env_int(name, default):
    """Integer setting; an empty value (a variable created blank in Coolify) means the default."""
    value = os.environ.get(name, "").strip()
    if not value:
        return default
    try:
        return int(value)
    except ValueError:
        raise ImproperlyConfigured(f"{name} doit être un nombre entier (reçu « {value} »).") from None


DEBUG = env_bool("DJANGO_DEBUG", True)
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    if not DEBUG:
        raise ImproperlyConfigured("DJANGO_SECRET_KEY doit être défini lorsque DJANGO_DEBUG=False.")
    SECRET_KEY = "dev-only-change-me-weska-ink"
elif not DEBUG and SECRET_KEY.strip().lower() in {"change-me-before-deploy", "dev-only-change-me-weska-ink"}:
    raise ImproperlyConfigured("Remplace la valeur d'exemple de DJANGO_SECRET_KEY avant le déploiement.")
ALLOWED_HOSTS = [host.strip() for host in os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if host.strip()]
CSRF_TRUSTED_ORIGINS = [origin.strip() for origin in os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",") if origin.strip()]

INSTALLED_APPS = [
    "jazzmin",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.sitemaps",
    "django.forms",
    "axes",
    "django_htmx",
    "backoffice",
    "core",
    "catalog",
    "inventory",
    "orders",
    "billing",
    "customer_portal",
    "payments",
    "pos",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "axes.middleware.AxesMiddleware",
    "django_htmx.middleware.HtmxMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "core.idle.StaffIdleTimeoutMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {
        "context_processors": [
            "django.template.context_processors.debug",
            "django.template.context_processors.request",
            "django.contrib.auth.context_processors.auth",
            "django.contrib.messages.context_processors.messages",
            "core.context_processors.store_context",
            "backoffice.context_processors.management_counters",
        ],
    },
}]

WSGI_APPLICATION = "config.wsgi.application"
DATABASE_URL = os.environ.get("DATABASE_URL") or f"sqlite:///{BASE_DIR / 'db.sqlite3'}"
DATABASES = {"default": dj_database_url.parse(DATABASE_URL, conn_max_age=600)}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
AUTHENTICATION_BACKENDS = [
    "axes.backends.AxesStandaloneBackend",
    "django.contrib.auth.backends.ModelBackend",
]
AXES_FAILURE_LIMIT = 5
AXES_COOLOFF_TIME = 1
AXES_RESET_ON_SUCCESS = True
AXES_LOCKOUT_PARAMETERS = [["username", "ip_address"]]
# Header carrying the visitor's address, set by the CDN in front of the site (Cloudflare:
# "CF-Connecting-IP"). Only safe when the server accepts connections from that CDN alone; see
# core/client_ip.py. Takes precedence over WESKA_TRUSTED_PROXY_COUNT.
WESKA_CLIENT_IP_HEADER = os.environ.get("WESKA_CLIENT_IP_HEADER", "").strip()
if WESKA_CLIENT_IP_HEADER:
    AXES_CLIENT_IP_CALLABLE = "core.client_ip.client_ip"
# Behind a reverse proxy every request comes from the proxy's address. Set the number of
# trusted proxies in front of the app (1 for Caddy/Traefik, platform-specific otherwise) so
# axes reads the client address from X-Forwarded-For instead of locking accounts globally.
WESKA_TRUSTED_PROXY_COUNT = env_int("WESKA_TRUSTED_PROXY_COUNT", 0)
if WESKA_TRUSTED_PROXY_COUNT:
    AXES_IPWARE_PROXY_COUNT = WESKA_TRUSTED_PROXY_COUNT
    AXES_IPWARE_META_PRECEDENCE_ORDER = ["HTTP_X_FORWARDED_FOR", "REMOTE_ADDR"]

LANGUAGE_CODE = "fr-fr"
TIME_ZONE = "America/Cayenne"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": (
            "whitenoise.storage.CompressedManifestStaticFilesStorage"
            if not DEBUG
            else "django.contrib.staticfiles.storage.StaticFilesStorage"
        ),
    },
}
AWS_STORAGE_BUCKET_NAME = os.environ.get("AWS_STORAGE_BUCKET_NAME", "")
AWS_S3_REGION_NAME = os.environ.get("AWS_S3_REGION_NAME", "")
AWS_S3_ENDPOINT_URL = os.environ.get("AWS_S3_ENDPOINT_URL", "") or None
AWS_S3_CUSTOM_DOMAIN = os.environ.get("AWS_S3_CUSTOM_DOMAIN", "") or None
AWS_QUERYSTRING_AUTH = env_bool("AWS_QUERYSTRING_AUTH", True)
if AWS_STORAGE_BUCKET_NAME:
    INSTALLED_APPS.append("storages")
    STORAGES["default"] = {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {
            "bucket_name": AWS_STORAGE_BUCKET_NAME,
            "region_name": AWS_S3_REGION_NAME or None,
            "endpoint_url": AWS_S3_ENDPOINT_URL,
            "custom_domain": AWS_S3_CUSTOM_DOMAIN,
            "querystring_auth": AWS_QUERYSTRING_AUTH,
            "default_acl": None,
            "file_overwrite": False,
        },
    }
# Uploaded files. In production they are served by the dedicated "media" service on its own
# domain (e.g. https://media.example.com/), or by S3 when AWS_STORAGE_BUCKET_NAME is set.
MEDIA_URL = os.environ.get("WESKA_MEDIA_URL", "/media/").rstrip("/") + "/"
MEDIA_ROOT = BASE_DIR / "media"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LOGIN_URL = "backoffice:login"
# Team accounts are signed out after this many seconds without activity (0 disables it).
WESKA_STAFF_IDLE_TIMEOUT = env_int("WESKA_STAFF_IDLE_TIMEOUT_SECONDS", 15 * 60)
# Password reset links stay valid 2 hours (Django's default is 3 days).
PASSWORD_RESET_TIMEOUT = 2 * 3600
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = not DEBUG and env_bool("DJANGO_SECURE_SSL_REDIRECT", True)
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SECURE_HSTS_SECONDS = 31536000 if not DEBUG else 0
SECURE_HSTS_INCLUDE_SUBDOMAINS = not DEBUG
SECURE_HSTS_PRELOAD = not DEBUG
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True

EMAIL_BACKEND = os.environ.get("EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend" if DEBUG else "django.core.mail.backends.smtp.EmailBackend")
# Default: the Hostinger mailbox contact@weska-ink.fr, implicit TLS on port 465.
# For STARTTLS on 587 set EMAIL_PORT=587, EMAIL_USE_SSL=False, EMAIL_USE_TLS=True.
EMAIL_HOST = os.environ.get("EMAIL_HOST", "smtp.hostinger.com")
EMAIL_PORT = env_int("EMAIL_PORT", 465)
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "contact@weska-ink.fr")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_SSL = env_bool("EMAIL_USE_SSL", EMAIL_PORT == 465)
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", not EMAIL_USE_SSL)
if EMAIL_USE_SSL and EMAIL_USE_TLS:
    raise ImproperlyConfigured("EMAIL_USE_SSL (port 465) et EMAIL_USE_TLS (port 587) ne peuvent pas être activés ensemble.")
# Seconds before an unreachable SMTP server counts as a failure (the worker retries it).
EMAIL_TIMEOUT = env_int("EMAIL_TIMEOUT", 20)
DEFAULT_CHARSET = "utf-8"
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "WESKA INK <contact@weska-ink.fr>")
SERVER_EMAIL = os.environ.get("SERVER_EMAIL", EMAIL_HOST_USER or "contact@weska-ink.fr")
WESKA_SITE_URL = os.environ.get("WESKA_SITE_URL", "http://127.0.0.1:8000").rstrip("/")
# "immediate": send right after the transaction commits (development, no worker).
# "worker": leave e-mails to the background scheduler (production with the worker service).
WESKA_EMAIL_DELIVERY = os.environ.get("WESKA_EMAIL_DELIVERY", "immediate").strip().lower()
if WESKA_EMAIL_DELIVERY not in {"immediate", "worker"}:
    raise ImproperlyConfigured("WESKA_EMAIL_DELIVERY doit valoir « immediate » ou « worker ».")
WESKA_JOB_INTERVALS = {
    "expire_reservations": env_int("WESKA_JOB_EXPIRE_RESERVATIONS_SECONDS", 300),
    "send_notification_emails": env_int("WESKA_JOB_SEND_EMAILS_SECONDS", 60),
    "purge_personal_data": env_int("WESKA_JOB_PURGE_SECONDS", 24 * 3600),
    # Run by the separate "backup" container; only monitored here.
    "backup": env_int("WESKA_BACKUP_INTERVAL_SECONDS", 24 * 3600),
}
# Set to False where backups are handled outside the stack (e.g. a managed database).
WESKA_MONITOR_BACKUPS = env_bool("WESKA_MONITOR_BACKUPS", not DEBUG)
WESKA_RELEASE = os.environ.get("WESKA_RELEASE", "dev")
# Optional shared secret giving monitoring tools the detailed /sante/ report.
WESKA_HEALTH_TOKEN = os.environ.get("WESKA_HEALTH_TOKEN", "")
WESKA_ADMIN_EMAILS = [email.strip() for email in os.environ.get("WESKA_ADMIN_EMAILS", "").split(",") if email.strip()]

# Cloudflare Turnstile (bot check on public forms). Empty keys disable it (development, tests).
# Cloudflare test keys: site 1x00000000000000000000AA / secret 1x0000000000000000000000000000000AA.
TURNSTILE_SITE_KEY = os.environ.get("TURNSTILE_SITE_KEY", "").strip()
TURNSTILE_SECRET_KEY = os.environ.get("TURNSTILE_SECRET_KEY", "").strip()
TURNSTILE_TIMEOUT = env_int("TURNSTILE_TIMEOUT", 8)
# "always": the Cloudflare box is always shown (it ticks itself for most visitors);
# "interaction-only": hidden unless Cloudflare needs the visitor to click.
TURNSTILE_APPEARANCE = os.environ.get("TURNSTILE_APPEARANCE", "always").strip().lower()
if TURNSTILE_APPEARANCE not in {"always", "interaction-only"}:
    raise ImproperlyConfigured("TURNSTILE_APPEARANCE doit valoir « always » ou « interaction-only ».")
if bool(TURNSTILE_SITE_KEY) != bool(TURNSTILE_SECRET_KEY):
    raise ImproperlyConfigured("TURNSTILE_SITE_KEY et TURNSTILE_SECRET_KEY se renseignent ensemble.")
if DEBUG:
    # Development: no bot check. Production keys only work on the domains declared at
    # Cloudflare, and the server-side check needs Cloudflare reachable from the machine, so on
    # localhost every protected form (logins included) would be refused. Production (DEBUG
    # off) keeps the keys from the environment.
    TURNSTILE_SITE_KEY = TURNSTILE_SECRET_KEY = ""

STRIPE_SECRET_KEY = os.environ.get("STRIPE_SECRET_KEY", "")
STRIPE_PUBLISHABLE_KEY = os.environ.get("STRIPE_PUBLISHABLE_KEY", "")
STRIPE_WEBHOOK_SECRET = os.environ.get("STRIPE_WEBHOOK_SECRET", "")
WESKA_PICKUP_INSTRUCTIONS = os.environ.get("WESKA_PICKUP_INSTRUCTIONS", "Les informations de retrait seront communiquées après validation de la commande.")
POS_PAYMENT_METHODS = [value.strip().upper() for value in os.environ.get("WESKA_POS_PAYMENT_METHODS", "CASH,CARD").split(",") if value.strip()]

TESTING = sys.argv[1:2] == ["test"]
LOG_FORMAT = os.environ.get("DJANGO_LOG_FORMAT", "text").strip().lower()
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "text": {"format": "{levelname} {asctime} {name}: {message}", "style": "{"},
        "json": {"()": "core.logging.JsonFormatter"},
    },
    "handlers": {"console": {
        "class": "logging.StreamHandler",
        "formatter": "json" if LOG_FORMAT == "json" else "text",
        "level": "CRITICAL" if TESTING else "NOTSET",
    }},
    "root": {"handlers": ["console"], "level": "CRITICAL" if TESTING else os.environ.get("DJANGO_LOG_LEVEL", "INFO")},
    "loggers": {"axes": {"level": os.environ.get("AXES_LOG_LEVEL", "WARNING")}},
}

# Error tracking (Sentry or a compatible service such as GlitchTip). Disabled without a DSN.
SENTRY_DSN = os.environ.get("SENTRY_DSN", "")
if SENTRY_DSN and not TESTING:
    import sentry_sdk

    sentry_sdk.init(
        dsn=SENTRY_DSN,
        environment=os.environ.get("SENTRY_ENVIRONMENT", "production" if not DEBUG else "development"),
        release=os.environ.get("WESKA_RELEASE") or None,
        traces_sample_rate=float(os.environ.get("SENTRY_TRACES_SAMPLE_RATE", "").strip() or 0),
        send_default_pii=False,
    )

JAZZMIN_SETTINGS = {
    "site_title": "WESKA INK",
    "site_header": "WESKA INK",
    "site_brand": "WESKA INK",
    "welcome_sign": "Administration technique WESKA INK",
    "copyright": "WESKA INK",
    "search_model": ["orders.Order", "orders.Customer", "catalog.Product"],
    "topmenu_links": [
        {"name": "Espace de gestion", "url": "backoffice:dashboard"},
        {"name": "Boutique", "url": "home", "new_window": True},
    ],
    "show_ui_builder": False,
    "related_modal_active": True,
}
