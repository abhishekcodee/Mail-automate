"""Business logic shared by the API and the background worker."""
import re
from datetime import datetime, time as dtime

from config import Config
from core.security import encrypt_secret

SETTINGS_DEFAULTS = {
    "interval_seconds": 30, "max_per_day": 300, "batch_size": 50, "batch_pause_seconds": 300,
    "max_retries": 3, "retry_delay_seconds": 300, "schedule_enabled": 0,
    "schedule_start": "09:00", "schedule_end": "18:00", "schedule_days": "1,2,3,4,5",
}


# ------------------------------------------------------------------ settings
def get_settings(db):
    row = db.one("SELECT * FROM automation_settings WHERE id=1")
    if not row:
        db.execute("INSERT IGNORE INTO automation_settings (id) VALUES (1)")
        row = db.one("SELECT * FROM automation_settings WHERE id=1")
    out = dict(SETTINGS_DEFAULTS)
    out.update({k: row[k] for k in SETTINGS_DEFAULTS if k in row})
    return out


def _hhmm(value):
    h, m = (int(x) for x in value.split(":"))
    return dtime(h, m)


def schedule_allows(settings, now=None):
    """True if sending is allowed right now according to the schedule."""
    if not settings.get("schedule_enabled"):
        return True
    now = now or datetime.now()
    days = {int(d) for d in str(settings.get("schedule_days") or "").split(",") if d.strip().isdigit()}
    if days and now.isoweekday() not in days:
        return False
    try:
        start, end = _hhmm(settings["schedule_start"]), _hhmm(settings["schedule_end"])
    except (ValueError, KeyError):
        return True
    t = now.time()
    if start <= end:
        return start <= t < end
    return t >= start or t < end  # window crosses midnight


def validate_settings(data):
    errors, clean = [], {}

    def int_field(key, lo, hi, label):
        try:
            v = int(data.get(key))
        except (TypeError, ValueError):
            errors.append(f"{label} must be a whole number.")
            return
        if not lo <= v <= hi:
            errors.append(f"{label} must be between {lo} and {hi}.")
        clean[key] = v

    int_field("interval_seconds", 1, 86400, "Sending interval")
    int_field("max_per_day", 1, 100000, "Maximum emails per day")
    int_field("batch_size", 1, 100000, "Batch size")
    int_field("batch_pause_seconds", 0, 86400, "Pause between batches")
    int_field("max_retries", 0, 10, "Maximum retries")
    int_field("retry_delay_seconds", 10, 86400, "Retry delay")
    clean["schedule_enabled"] = 1 if data.get("schedule_enabled") in (True, 1, "1", "true", "on") else 0
    for key in ("schedule_start", "schedule_end"):
        val = str(data.get(key) or "")
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", val):
            errors.append("Schedule times must use HH:MM (24-hour) format.")
            break
        clean[key] = val
    days = data.get("schedule_days") or []
    if isinstance(days, str):
        days = [d for d in days.split(",") if d.strip()]
    try:
        days = sorted({int(d) for d in days if 1 <= int(d) <= 7})
    except (TypeError, ValueError):
        days = []
    if clean.get("schedule_enabled") and not days:
        errors.append("Select at least one sending day.")
    clean["schedule_days"] = ",".join(str(d) for d in days) or "1,2,3,4,5"
    return clean, errors


# ------------------------------------------------------------------ accounts
def resolve_account(db, account_id=None):
    """Return the account to use: explicit, else default active, else any active."""
    if account_id:
        return db.one("SELECT * FROM smtp_accounts WHERE id=%s", (account_id,))
    return db.one("SELECT * FROM smtp_accounts WHERE is_active=1 ORDER BY is_default DESC, id ASC LIMIT 1")


def sent_today(db, account_id):
    start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    return int(db.scalar(
        "SELECT COUNT(*) AS n FROM email_logs WHERE smtp_account_id=%s AND status IN ('sent','test') "
        "AND created_at >= %s", (account_id, start), 0))


def daily_limit_for(settings, account):
    return max(0, min(int(settings["max_per_day"]), int(account.get("daily_limit") or settings["max_per_day"])))


def save_refreshed_token(db, account_id):
    def _save(token_json):
        db.execute("UPDATE smtp_accounts SET oauth_token_encrypted=%s WHERE id=%s",
                   (encrypt_secret(token_json), account_id))
    return _save


