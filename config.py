"""Application configuration, loaded from environment variables / .env."""
import os
import re
import secrets
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

INSTANCE_DIR = BASE_DIR / "instance"
UPLOAD_DIR = BASE_DIR / "uploads"


def _bool(name, default=False):
    val = os.getenv(name)
    if val is None or val == "":
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


def _int(name, default):
    try:
        return int(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


def _persistent_secret_key():
    """Use SECRET_KEY from .env, or create one once and keep it in instance/.

    The key must stay stable: it signs sessions and unsubscribe links, and
    (unless ENCRYPTION_KEY is set) protects stored SMTP passwords.
    """
    value = (os.getenv("SECRET_KEY") or "").strip()
    if value and not value.startswith("change-me"):
        return value
    INSTANCE_DIR.mkdir(exist_ok=True)
    key_file = INSTANCE_DIR / "secret_key"
    if key_file.exists():
        return key_file.read_text(encoding="utf-8").strip()
    value = secrets.token_hex(32)
    key_file.write_text(value, encoding="utf-8")
    return value


class Config:
    SECRET_KEY = _persistent_secret_key()
    ENCRYPTION_KEY = (os.getenv("ENCRYPTION_KEY") or "").strip() or None

    # MySQL
    DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
    DB_PORT = _int("DB_PORT", 3306)
    DB_USER = os.getenv("DB_USER", "root")
    DB_PASSWORD = os.getenv("DB_PASSWORD", "")
    DB_NAME = os.getenv("DB_NAME", "email_automation")

    # MySQL over TLS (managed cloud databases). DB_SSL=true uses the system CA
    # store; set DB_SSL_CA to a CA file if your provider gives you one.
    DB_SSL = _bool("DB_SSL", False)
    DB_SSL_CA = os.getenv("DB_SSL_CA", "").strip()

    # Web server. PORT is what most cloud platforms set.
    APP_HOST = os.getenv("APP_HOST", "127.0.0.1")
    APP_PORT = _int("APP_PORT", _int("PORT", 5000))
    APP_BASE_URL = os.getenv("APP_BASE_URL", "http://127.0.0.1:5000").rstrip("/")
    OPEN_BROWSER = _bool("OPEN_BROWSER", True)
    # Number of reverse proxies in front of the app (Caddy/nginx/load balancer).
    # Only set this when a proxy really is in front, or clients can fake their IP.
    TRUST_PROXY = _int("TRUST_PROXY", 0)
    # Required to create the first admin account on a public server.
    SETUP_CODE = os.getenv("SETUP_CODE", "").strip()
    # Failed logins allowed per IP / per e-mail before a 15-minute lockout.
    LOGIN_MAX_ATTEMPTS = _int("LOGIN_MAX_ATTEMPTS", 5)

    # Uploads
    MAX_CONTENT_LENGTH = _int("MAX_UPLOAD_MB", 16) * 1024 * 1024
    UPLOAD_DIR = str(UPLOAD_DIR)

    # Sessions (cookies are HTTPS-only when the public address is https)
    IS_HTTPS = APP_BASE_URL.lower().startswith("https://")
    IS_PUBLIC = not re.match(r"^https?://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$", APP_BASE_URL, re.I)
    SESSION_COOKIE_SECURE = IS_HTTPS
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    PERMANENT_SESSION_LIFETIME = 60 * 60 * 12  # 12 hours

    # Optional default SMTP account defined in .env (password never stored in DB)
    SMTP_HOST = os.getenv("SMTP_HOST", "")
    SMTP_PORT = _int("SMTP_PORT", 587)
    SMTP_USERNAME = os.getenv("SMTP_USERNAME", "")
    SMTP_SECURITY = os.getenv("SMTP_SECURITY", "starttls").lower()
    SMTP_FROM_EMAIL = os.getenv("SMTP_FROM_EMAIL", "")
    SMTP_FROM_NAME = os.getenv("SMTP_FROM_NAME", "")
    SMTP_DAILY_LIMIT = _int("SMTP_DAILY_LIMIT", 400)

    # Gmail API (OAuth 2.0)
    GOOGLE_CLIENT_SECRETS_FILE = os.getenv("GOOGLE_CLIENT_SECRETS_FILE", "credentials.json")

    # Worker
    WORKER_ENABLED = _bool("WORKER_ENABLED", True)
    SMTP_TIMEOUT = _int("SMTP_TIMEOUT", 30)
    # Pause a campaign after this many consecutive temporary failures
    MAX_CONSECUTIVE_ERRORS = _int("MAX_CONSECUTIVE_ERRORS", 5)


def smtp_env_password():
    """Read the .env SMTP password at send time (never cached or stored)."""
    return os.getenv("SMTP_PASSWORD", "")
