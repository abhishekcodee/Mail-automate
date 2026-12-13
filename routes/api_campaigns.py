"""Campaigns, recipients, preview, test e-mail, automation controls, templates."""
from datetime import datetime

from flask import Blueprint, request, session

from core import services
from core.db import get_db
from core.importer import normalize_email
from core.mailer import SendError, build_message, send_message
from core.personalize import SAMPLE_CONTACT, build_email
from core.security import login_required, unsubscribe_url
from core.worker import worker
from routes.common import ApiError, id_list, ok, pagination, payload, placeholders, text, to_int

bp = Blueprint("campaigns", __name__, url_prefix="/api")


@bp.before_request
@login_required
def _auth():
    return None


def _get_campaign(db, cid):
    row = db.one("SELECT * FROM campaigns WHERE id=%s", (cid,))
    if not row:
        raise ApiError("Campaign not found.", 404)
    return row


def _content(data):
    out = {
        "name": text(data, "name", 200, required=True, label="Campaign name"),
        "subject": text(data, "subject", 500),
        "body_html": (data.get("body_html") or "").strip(),
        "body_text": (data.get("body_text") or "").strip(),
        "include_unsubscribe": 1 if data.get("include_unsubscribe", True) in (True, 1, "1", "true", "on") else 0,
        "smtp_account_id": to_int(data.get("smtp_account_id")) or None,
        "template_id": to_int(data.get("template_id")) or None,
    }
    if len(out["body_html"]) > 5_000_000 or len(out["body_text"]) > 5_000_000:
        raise ApiError("Email body is too large.")
    return out


def _check_refs(db, c):
    if c["smtp_account_id"] and not db.one("SELECT id FROM smtp_accounts WHERE id=%s", (c["smtp_account_id"],)):
        raise ApiError("Selected sending account does not exist.")
    if c["template_id"] and not db.one("SELECT id FROM email_templates WHERE id=%s", (c["template_id"],)):
        c["template_id"] = None


# ----------------------------------------------------------------- campaigns
@bp.get("/campaigns")
def list_campaigns():
    db = get_db()
    status = request.args.get("status")
    q = (request.args.get("q") or "").strip()
    where, args = ["1=1"], []
    if status:
        where.append("c.status=%s")
        args.append(status)
    if q:
        where.append("(c.name LIKE %s OR c.subject LIKE %s)")
        args += [f"%{q}%", f"%{q}%"]
    rows = db.query(
        "SELECT c.id, c.name, c.subject, c.status, c.pause_reason, c.include_unsubscribe, c.smtp_account_id, "
        "c.started_at, c.completed_at, c.created_at, c.updated_at, a.name AS account_name, a.from_email "
        "FROM campaigns c LEFT JOIN smtp_accounts a ON a.id=c.smtp_account_id "
        f"WHERE {' AND '.join(where)} ORDER BY FIELD(c.status,'running','paused','draft','stopped','completed'), "
        "c.id DESC", args)
    for r in rows:
        r["progress"] = services.campaign_progress(db, r["id"])
        r["worker"] = worker.state["campaigns"].get(r["id"])
    return ok(items=rows)


@bp.get("/campaigns/<int:cid>")
def get_campaign(cid):
    db = get_db()
    row = _get_campaign(db, cid)
    row["progress"] = services.campaign_progress(db, cid)
    row["worker"] = worker.state["campaigns"].get(cid)
    return ok(item=row)


@bp.post("/campaigns")
def create_campaign():
    db = get_db()
    data = payload()
    c = _content(data)
    _check_refs(db, c)
    cid = db.execute(
        "INSERT INTO campaigns (user_id, template_id, smtp_account_id, name, subject, body_html, body_text, "
        "include_unsubscribe) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
        (session.get("user_id"), c["template_id"], c["smtp_account_id"], c["name"], c["subject"],
         c["body_html"], c["body_text"], c["include_unsubscribe"])).lastrowid
    _apply_recipients(db, cid, data.get("recipients"))
    return ok(id=cid, message="Campaign saved as draft.")