def sync_env_account(db):
    """Create/update a sending account from SMTP_* variables in .env (password stays in .env)."""
    if not (Config.SMTP_HOST and Config.SMTP_USERNAME):
        return
    security = Config.SMTP_SECURITY if Config.SMTP_SECURITY in ("starttls", "ssl", "none") else "starttls"
    from_email = Config.SMTP_FROM_EMAIL or Config.SMTP_USERNAME
    existing = db.one("SELECT id FROM smtp_accounts WHERE credential_source='env' LIMIT 1")
    values = (Config.SMTP_FROM_NAME or None, from_email, Config.SMTP_HOST, Config.SMTP_PORT,
              Config.SMTP_USERNAME, security, Config.SMTP_DAILY_LIMIT)
    if existing:
        db.execute("UPDATE smtp_accounts SET from_name=%s, from_email=%s, host=%s, port=%s, username=%s, "
                   "security=%s, daily_limit=%s WHERE id=%s", values + (existing["id"],))
    else:
        has_default = db.scalar("SELECT COUNT(*) AS n FROM smtp_accounts WHERE is_default=1", default=0)
        db.execute("INSERT INTO smtp_accounts (name, provider, credential_source, from_name, from_email, host, "
                   "port, username, security, daily_limit, is_default) "
                   "VALUES ('Default (.env)', 'smtp', 'env', %s, %s, %s, %s, %s, %s, %s, %s)",
                   values + (0 if has_default else 1,))


# ----------------------------------------------------------------- campaigns
def sync_queue(db, campaign_id):
    """Queue every active recipient not yet queued and never sent in this campaign.

    Duplicate protection: UNIQUE(campaign_id, contact_id/email) in email_queue plus
    a check against the permanent sending history in email_logs.
    """
    res = db.execute(
        "INSERT IGNORE INTO email_queue (campaign_id, contact_id, email, status) "
        "SELECT cc.campaign_id, c.id, c.email, 'pending' FROM campaign_contacts cc "
        "JOIN contacts c ON c.id = cc.contact_id "
        "WHERE cc.campaign_id=%s AND c.status='active' "
        "AND NOT EXISTS (SELECT 1 FROM email_logs l WHERE l.campaign_id=cc.campaign_id "
        "                AND l.recipient_email=c.email AND l.status='sent')",
        (campaign_id,))
    return max(res.rowcount, 0)


def suppress_inactive(db, campaign_id=None):
    """Mark queued messages of unsubscribed/bounced contacts as suppressed."""
    sql = ("UPDATE email_queue q JOIN contacts c ON c.id=q.contact_id "
           "SET q.status='suppressed', q.last_error=CONCAT('Contact ', c.status) "
           "WHERE q.status='pending' AND c.status<>'active'")
    args = ()
    if campaign_id:
        sql += " AND q.campaign_id=%s"
        args = (campaign_id,)
    return db.execute(sql, args).rowcount


def campaign_progress(db, campaign_id):
    counts = {r["status"]: int(r["n"]) for r in db.query(
        "SELECT status, COUNT(*) AS n FROM email_queue WHERE campaign_id=%s GROUP BY status", (campaign_id,))}
    recipients = int(db.scalar("SELECT COUNT(*) AS n FROM campaign_contacts WHERE campaign_id=%s",
                               (campaign_id,), 0))
    queued = sum(counts.values())
    sent, failed = counts.get("sent", 0), counts.get("failed", 0)
    suppressed, cancelled = counts.get("suppressed", 0), counts.get("cancelled", 0)
    pending = counts.get("pending", 0) + counts.get("sending", 0)
    processed = sent + failed + suppressed
    base = queued
    return {
        "recipients": recipients, "queued": queued, "sent": sent, "failed": failed,
        "pending": pending, "suppressed": suppressed, "cancelled": cancelled,
        "not_queued": max(recipients - queued, 0),
        "percent": round(processed * 100.0 / base, 1) if base else 0.0,
    }


def complete_if_done(db, campaign_id):
    left = db.scalar("SELECT COUNT(*) AS n FROM email_queue WHERE campaign_id=%s AND status IN ('pending','sending')",
                     (campaign_id,), 0)
    if int(left) == 0:
        db.execute("UPDATE campaigns SET status='completed', completed_at=%s, pause_reason=NULL "
                   "WHERE id=%s AND status='running'", (datetime.now(), campaign_id))
        return True
    return False


def pause_campaign(db, campaign_id, reason):
    db.execute("UPDATE campaigns SET status='paused', pause_reason=%s WHERE id=%s AND status='running'",
               (str(reason)[:1000], campaign_id))
