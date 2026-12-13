"""Sending accounts: SMTP (incl. Gmail App Password) and Gmail API via OAuth 2.0."""
import os
from datetime import datetime
from pathlib import Path

from flask import Blueprint, current_app, redirect, request, session, url_for

from config import BASE_DIR, Config
from core.db import get_db
from core.importer import normalize_email
from core.mailer import GMAIL_SCOPES, SendError, test_account
from core.security import encrypt_secret, login_required
from core import services
from routes.common import ApiError, ok, payload, text, to_int

bp = Blueprint("accounts", __name__)

PUBLIC_FIELDS = ("id, name, provider, credential_source, from_name, from_email, reply_to, host, port, username, "
                 "security, daily_limit, is_default, is_active, last_sent_at, last_error, last_verified_at, "
                 "created_at, (password_encrypted IS NOT NULL) AS has_password, "
                 "(oauth_token_encrypted IS NOT NULL) AS oauth_connected")


@bp.before_request
@login_required
def _auth():
    return None


def _client_secrets_path():
    p = Path(Config.GOOGLE_CLIENT_SECRETS_FILE)
    return p if p.is_absolute() else BASE_DIR / p


def _account_or_404(db, aid):
    row = db.one("SELECT * FROM smtp_accounts WHERE id=%s", (aid,))
    if not row:
        raise ApiError("Account not found.", 404)
    return row


@bp.get("/api/accounts")
def list_accounts():
    db = get_db()
    rows = db.query(f"SELECT {PUBLIC_FIELDS} FROM smtp_accounts ORDER BY is_default DESC, id")
    settings = services.get_settings(db)
    for r in rows:
        r["has_password"] = bool(r["has_password"]) or r["credential_source"] == "env"
        r["oauth_connected"] = bool(r["oauth_connected"])
        r["sent_today"] = services.sent_today(db, r["id"])
        r["effective_limit"] = services.daily_limit_for(settings, r)
    return ok(items=rows, gmail_api_available=_client_secrets_path().exists(),
              client_secrets_file=str(Config.GOOGLE_CLIENT_SECRETS_FILE),
              redirect_uri=f"{Config.APP_BASE_URL}/oauth/google/callback")


def _validate(data, existing=None):
    provider = data.get("provider") or (existing or {}).get("provider") or "smtp"
    if provider not in ("smtp", "gmail_api"):
        raise ApiError("Invalid provider.")
    from_email = normalize_email(data.get("from_email"))
    if not from_email:
        raise ApiError("Enter a valid 'From' e-mail address.")
    reply_to = (data.get("reply_to") or "").strip()
    if reply_to and not normalize_email(reply_to):
        raise ApiError("Reply-To must be a valid e-mail address.")
    daily = to_int(data.get("daily_limit"))
    if not daily or daily < 1 or daily > 100000:
        raise ApiError("Daily limit must be between 1 and 100000.")
    out = {
        "name": text(data, "name", 150, required=True, label="Account name"),
        "provider": provider, "from_email": from_email, "from_name": text(data, "from_name", 150) or None,
        "reply_to": normalize_email(reply_to) if reply_to else None, "daily_limit": daily,
        "is_active": 0 if data.get("is_active") in (False, 0, "0", "false") else 1,
        "host": None, "port": None, "username": None, "security": "starttls",
    }
    if provider == "smtp":
        out["host"] = text(data, "host", 255, required=True, label="SMTP host")
        port = to_int(data.get("port"))
        if not port or not 1 <= port <= 65535:
            raise ApiError("Enter a valid SMTP port (usually 587 or 465).")
        out["port"] = port
        out["username"] = text(data, "username", 255) or None
        security = data.get("security") or "starttls"
        if security not in ("starttls", "ssl", "none"):
            raise ApiError("Invalid security option.")
        out["security"] = security
    return out


