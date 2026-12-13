"""Sending through SMTP (incl. Gmail App Passwords) or the Gmail API (OAuth 2.0).

Every provider error is translated into a SendError with a `kind`:

  auth        credentials rejected            -> campaign pauses, needs you
  rate_limit  provider throttling / quota hit -> campaign pauses, needs you
  config      sender refused / bad settings   -> campaign pauses, needs you
  temporary   network issue / 4xx reply       -> message retried later
  permanent   recipient rejected (5xx)        -> message failed (bounce = suppress)
"""
import base64
import json
import smtplib
import socket
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from config import Config, smtp_env_password
from core.security import decrypt_secret, scrub

GMAIL_SCOPES = ["https://www.googleapis.com/auth/gmail.send"]

RATE_LIMIT_HINTS = (
    "rate limit", "ratelimit", "rate-limit", "too many", "limit exceeded", "quota",
    "sending limit", "daily user sending", "try again later", "throttl", "4.7.28", "5.4.5",
)
AUTH_HINTS = ("authentication", "username and password not accepted", "5.7.8", "535", "invalid credentials",
              "application-specific password required")


class SendError(Exception):
    def __init__(self, kind, message, bounce=False, code=None):
        super().__init__(message)
        self.kind = kind
        self.message = str(message)[:1000]
        self.bounce = bounce
        self.code = code

    @property
    def needs_intervention(self):
        return self.kind in ("auth", "rate_limit", "config")


def _decode(resp):
    if isinstance(resp, bytes):
        return resp.decode("utf-8", "replace")
    return str(resp or "")


def _classify_reply(code, text, recipient_level=False):
    low = text.lower()
    if any(h in low for h in RATE_LIMIT_HINTS):
        return SendError("rate_limit", f"Rate limit reached: {code} {text}", code=code)
    if code in (530, 534, 535) or any(h in low for h in AUTH_HINTS):
        return SendError("auth", f"Authentication failed: {code} {text}", code=code)
    if code and 400 <= code < 500:
        return SendError("temporary", f"Temporary error: {code} {text}", code=code)
    if code and code >= 500:
        bounce = recipient_level and code in (550, 551, 553, 501, 554)
        return SendError("permanent", f"Rejected: {code} {text}", bounce=bounce, code=code)
    return SendError("temporary", f"{code} {text}", code=code)


