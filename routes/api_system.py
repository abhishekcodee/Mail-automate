"""Dashboard statistics, automation settings/status and e-mail logs."""
import io
from datetime import datetime, timedelta

import pandas as pd
from flask import Blueprint, request, send_file

from core import services
from core.db import get_db
from core.security import login_required
from core.worker import worker
from routes.api_contacts import _autosize
from routes.common import ApiError, ok, pagination, payload, to_int

bp = Blueprint("system", __name__, url_prefix="/api")


@bp.before_request
@login_required
def _auth():
    return None


# ----------------------------------------------------------------- dashboard
@bp.get("/dashboard")
def dashboard():
    db = get_db()
    contacts = {r["status"]: int(r["n"]) for r in db.query("SELECT status, COUNT(*) AS n FROM contacts GROUP BY status")}
    campaigns = {r["status"]: int(r["n"]) for r in db.query("SELECT status, COUNT(*) AS n FROM campaigns GROUP BY status")}
    queue = {r["status"]: int(r["n"]) for r in db.query("SELECT status, COUNT(*) AS n FROM email_queue GROUP BY status")}
    not_queued = int(db.scalar(
        "SELECT COUNT(*) AS n FROM campaign_contacts cc JOIN campaigns c ON c.id=cc.campaign_id "
        "JOIN contacts ct ON ct.id=cc.contact_id "
        "LEFT JOIN email_queue q ON q.campaign_id=cc.campaign_id AND q.contact_id=cc.contact_id "
        "WHERE q.id IS NULL AND ct.status='active' AND c.status IN ('draft','paused','running')", default=0))

    sent, failed = queue.get("sent", 0), queue.get("failed", 0)
    pending = queue.get("pending", 0) + queue.get("sending", 0)
    suppressed = queue.get("suppressed", 0)
    processed = sent + failed + suppressed
    total_queued = processed + pending

    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    sent_today = int(db.scalar("SELECT COUNT(*) AS n FROM email_logs WHERE status='sent' AND created_at>=%s",
                               (today,), 0))
    settings = services.get_settings(db)
    quota_left = 0
    for acc in db.query("SELECT * FROM smtp_accounts WHERE is_active=1"):
        quota_left += max(services.daily_limit_for(settings, acc) - services.sent_today(db, acc["id"]), 0)

    start = today - timedelta(days=13)
    daily = {(start + timedelta(days=i)).date().isoformat(): {"sent": 0, "failed": 0} for i in range(14)}
    for r in db.query("SELECT DATE(created_at) AS d, status, COUNT(*) AS n FROM email_logs "
                      "WHERE created_at >= %s AND status IN ('sent','failed') GROUP BY d, status", (start,)):
        key = r["d"].isoformat() if hasattr(r["d"], "isoformat") else str(r["d"])
        if key in daily:
            daily[key][r["status"]] = int(r["n"])

    recent = db.query("SELECT id, name, status, pause_reason, updated_at FROM campaigns "
                      "ORDER BY FIELD(status,'running','paused','draft','stopped','completed'), updated_at DESC LIMIT 6")
    for c in recent:
        c["progress"] = services.campaign_progress(db, c["id"])
        c["worker"] = worker.state["campaigns"].get(c["id"])

    activity = db.query("SELECT recipient_email, campaign_name, status, error_message, created_at FROM email_logs "
                        "ORDER BY id DESC LIMIT 8")
    accounts = int(db.scalar("SELECT COUNT(*) AS n FROM smtp_accounts WHERE is_active=1", default=0))

    return ok(
        contacts={"total": sum(contacts.values()), "active": contacts.get("active", 0),
                  "unsubscribed": contacts.get("unsubscribed", 0), "bounced": contacts.get("bounced", 0)},
        campaigns={"total": sum(campaigns.values()), "running": campaigns.get("running", 0),
                   "paused": campaigns.get("paused", 0), "completed": campaigns.get("completed", 0),
                   "draft": campaigns.get("draft", 0)},
        emails={"sent": sent, "pending": pending, "failed": failed, "suppressed": suppressed,
                "remaining": pending + not_queued, "sent_today": sent_today, "quota_left_today": quota_left,
                "completion": round(processed * 100.0 / total_queued, 1) if total_queued else 0.0},
        chart=[{"date": k, **v} for k, v in daily.items()],
        recent_campaigns=recent, activity=activity, active_accounts=accounts,
        worker=_worker_status(),
    )


def _worker_status():
    s = worker.state
    return {"alive": s["alive"] and worker.is_alive(), "has_lock": s["has_lock"], "last_tick": s["last_tick"],
            "last_error": s["last_error"], "schedule_open": s["schedule_open"]}


# ---------------------------------------------------------------- automation
@bp.get("/automation/settings")
def get_settings():
    return ok(settings=services.get_settings(get_db()))