@bp.put("/campaigns/<int:cid>")
def update_campaign(cid):
    db = get_db()
    camp = _get_campaign(db, cid)
    if camp["status"] == "running":
        raise ApiError("Pause the campaign before editing it.", 409)
    data = payload()
    c = _content(data)
    _check_refs(db, c)
    db.execute(
        "UPDATE campaigns SET template_id=%s, smtp_account_id=%s, name=%s, subject=%s, body_html=%s, "
        "body_text=%s, include_unsubscribe=%s WHERE id=%s",
        (c["template_id"], c["smtp_account_id"], c["name"], c["subject"], c["body_html"], c["body_text"],
         c["include_unsubscribe"], cid))
    added = _apply_recipients(db, cid, data.get("recipients"))
    if added and camp["status"] == "paused":
        services.sync_queue(db, cid)
    return ok(message="Campaign updated.")


@bp.delete("/campaigns/<int:cid>")
def delete_campaign(cid):
    db = get_db()
    camp = _get_campaign(db, cid)
    if camp["status"] == "running":
        raise ApiError("Stop or pause the campaign before deleting it.", 409)
    if db.one("SELECT 1 AS x FROM email_queue WHERE campaign_id=%s AND status='sending'", (cid,)):
        raise ApiError("A message is being sent right now. Try again in a moment.", 409)
    db.execute("DELETE FROM campaigns WHERE id=%s", (cid,))
    return ok(message="Campaign deleted. Sending history was kept in the logs.")


@bp.post("/campaigns/<int:cid>/duplicate")
def duplicate_campaign(cid):
    db = get_db()
    camp = _get_campaign(db, cid)
    new_id = db.execute(
        "INSERT INTO campaigns (user_id, template_id, smtp_account_id, name, subject, body_html, body_text, "
        "include_unsubscribe) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
        (session.get("user_id"), camp["template_id"], camp["smtp_account_id"], f"{camp['name']} (copy)"[:200],
         camp["subject"], camp["body_html"], camp["body_text"], camp["include_unsubscribe"])).lastrowid
    db.execute("INSERT IGNORE INTO campaign_contacts (campaign_id, contact_id) "
               "SELECT %s, contact_id FROM campaign_contacts WHERE campaign_id=%s", (new_id, cid))
    return ok(id=new_id, message="Campaign duplicated as a new draft.")


# ---------------------------------------------------------------- recipients
def _apply_recipients(db, cid, spec):
    """spec = {all_active: bool, group_ids: [...], contact_ids: [...]}"""
    if not isinstance(spec, dict):
        return 0
    added = 0
    if spec.get("all_active"):
        added += db.execute("INSERT IGNORE INTO campaign_contacts (campaign_id, contact_id) "
                            "SELECT %s, id FROM contacts WHERE status='active'", (cid,)).rowcount
    groups = id_list(spec.get("group_ids"))
    if groups:
        added += db.execute(
            f"INSERT IGNORE INTO campaign_contacts (campaign_id, contact_id) SELECT DISTINCT %s, m.contact_id "
            f"FROM contact_group_members m JOIN contacts c ON c.id=m.contact_id "
            f"WHERE m.group_id IN ({placeholders(len(groups))}) AND c.status='active'", [cid] + groups).rowcount
    contacts = id_list(spec.get("contact_ids"))
    if contacts:
        added += db.execute(
            f"INSERT IGNORE INTO campaign_contacts (campaign_id, contact_id) SELECT %s, id FROM contacts "
            f"WHERE id IN ({placeholders(len(contacts))})", [cid] + contacts).rowcount
    return max(added, 0)