@bp.post("/api/accounts")
def create_account():
    db = get_db()
    data = payload()
    a = _validate(data)
    password = data.get("password") or ""
    if a["provider"] == "smtp" and a["username"] and not password:
        raise ApiError("Enter the SMTP password (for Gmail: a 16-character App Password).")
    first = not db.scalar("SELECT COUNT(*) AS n FROM smtp_accounts", default=0)
    aid = db.execute(
        "INSERT INTO smtp_accounts (name, provider, from_name, from_email, reply_to, host, port, username, "
        "password_encrypted, security, daily_limit, is_active, is_default) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (a["name"], a["provider"], a["from_name"], a["from_email"], a["reply_to"], a["host"], a["port"],
         a["username"], encrypt_secret(password.replace(" ", "") if "gmail" in (a["host"] or "") else password)
         if password else None, a["security"], a["daily_limit"], a["is_active"],
         1 if first or data.get("is_default") else 0)).lastrowid
    if data.get("is_default") and not first:
        db.execute("UPDATE smtp_accounts SET is_default=(id=%s)", (aid,))
    return ok(id=aid, message="Sending account saved.")


@bp.put("/api/accounts/<int:aid>")
def update_account(aid):
    db = get_db()
    existing = _account_or_404(db, aid)
    data = payload()
    if existing["credential_source"] == "env":
        # Connection settings come from .env; only limits/state are editable here.
        daily = to_int(data.get("daily_limit"))
        if not daily or daily < 1:
            raise ApiError("Daily limit must be at least 1.")
        db.execute("UPDATE smtp_accounts SET name=%s, daily_limit=%s, is_active=%s, reply_to=%s WHERE id=%s",
                   (text(data, "name", 150, required=True, label="Account name"), daily,
                    0 if data.get("is_active") in (False, 0, "0", "false") else 1,
                    normalize_email(data.get("reply_to")) if data.get("reply_to") else None, aid))
        return ok(message="Account updated. Connection settings for this account are managed in .env.")
    a = _validate(data, existing)
    password = data.get("password") or ""
    sql = ("UPDATE smtp_accounts SET name=%s, provider=%s, from_name=%s, from_email=%s, reply_to=%s, host=%s, "
           "port=%s, username=%s, security=%s, daily_limit=%s, is_active=%s")
    args = [a["name"], a["provider"], a["from_name"], a["from_email"], a["reply_to"], a["host"], a["port"],
            a["username"], a["security"], a["daily_limit"], a["is_active"]]
    if password:
        sql += ", password_encrypted=%s"
        args.append(encrypt_secret(password.replace(" ", "") if "gmail" in (a["host"] or "") else password))
    if a["provider"] != existing["provider"]:
        sql += ", oauth_token_encrypted=NULL"
    db.execute(sql + ", last_error=NULL WHERE id=%s", args + [aid])
    return ok(message="Account updated.")


@bp.delete("/api/accounts/<int:aid>")
def delete_account(aid):
    db = get_db()
    acc = _account_or_404(db, aid)
    if db.one("SELECT id FROM campaigns WHERE smtp_account_id=%s AND status='running'", (aid,)):
        raise ApiError("A running campaign uses this account. Pause it first.", 409)
    if acc["credential_source"] == "env":
        raise ApiError("This account is defined in .env. Remove the SMTP_* variables from .env to delete it.", 409)
    db.execute("DELETE FROM smtp_accounts WHERE id=%s", (aid,))
    if acc["is_default"]:
        db.execute("UPDATE smtp_accounts SET is_default=1 WHERE is_active=1 ORDER BY id LIMIT 1")
    return ok(message="Account deleted.")


@bp.post("/api/accounts/<int:aid>/default")
def make_default(aid):
    db = get_db()
    _account_or_404(db, aid)
    db.execute("UPDATE smtp_accounts SET is_default=(id=%s)", (aid,))
    return ok(message="Default sending account updated.")


