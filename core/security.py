"""Authentication helpers, CSRF protection, secret encryption, signed tokens."""
import base64
import functools
import hashlib
import hmac
import secrets

from cryptography.fernet import Fernet, InvalidToken
from flask import jsonify, redirect, request, session, url_for
from itsdangerous import BadSignature, URLSafeSerializer

from config import Config


# ---------------------------------------------------------------- encryption
def _fernet():
    if Config.ENCRYPTION_KEY:
        key = Config.ENCRYPTION_KEY.encode()
    else:
        digest = hashlib.sha256(("credential-encryption:" + Config.SECRET_KEY).encode()).digest()
        key = base64.urlsafe_b64encode(digest)
    return Fernet(key)


def encrypt_secret(value):
    if not value:
        return None
    return _fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_secret(token):
    if not token:
        return ""
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        raise ValueError(
            "Stored credential cannot be decrypted (SECRET_KEY or ENCRYPTION_KEY changed). "
            "Edit the sending account and enter the password again."
        )


def scrub(text, *secrets_to_hide):
    """Remove any secret value that might appear inside an error message."""
    text = str(text or "")
    for s in secrets_to_hide:
        if s and len(s) >= 4:
            text = text.replace(s, "********")
    return text[:1000]


# ---------------------------------------------------------------------- CSRF
def csrf_token():
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    return session["csrf_token"]


def csrf_valid():
    expected = session.get("csrf_token")
    sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token")
    return bool(expected and sent and hmac.compare_digest(expected, sent))


# ---------------------------------------------------------------------- auth
def login_required(view):
    @functools.wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("user_id"):
            if request.path.startswith("/api/"):
                return jsonify(error="Your session has expired. Please sign in again."), 401
            return redirect(url_for("auth.login", next=request.path))
        return view(*args, **kwargs)

    return wrapped


# --------------------------------------------------------- unsubscribe links
def _unsub_serializer():
    return URLSafeSerializer(Config.SECRET_KEY, salt="unsubscribe-v1")


def make_unsubscribe_token(contact_id, campaign_id=None):
    return _unsub_serializer().dumps([int(contact_id), int(campaign_id or 0)])


def read_unsubscribe_token(token):
    try:
        contact_id, campaign_id = _unsub_serializer().loads(token)
        return int(contact_id), (int(campaign_id) or None)
    except (BadSignature, ValueError, TypeError):
        return None, None


def unsubscribe_url(contact_id, campaign_id=None):
    return f"{Config.APP_BASE_URL}/u/{make_unsubscribe_token(contact_id, campaign_id)}"