@bp.get("/campaigns/<int:cid>/recipients")
def list_recipients(cid):
    db = get_db()
    _get_campaign(db, cid)
    page, per_page, offset = pagination()
    q = (request.args.get("q") or "").strip()
    status = request.args.get("status")
    where, args = ["cc.campaign_id=%s"], [cid]
    if q:
        where.append("(c.email LIKE %s OR c.name LIKE %s)")
        args += [f"%{q}%", f"%{q}%"]
    if status == "not_queued":
        where.append("q.id IS NULL")
    elif status:
        where.append("q.status=%s")
        args.append(status)
    w = " AND ".join(where)
    base = (f"FROM campaign_contacts cc JOIN contacts c ON c.id=cc.contact_id "
            f"LEFT JOIN email_queue q ON q.campaign_id=cc.campaign_id AND q.contact_id=cc.contact_id WHERE {w}")
    total = db.scalar(f"SELECT COUNT(*) AS n {base}", args, 0)
    rows = db.query(f"SELECT c.id AS contact_id, c.email, c.name, c.status AS contact_status, q.status AS queue_status, "
                    f"q.retry_count, q.sent_at, q.last_error, q.next_attempt_at {base} ORDER BY cc.id "
                    f"LIMIT %s OFFSET %s", args + [per_page, offset])
    return ok(items=rows, total=int(total), page=page, per_page=per_page)


@bp.post("/campaigns/<int:cid>/recipients")
def add_recipients(cid):
    db = get_db()
    camp = _get_campaign(db, cid)
    added = _apply_recipients(db, cid, payload())
    queued = 0
    if camp["status"] in ("running", "paused"):
        queued = services.sync_queue(db, cid)
        worker.wake()
    return ok(added=added, queued=queued, message=f"{added} recipient(s) added.")


@bp.post("/campaigns/<int:cid>/recipients/remove")
def remove_recipients(cid):
    db = get_db()
    _get_campaign(db, cid)
    data = payload()
    if data.get("all"):
        ids = [r["contact_id"] for r in db.query("SELECT contact_id FROM campaign_contacts WHERE campaign_id=%s",
                                                 (cid,))]
    else:
        ids = id_list(data.get("contact_ids"))
    if not ids:
        raise ApiError("Select recipients to remove.")
    ph = placeholders(len(ids))
    # Already processed messages stay in the queue for history; only unsent ones are removed.
    db.execute(f"DELETE FROM email_queue WHERE campaign_id=%s AND status IN ('pending','cancelled') "
               f"AND contact_id IN ({ph})", [cid] + ids)
    res = db.execute(f"DELETE FROM campaign_contacts WHERE campaign_id=%s AND contact_id IN ({ph}) "
                     f"AND contact_id NOT IN (SELECT contact_id FROM email_queue WHERE campaign_id=%s)",
                     [cid] + ids + [cid])
    return ok(message=f"{res.rowcount} recipient(s) removed. Already-sent recipients are kept for history.")


# ---------------------------------------------------------- automation controls
@bp.post("/campaigns/<int:cid>/start")
def start_campaign(cid):
    db = get_db()
    camp = _get_campaign(db, cid)
    if camp["status"] == "running":
        raise ApiError("Campaign is already running.", 409)
    if not camp["subject"].strip():
        raise ApiError("Add a subject before starting the campaign.")
    if not (camp["body_html"] or "").strip() and not (camp["body_text"] or "").strip():
        raise ApiError("Add an email body before starting the campaign.")
    account = services.resolve_account(db, camp["smtp_account_id"])
    if not account:
        raise ApiError("No sending account configured. Add one under Email Accounts first.")
    if not account["is_active"]:
        raise ApiError(f"Sending account '{account['name']}' is disabled.")
    if account["provider"] == "gmail_api" and not account["oauth_token_encrypted"]:
        raise ApiError("The Gmail account is not connected yet. Click 'Connect with Google' first.")

    if camp["status"] == "stopped":
        db.execute("UPDATE email_queue SET status='pending', next_attempt_at=NULL "
                   "WHERE campaign_id=%s AND status='cancelled'", (cid,))
    services.sync_queue(db, cid)
    services.suppress_inactive(db, cid)
    pending = db.scalar("SELECT COUNT(*) AS n FROM email_queue WHERE campaign_id=%s AND status='pending'", (cid,), 0)
    if not pending:
        if not db.scalar("SELECT COUNT(*) AS n FROM campaign_contacts WHERE campaign_id=%s", (cid,), 0):
            raise ApiError("This campaign has no recipients. Add contacts or groups first.")
        raise ApiError("Every recipient has already been processed - nothing left to send.")
    db.execute("UPDATE campaigns SET status='running', pause_reason=NULL, completed_at=NULL, batch_counter=0, "
               "batch_pause_until=NULL, started_at=COALESCE(started_at,%s) WHERE id=%s", (datetime.now(), cid))
    worker.wake()
    return ok(message=f"Campaign started - {pending} email(s) queued.")


