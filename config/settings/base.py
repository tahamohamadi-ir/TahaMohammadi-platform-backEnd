"""Base settings shared by all environments (P3 code-first)."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent.parent

# ADR-0032: the admin SPA is an independent project (apps/admin). Django only
# serves it when ADMIN_SPA_ROOT points at a built dist (e2e stack / transition
# fallback); production edge (Caddy) routes /admin/* to the admin container.
ADMIN_SPA_ROOT = os.environ.get("ADMIN_SPA_ROOT", "")

SECRET_KEY = "insecure-dev-key-not-for-production"
DEBUG = False
ALLOWED_HOSTS: list[str] = []

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "apps.users",
    "apps.health",
    "apps.admin",
    "apps.content",
    "apps.atlas",
    "apps.media",
    "apps.security",
    "apps.api",
    "apps.rebuild",
    "apps.composition",
    "apps.siteconfig",
    "apps.analytics",
    "apps.membership",
    "django_otp",
    "django_otp.plugins.otp_totp",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django_otp.middleware.OTPMiddleware",
    # Keeps member sessions out of staff HTML (ADR-0012). Its second-factor
    # enforcement was removed on 2026-12-05 (owner decision); ``django_otp``
    # and its middleware stay installed so the device tables and the
    # enrollment endpoints keep working and the requirement can be restored.
    "apps.security.mfa.MFAEnforcementMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "apps.security.middleware.AuditMiddleware",
    "apps.security.middleware.LoginRateLimitMiddleware",
    "apps.security.middleware.AdminOpenAPIGateMiddleware",
    "apps.security.middleware.NoIndexMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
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

AUTH_USER_MODEL = "users.User"
# Django staff HTML + preview use /staff/login/; SPA primary UX is /admin/login/.
LOGIN_URL = "/staff/login/"
LOGIN_REDIRECT_URL = "/admin/"

REBUILD_TRIGGER_ENABLED = False

# Learning v2 B1-07: ask GitHub to rebuild the public site after a course or
# lesson is published or unpublished. No token -> no dispatch (local, tests).
SITE_BUILD_DISPATCH = {
    "owner": os.environ.get("SITE_BUILD_DISPATCH_OWNER", "tahamohamadi-ir"),
    "repo": os.environ.get(
        "SITE_BUILD_DISPATCH_REPO", "TahaMohammadi-platform-FrontEnd-publicSite"
    ),
    "workflow": "deploy-production.yml",
    "token": os.environ.get("SITE_BUILD_DISPATCH_TOKEN", ""),
}
# Courses repo sync: the courses repo's workflow sends each course bundle to
# POST /api/learning/bundle-sync with this bearer token. Empty -> endpoint off.
LEARNING_SYNC_TOKEN = os.environ.get("LEARNING_SYNC_TOKEN", "")
REBUILD_TRIGGER_SECRET = ""
REBUILD_SCRIPT_PATH = ""
# A03: standalone product-runner dispatch (Infra/staging/rebuild-product.py).
# List of argv parts; the job UUID is appended. Empty disables runner dispatch
# (the job stays queued for an explicit operator invocation).
PUBLICATION_RUNNER_ARGV: list = []

# Admin feature flags (S4) — default off; enable via env / settings override.
FEATURE_ADMIN_BULK_ARCHIVE = False

# Public preview share tokens (DEFER-0016). Falls back to SECRET_KEY when unset.
PREVIEW_SHARE_SECRET = ""
PREVIEW_SHARE_TTL_SECONDS = 900

# ADR-0012 member accounts. The links mailed to members point at the public
# site's account pages; an empty base makes them relative, which is wrong in a
# mail, so production must set it.
MEMBER_ACCOUNT_BASE_URL = os.environ.get("MEMBER_ACCOUNT_BASE_URL", "https://tahamohamadi.ir")
# Close member self-registration without a deploy (staff invite only).
MEMBER_REGISTRATION_OPEN = os.environ.get("MEMBER_REGISTRATION_OPEN", "true").lower() == "true"

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 12},
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

# ADR-0022 allowlist (docs/editor contract). Storage is TextField; sanitizer is
# apps.content.html_sanitize.
RICHTEXT_ALLOWED_FEATURES = [
    "h2",
    "h3",
    "h4",
    "bold",
    "italic",
    "ol",
    "ul",
    "link",
    "document-link",
    "hr",
    "blockquote",
    "code",
]

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

OTP_TOTP_ISSUER = os.environ.get("OTP_TOTP_ISSUER", "tahamohamadi.ir")
OTP_EMAIL_SENDER = os.environ.get("OTP_EMAIL_SENDER", "noreply@tahamohamadi.ir")

# Outbound email (contact form). All env-driven; empty EMAIL_HOST means the
# contact endpoint answers 503 honestly instead of pretending to send.
EMAIL_HOST = os.environ.get("EMAIL_HOST", "")
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = os.environ.get("EMAIL_USE_TLS", "true").lower() == "true"
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "noreply@tahamohamadi.ir")
# Recipient override for contact messages; falls back to SiteSettings.contact_email.
CONTACT_FORM_TO = os.environ.get("CONTACT_FORM_TO", "")