@bp.post("/api/accounts/<int:aid>/test")
def test_connection(aid):
    db = get_db()
    acc = _account_or_404(db, aid)
    try:
        message = test_account(acc, services.save_refreshed_token(db, aid))
    except SendError as err:
        db.execute("UPDATE smtp_accounts SET last_error=%s WHERE id=%s", (err.message, aid))
        raise ApiError(err.message, 400)
    db.execute("UPDATE smtp_accounts SET last_error=NULL, last_verified_at=%s WHERE id=%s", (datetime.now(), aid))
    return ok(message=message)


# ------------------------------------------------------------- Google OAuth
def _flow(state=None, code_verifier=None):
    try:
        from google_auth_oauthlib.flow import Flow
    except ImportError:
        raise ApiError("Google libraries are not installed. Run: pip install -r requirements.txt")
    secrets_file = _client_secrets_path()
    if not secrets_file.exists():
        raise ApiError(f"Google OAuth client file not found: {secrets_file}. See README > Gmail API setup.")
    # Google allows plain http only for loopback redirect URIs (127.0.0.1 / localhost).
    # On a public server the app must be reached over https, so keep the check on.
    if not Config.IS_PUBLIC:
        os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "1")
    os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")
    kwargs = {"scopes": GMAIL_SCOPES, "redirect_uri": f"{Config.APP_BASE_URL}/oauth/google/callback"}
    if state:
        kwargs["state"] = state
    if code_verifier:
        kwargs["code_verifier"] = code_verifier
        kwargs["autogenerate_code_verifier"] = False
    return Flow.from_client_secrets_file(str(secrets_file), **kwargs)


@bp.get("/oauth/google/start/<int:aid>")
def oauth_start(aid):
    db = get_db()
    acc = _account_or_404(db, aid)
    if acc["provider"] != "gmail_api":
        raise ApiError("This account is not a Gmail API account.")
    try:
        flow = _flow()
    except ApiError as exc:
        from urllib.parse import quote
        return redirect(url_for("auth.index") + "#accounts?oauth_error=" + quote(exc.message))
    auth_url, state = flow.authorization_url(access_type="offline", prompt="consent",
                                             include_granted_scopes="true", login_hint=acc["from_email"])
    session["oauth_state"] = state
    session["oauth_account_id"] = aid
    session["oauth_code_verifier"] = getattr(flow, "code_verifier", None)
    return redirect(auth_url)


@bp.get("/oauth/google/callback")
def oauth_callback():
    from urllib.parse import quote
    db = get_db()
    aid = session.pop("oauth_account_id", None)
    state = session.pop("oauth_state", None)
    verifier = session.pop("oauth_code_verifier", None)
    if request.args.get("error"):
        return redirect(f"/#accounts?oauth_error={quote(request.args['error'])}")
    if not aid or not state or request.args.get("state") != state:
        return redirect("/#accounts?oauth_error=" + quote("OAuth session expired - please try again."))
    try:
        flow = _flow(state=state, code_verifier=verifier)
        # Rebuild the URL from APP_BASE_URL so it matches the registered redirect URI
        # even behind a reverse proxy.
        flow.fetch_token(authorization_response=f"{Config.APP_BASE_URL}{request.full_path}")
        creds = flow.credentials
        if not creds.refresh_token:
            raise ValueError("Google did not return a refresh token. Remove the app's access in your Google "
                             "Account (Security > Third-party access) and connect again.")
        db.execute("UPDATE smtp_accounts SET oauth_token_encrypted=%s, last_error=NULL, last_verified_at=%s "
                   "WHERE id=%s", (encrypt_secret(creds.to_json()), datetime.now(), aid))
    except Exception as exc:
        current_app.logger.warning("Google OAuth failed: %s", exc)
        return redirect("/#accounts?oauth_error=" + quote(str(exc)[:300]))
    return redirect("/#accounts?oauth_ok=1")


@bp.post("/api/accounts/<int:aid>/disconnect")
def oauth_disconnect(aid):
    db = get_db()
    _account_or_404(db, aid)
    db.execute("UPDATE smtp_accounts SET oauth_token_encrypted=NULL WHERE id=%s", (aid,))
    return ok(message="Google account disconnected.")