@bp.post("/campaigns/<int:cid>/pause")
def pause_campaign(cid):
    db = get_db()
    camp = _get_campaign(db, cid)
    if camp["status"] != "running":
        raise ApiError("Only a running campaign can be paused.", 409)
    db.execute("UPDATE campaigns SET status='paused', pause_reason='Paused by user' WHERE id=%s", (cid,))
    return ok(message="Campaign paused. The message currently being sent (if any) will finish.")


@bp.post("/campaigns/<int:cid>/resume")
def resume_campaign(cid):
    db = get_db()
    camp = _get_campaign(db, cid)
    if camp["status"] != "paused":
        raise ApiError("Only a paused campaign can be resumed.", 409)
    account = services.resolve_account(db, camp["smtp_account_id"])
    if not account or not account["is_active"]:
        raise ApiError("No active sending account available for this campaign.")
    services.sync_queue(db, cid)
    db.execute("UPDATE campaigns SET status='running', pause_reason=NULL WHERE id=%s", (cid,))
    if services.complete_if_done(db, cid):
        return ok(message="Nothing left to send - campaign marked completed.")
    worker.wake()
    return ok(message="Campaign resumed.")


@bp.post("/campaigns/<int:cid>/stop")
def stop_campaign(cid):
    db = get_db()
    camp = _get_campaign(db, cid)
    if camp["status"] not in ("running", "paused"):
        raise ApiError("Only a running or paused campaign can be stopped.", 409)
    db.execute("UPDATE campaigns SET status='stopped', pause_reason='Stopped by user' WHERE id=%s", (cid,))
    n = db.execute("UPDATE email_queue SET status='cancelled' WHERE campaign_id=%s AND status='pending'",
                   (cid,)).rowcount
    return ok(message=f"Campaign stopped. {n} unsent email(s) cancelled. Start it again to send them later.")


@bp.post("/campaigns/<int:cid>/retry-failed")
def retry_failed(cid):
    db = get_db()
    camp = _get_campaign(db, cid)
    n = db.execute(
        "UPDATE email_queue q JOIN contacts c ON c.id=q.contact_id SET q.status='pending', q.retry_count=0, "
        "q.next_attempt_at=NULL WHERE q.campaign_id=%s AND q.status='failed' AND c.status='active'", (cid,)).rowcount
    if not n:
        raise ApiError("No failed emails to retry (bounced/unsubscribed contacts are never retried).")
    if camp["status"] == "completed":
        db.execute("UPDATE campaigns SET status='paused', pause_reason='Failed emails re-queued - resume to send' "
                   "WHERE id=%s", (cid,))
    return ok(message=f"{n} failed email(s) re-queued." +
              ("" if camp["status"] == "running" else " Resume the campaign to send them."))


# --------------------------------------------------------- preview & test send
def _editor_content(db, data):
    cid = to_int(data.get("campaign_id"))
    if cid and not data.get("subject") and not data.get("body_html") and not data.get("body_text"):
        camp = _get_campaign(db, cid)
        return camp["subject"], camp["body_html"], camp["body_text"], camp["include_unsubscribe"], camp["name"]
    include = 1 if data.get("include_unsubscribe", True) in (True, 1, "1", "true", "on") else 0
    return (data.get("subject") or "", data.get("body_html") or "", data.get("body_text") or "", include,
            data.get("name") or "Untitled campaign")


def _contact_for_preview(db, data):
    contact_id = to_int(data.get("contact_id"))
    if contact_id:
        contact = db.one("SELECT * FROM contacts WHERE id=%s", (contact_id,))
        if contact:
            return contact
    return dict(SAMPLE_CONTACT)