@bp.put("/automation/settings")
def save_settings():
    clean, errors = services.validate_settings(payload())
    if errors:
        raise ApiError(" ".join(dict.fromkeys(errors)))
    db = get_db()
    cols = ", ".join(f"{k}=%s" for k in clean)
    db.execute(f"UPDATE automation_settings SET {cols} WHERE id=1", list(clean.values()))
    worker.wake()
    return ok(settings=services.get_settings(db), message="Automation settings saved.")


@bp.get("/automation/status")
def automation_status():
    db = get_db()
    settings = services.get_settings(db)
    rows = db.query("SELECT c.id, c.name, c.status, c.pause_reason, c.batch_pause_until, c.smtp_account_id, "
                    "a.name AS account_name FROM campaigns c LEFT JOIN smtp_accounts a ON a.id=c.smtp_account_id "
                    "WHERE c.status IN ('running','paused','stopped','draft') "
                    "ORDER BY FIELD(c.status,'running','paused','stopped','draft'), c.id DESC")
    for r in rows:
        r["progress"] = services.campaign_progress(db, r["id"])
        r["worker"] = worker.state["campaigns"].get(r["id"])
    accounts = []
    for a in db.query("SELECT id, name, from_email, daily_limit, last_sent_at, last_error, is_active "
                      "FROM smtp_accounts ORDER BY is_default DESC, id"):
        a["sent_today"] = services.sent_today(db, a["id"])
        a["effective_limit"] = services.daily_limit_for(settings, a)
        accounts.append(a)
    return ok(worker=_worker_status(), campaigns=rows, accounts=accounts, settings=settings,
              schedule_open=services.schedule_allows(settings))


# ---------------------------------------------------------------------- logs
def _log_filters():
    where, args = ["1=1"], []
    status = request.args.get("status")
    if status in ("sent", "failed", "retry", "test"):
        where.append("l.status=%s")
        args.append(status)
    cid = to_int(request.args.get("campaign_id"))
    if cid:
        where.append("l.campaign_id=%s")
        args.append(cid)
    q = (request.args.get("q") or "").strip()
    if q:
        where.append("(l.recipient_email LIKE %s OR l.subject LIKE %s OR l.campaign_name LIKE %s)")
        args += [f"%{q}%"] * 3
    for key, op in (("date_from", ">="), ("date_to", "<")):
        val = request.args.get(key)
        if val:
            try:
                d = datetime.strptime(val, "%Y-%m-%d")
            except ValueError:
                raise ApiError("Dates must use YYYY-MM-DD.")
            if key == "date_to":
                d += timedelta(days=1)
            where.append(f"l.created_at {op} %s")
            args.append(d)
    return " AND ".join(where), args


@bp.get("/logs")
def list_logs():
    db = get_db()
    page, per_page, offset = pagination()
    where, args = _log_filters()
    total = db.scalar(f"SELECT COUNT(*) AS n FROM email_logs l WHERE {where}", args, 0)
    rows = db.query(f"SELECT l.id, l.recipient_email, l.campaign_id, l.campaign_name, l.subject, l.status, "
                    f"l.error_message, l.retry_count, l.created_at, a.from_email AS sender "
                    f"FROM email_logs l LEFT JOIN smtp_accounts a ON a.id=l.smtp_account_id "
                    f"WHERE {where} ORDER BY l.id DESC LIMIT %s OFFSET %s", args + [per_page, offset])
    counts = {r["status"]: int(r["n"]) for r in db.query(
        f"SELECT l.status, COUNT(*) AS n FROM email_logs l WHERE {where} GROUP BY l.status", args)}
    return ok(items=rows, total=int(total), page=page, per_page=per_page, counts=counts)


@bp.get("/logs/export")
def export_logs():
    db = get_db()
    where, args = _log_filters()
    rows = db.query(f"SELECT l.recipient_email, l.campaign_name, l.subject, l.created_at, l.status, "
                    f"l.error_message, l.retry_count, a.from_email AS sender FROM email_logs l "
                    f"LEFT JOIN smtp_accounts a ON a.id=l.smtp_account_id WHERE {where} ORDER BY l.id DESC "
                    f"LIMIT 1000000", args)
    df = pd.DataFrame(rows, columns=["recipient_email", "campaign_name", "subject", "created_at", "status",
                                     "error_message", "retry_count", "sender"])
    df.columns = ["Recipient Email", "Campaign Name", "Email Subject", "Sending Date and Time", "Status",
                  "Error Message", "Retry Count", "Sender"]
    df["Status"] = df["Status"].astype(str).str.capitalize()
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Email Logs")
        _autosize(writer.sheets["Email Logs"])
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=f"email_logs_{datetime.now():%Y%m%d_%H%M}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@bp.get("/meta")
def meta():
    """Small lookups used to fill dropdowns."""
    db = get_db()
    return ok(
        campaigns=db.query("SELECT id, name, status FROM campaigns ORDER BY id DESC"),
        groups=db.query("SELECT id, name FROM contact_groups ORDER BY name"),
        accounts=db.query("SELECT id, name, from_email, provider, is_default, is_active FROM smtp_accounts "
                          "ORDER BY is_default DESC, id"),
        templates=db.query("SELECT id, name FROM email_templates ORDER BY name"),
    )