def build_message(account, to_email, to_name, subject, html_body, text_body, unsubscribe_link=None):
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((account.get("from_name") or "", account["from_email"]))
    msg["To"] = formataddr((to_name or "", to_email))
    if account.get("reply_to"):
        msg["Reply-To"] = account["reply_to"]
    domain = account["from_email"].split("@")[-1]
    msg["Message-ID"] = make_msgid(domain=domain)
    if unsubscribe_link:
        msg["List-Unsubscribe"] = f"<{unsubscribe_link}>"
        msg["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    msg.set_content(text_body or " ")
    if html_body:
        msg.add_alternative(html_body, subtype="html")
    return msg


# ----------------------------------------------------------------------- SMTP
def _smtp_password(account):
    if account.get("credential_source") == "env":
        return smtp_env_password()
    return decrypt_secret(account.get("password_encrypted"))


def _smtp_connect(account, password):
    host, port = account.get("host"), int(account.get("port") or 587)
    security = account.get("security") or "starttls"
    if not host:
        raise SendError("config", "SMTP host is not configured for this account.")
    timeout = Config.SMTP_TIMEOUT
    context = ssl.create_default_context()
    try:
        if security == "ssl":
            server = smtplib.SMTP_SSL(host, port, timeout=timeout, context=context)
        else:
            server = smtplib.SMTP(host, port, timeout=timeout)
            server.ehlo()
            if security == "starttls":
                server.starttls(context=context)
                server.ehlo()
        if account.get("username"):
            if not password:
                raise SendError("auth", "No password configured for this SMTP account.")
            server.login(account["username"], password)
        return server
    except SendError:
        raise
    except smtplib.SMTPAuthenticationError as exc:
        raise SendError("auth", scrub(f"Authentication failed ({exc.smtp_code}): {_decode(exc.smtp_error)}. "
                                      "For Gmail, use an App Password (not your normal password).",
                                      password), code=exc.smtp_code)
    except smtplib.SMTPNotSupportedError as exc:
        raise SendError("config", f"Server does not support the selected security/auth mode: {exc}")
    except ssl.SSLError as exc:
        raise SendError("config", f"TLS/SSL error - check port and security setting: {exc}")
    except smtplib.SMTPResponseException as exc:
        raise _classify_reply(exc.smtp_code, scrub(_decode(exc.smtp_error), password))
    except (socket.gaierror,) as exc:
        raise SendError("temporary", f"Cannot resolve SMTP host '{host}': {exc}")
    except (smtplib.SMTPException, OSError) as exc:
        raise SendError("temporary", scrub(f"Cannot connect to {host}:{port} - {exc}", password))


def _smtp_send(account, msg):
    password = _smtp_password(account)
    server = _smtp_connect(account, password)
    try:
        refused = server.send_message(msg)
        if refused:
            addr, (code, text) = next(iter(refused.items()))
            raise _classify_reply(code, _decode(text), recipient_level=True)
    except SendError:
        raise
    except smtplib.SMTPRecipientsRefused as exc:
        code, text = next(iter(exc.recipients.values()))
        raise _classify_reply(code, _decode(text), recipient_level=True)
    except smtplib.SMTPSenderRefused as exc:
        err = _classify_reply(exc.smtp_code, _decode(exc.smtp_error))
        if err.kind == "permanent":
            err = SendError("config", f"Sender address refused: {exc.smtp_code} {_decode(exc.smtp_error)}")
        raise err
    except smtplib.SMTPResponseException as exc:
        raise _classify_reply(exc.smtp_code, scrub(_decode(exc.smtp_error), password))
    except (smtplib.SMTPException, OSError) as exc:
        raise SendError("temporary", scrub(f"Connection problem while sending: {exc}", password))
    finally:
        try:
            server.quit()
        except Exception:
            try:
                server.close()
            except Exception:
                pass
    return msg["Message-ID"]


# ------------------------------------------------------------------ Gmail API
def _gmail_credentials(account, on_token_refresh=None):
    try:
        from google.auth.exceptions import RefreshError
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
    except ImportError:
        raise SendError("config", "Google libraries are not installed. Run: pip install -r requirements.txt")

    raw = decrypt_secret(account.get("oauth_token_encrypted"))
    if not raw:
        raise SendError("auth", "Gmail account is not connected. Open Email Accounts and click 'Connect with Google'.")
    creds = Credentials.from_authorized_user_info(json.loads(raw), GMAIL_SCOPES)
    if not creds.valid:
        if creds.refresh_token:
            try:
                creds.refresh(Request())
            except RefreshError as exc:
                raise SendError("auth", f"Google authorization expired or was revoked - reconnect the account. ({exc})")
            except Exception as exc:
                raise SendError("temporary", f"Could not refresh Google token: {exc}")
            if on_token_refresh:
                on_token_refresh(creds.to_json())
        else:
            raise SendError("auth", "Google authorization expired - reconnect the account.")
    return creds


def _gmail_send(account, msg, on_token_refresh=None):
    from googleapiclient.discovery import build
    from googleapiclient.errors import HttpError

    creds = _gmail_credentials(account, on_token_refresh)
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
    try:
        service = build("gmail", "v1", credentials=creds, cache_discovery=False)
        result = service.users().messages().send(userId="me", body={"raw": raw}).execute()
        return result.get("id") or msg["Message-ID"]
    except HttpError as exc:
        status = int(getattr(exc.resp, "status", 0) or 0)
        detail = str(exc)
        try:
            payload = json.loads(exc.content.decode("utf-8"))
            detail = payload.get("error", {}).get("message", detail)
            reasons = " ".join(e.get("reason", "") for e in payload.get("error", {}).get("errors", []))
        except Exception:
            reasons = ""
        low = (detail + " " + reasons).lower()
        if status == 429 or "ratelimit" in low or "rate limit" in low or "quota" in low or "limit exceeded" in low:
            raise SendError("rate_limit", f"Gmail API rate limit: {detail}", code=status)
        if status in (401, 403):
            raise SendError("auth", f"Gmail API authorization error ({status}): {detail}", code=status)
        if status >= 500:
            raise SendError("temporary", f"Gmail API server error ({status}): {detail}", code=status)
        if status == 400 and ("recipient" in low or "invalid to" in low):
            raise SendError("permanent", f"Gmail API rejected recipient: {detail}", code=status)
        raise SendError("permanent", f"Gmail API error ({status}): {detail}", code=status)
    except SendError:
        raise
    except (socket.timeout, OSError) as exc:
        raise SendError("temporary", f"Network error contacting Gmail API: {exc}")


# ------------------------------------------------------------------ public API
def send_message(account, msg, on_token_refresh=None):
    """Send `msg` with `account`. Returns provider message id or raises SendError."""
    if not account.get("is_active", 1):
        raise SendError("config", f"Sending account '{account.get('name')}' is disabled.")
    try:
        if account.get("provider") == "gmail_api":
            return _gmail_send(account, msg, on_token_refresh)
        return _smtp_send(account, msg)
    except ValueError as exc:  # decryption problem
        raise SendError("auth", str(exc))


def test_account(account, on_token_refresh=None):
    """Verify credentials without sending any email."""
    try:
        if account.get("provider") == "gmail_api":
            _gmail_credentials(account, on_token_refresh)
            return "Google authorization is valid."
        password = _smtp_password(account)
        server = _smtp_connect(account, password)
        try:
            server.noop()
        finally:
            try:
                server.quit()
            except Exception:
                pass
        return f"Connected to {account.get('host')}:{account.get('port')} and authenticated successfully."
    except ValueError as exc:
        raise SendError("auth", str(exc))