@bp.post("/campaigns/preview")
def preview():
    db = get_db()
    data = payload()
    subject, body_html, body_text, include, _name = _editor_content(db, data)
    contact = _contact_for_preview(db, data)
    link = unsubscribe_url(contact["id"], data.get("campaign_id")) if contact["id"] else \
        "http://127.0.0.1:5000/u/preview-link"
    s, h, t = build_email(subject, body_html, body_text, contact, include, link)
    return ok(subject=s, html=h, text=t, to=contact["email"])


@bp.post("/campaigns/test")
def send_test():
    db = get_db()
    data = payload()
    to = normalize_email(data.get("to"))
    if not to:
        raise ApiError("Enter a valid test e-mail address.")
    subject, body_html, body_text, include, name = _editor_content(db, data)
    if not subject.strip():
        raise ApiError("Add a subject first.")
    if not body_html.strip() and not body_text.strip():
        raise ApiError("Add an email body first.")
    account = services.resolve_account(db, to_int(data.get("smtp_account_id")))
    if not account:
        raise ApiError("No sending account configured. Add one under Email Accounts first.")
    settings = services.get_settings(db)
    if services.sent_today(db, account["id"]) >= services.daily_limit_for(settings, account):
        raise ApiError("Daily sending limit reached for this account.")
    contact = _contact_for_preview(db, data)
    link = unsubscribe_url(contact["id"], data.get("campaign_id")) if contact["id"] else None
    s, h, t = build_email(subject, body_html, body_text, contact, include, link or "#unsubscribe-test")
    msg = build_message(account, to, None, f"[TEST] {s}", h, t, link)
    try:
        send_message(account, msg, services.save_refreshed_token(db, account["id"]))
    except SendError as err:
        db.execute("UPDATE smtp_accounts SET last_error=%s WHERE id=%s", (err.message, account["id"]))
        raise ApiError(f"Test email failed: {err.message}", 502)
    db.execute("UPDATE smtp_accounts SET last_sent_at=%s, last_error=NULL WHERE id=%s", (datetime.now(), account["id"]))
    db.execute("INSERT INTO email_logs (campaign_id, smtp_account_id, recipient_email, campaign_name, subject, status, "
               "created_at) VALUES (%s,%s,%s,%s,%s,'test',%s)",
               (to_int(data.get("campaign_id")) or None, account["id"], to, f"[TEST] {name}"[:200], s[:500],
                datetime.now()))
    return ok(message=f"Test email sent to {to} via {account['from_email']}.")


# ----------------------------------------------------------------- templates
@bp.get("/templates")
def list_templates():
    rows = get_db().query("SELECT id, name, subject, body_html, body_text, created_at, updated_at "
                          "FROM email_templates ORDER BY updated_at DESC")
    return ok(items=rows)


def _template_payload(data):
    return (text(data, "name", 150, required=True, label="Template name"), text(data, "subject", 500),
            (data.get("body_html") or "").strip(), (data.get("body_text") or "").strip())


@bp.post("/templates")
def create_template():
    name, subject, h, t = _template_payload(payload())
    tid = get_db().execute("INSERT INTO email_templates (name, subject, body_html, body_text) VALUES (%s,%s,%s,%s)",
                           (name, subject, h, t)).lastrowid
    return ok(id=tid, message="Template saved.")


@bp.put("/templates/<int:tid>")
def update_template(tid):
    db = get_db()
    if not db.one("SELECT id FROM email_templates WHERE id=%s", (tid,)):
        raise ApiError("Template not found.", 404)
    name, subject, h, t = _template_payload(payload())
    db.execute("UPDATE email_templates SET name=%s, subject=%s, body_html=%s, body_text=%s WHERE id=%s",
               (name, subject, h, t, tid))
    return ok(message="Template updated.")


@bp.delete("/templates/<int:tid>")
def delete_template(tid):
    res = get_db().execute("DELETE FROM email_templates WHERE id=%s", (tid,))
    if not res.rowcount:
        raise ApiError("Template not found.", 404)
    return ok(message="Template deleted.")
