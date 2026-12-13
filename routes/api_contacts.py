"""Contacts, groups and Excel/CSV import."""
import io
import json
import os
import re
import uuid
from datetime import datetime
from pathlib import Path

import pandas as pd
from flask import Blueprint, current_app, request, send_file
from werkzeug.utils import secure_filename

from core import importer
from core.db import get_db
from core.security import login_required
from routes.common import ApiError, id_list, ok, pagination, payload, placeholders, text, to_int

bp = Blueprint("contacts", __name__, url_prefix="/api")

STATUSES = ("active", "unsubscribed", "bounced")
SORTS = {"newest": "c.id DESC", "oldest": "c.id ASC", "email": "c.email ASC", "name": "c.name ASC",
         "company": "c.company ASC"}


@bp.before_request
@login_required
def _auth():
    return None


def _filters():
    where, args = ["1=1"], []
    q = (request.args.get("q") or "").strip()
    if q:
        like = f"%{q}%"
        where.append("(c.email LIKE %s OR c.name LIKE %s OR c.company LIKE %s)")
        args += [like, like, like]
    status = request.args.get("status")
    if status in STATUSES:
        where.append("c.status=%s")
        args.append(status)
    group_id = to_int(request.args.get("group_id"))
    if group_id == -1:
        where.append("NOT EXISTS (SELECT 1 FROM contact_group_members m WHERE m.contact_id=c.id)")
    elif group_id:
        where.append("EXISTS (SELECT 1 FROM contact_group_members m WHERE m.contact_id=c.id AND m.group_id=%s)")
        args.append(group_id)
    return " AND ".join(where), args


def _contact_payload(data, partial=False):
    email = importer.normalize_email(data.get("email"))
    if not email:
        raise ApiError("Enter a valid e-mail address.")
    out = {
        "email": email,
        "name": text(data, "name", 255) or None,
        "first_name": text(data, "first_name", 120) or None,
        "last_name": text(data, "last_name", 120) or None,
        "company": text(data, "company", 255) or None,
    }
    status = data.get("status") or "active"
    if status not in STATUSES:
        raise ApiError("Invalid status.")
    out["status"] = status
    return out


def _set_groups(db, contact_id, group_ids):
    db.execute("DELETE FROM contact_group_members WHERE contact_id=%s", (contact_id,))
    ids = id_list(group_ids)
    if ids:
        db.executemany("INSERT IGNORE INTO contact_group_members (group_id, contact_id) "
                       "SELECT id, %s FROM contact_groups WHERE id=%s", [(contact_id, g) for g in ids])


# ------------------------------------------------------------------ contacts
@bp.get("/contacts")
def list_contacts():
    db = get_db()
    page, per_page, offset = pagination()
    where, args = _filters()
    total = db.scalar(f"SELECT COUNT(*) AS n FROM contacts c WHERE {where}", args, 0)
    order = SORTS.get(request.args.get("sort"), SORTS["newest"])
    rows = db.query(
        f"SELECT c.id, c.email, c.name, c.first_name, c.last_name, c.company, c.status, c.source, c.created_at, "
        f"(SELECT GROUP_CONCAT(g.name ORDER BY g.name SEPARATOR ', ') FROM contact_group_members m "
        f" JOIN contact_groups g ON g.id=m.group_id WHERE m.contact_id=c.id) AS group_names "
        f"FROM contacts c WHERE {where} ORDER BY {order} LIMIT %s OFFSET %s", args + [per_page, offset])
    counts = {r["status"]: int(r["n"]) for r in db.query("SELECT status, COUNT(*) AS n FROM contacts GROUP BY status")}
    return ok(items=rows, total=int(total), page=page, per_page=per_page, counts=counts)


@bp.get("/contacts/<int:cid>")
def get_contact(cid):
    db = get_db()
    row = db.one("SELECT * FROM contacts WHERE id=%s", (cid,))
    if not row:
        raise ApiError("Contact not found.", 404)
    row["group_ids"] = [r["group_id"] for r in db.query(
        "SELECT group_id FROM contact_group_members WHERE contact_id=%s", (cid,))]
    try:
        row["custom_fields"] = json.loads(row["custom_fields"]) if row["custom_fields"] else {}
    except ValueError:
        row["custom_fields"] = {}
    return ok(item=row)


@bp.post("/contacts")
def create_contact():
    db = get_db()
    data = payload()
    c = _contact_payload(data)
    if db.one("SELECT id FROM contacts WHERE email=%s", (c["email"],)):
        raise ApiError("A contact with this e-mail address already exists.", 409)
    cid = db.execute("INSERT INTO contacts (email, name, first_name, last_name, company, status, source) "
                     "VALUES (%s,%s,%s,%s,%s,%s,'manual')",
                     (c["email"], c["name"], c["first_name"], c["last_name"], c["company"], c["status"])).lastrowid
    _set_groups(db, cid, data.get("group_ids"))
    return ok(id=cid, message="Contact added.")


@bp.put("/contacts/<int:cid>")
def update_contact(cid):
    db = get_db()
    current = db.one("SELECT * FROM contacts WHERE id=%s", (cid,))
    if not current:
        raise ApiError("Contact not found.", 404)
    data = payload()
    c = _contact_payload(data)
    dup = db.one("SELECT id FROM contacts WHERE email=%s AND id<>%s", (c["email"], cid))
    if dup:
        raise ApiError("Another contact already uses this e-mail address.", 409)
    now = datetime.now()
    db.execute(
        "UPDATE contacts SET email=%s, name=%s, first_name=%s, last_name=%s, company=%s, status=%s, "
        "unsubscribed_at=CASE WHEN %s='unsubscribed' THEN COALESCE(unsubscribed_at,%s) ELSE NULL END, "
        "bounced_at=CASE WHEN %s='bounced' THEN COALESCE(bounced_at,%s) ELSE NULL END WHERE id=%s",
        (c["email"], c["name"], c["first_name"], c["last_name"], c["company"], c["status"],
         c["status"], now, c["status"], now, cid))
    if c["email"] != current["email"]:
        db.execute("UPDATE email_queue SET email=%s WHERE contact_id=%s AND status='pending'", (c["email"], cid))
    if "group_ids" in data:
        _set_groups(db, cid, data.get("group_ids"))
    return ok(message="Contact updated.")


@bp.delete("/contacts/<int:cid>")
def delete_contact(cid):
    db = get_db()
    if db.one("SELECT 1 AS x FROM email_queue WHERE contact_id=%s AND status='sending'", (cid,)):
        raise ApiError("This contact is being e-mailed right now. Try again in a moment.", 409)
    res = db.execute("DELETE FROM contacts WHERE id=%s", (cid,))
    if not res.rowcount:
        raise ApiError("Contact not found.", 404)
    return ok(message="Contact deleted.")


@bp.post("/contacts/bulk")
def bulk_contacts():
    db = get_db()
    data = payload()
    action = data.get("action")
    ids = id_list(data.get("ids"))
    if data.get("all_matching"):
        where, args = _filters()
        ids = [r["id"] for r in db.query(f"SELECT c.id FROM contacts c WHERE {where}", args)]
    if not ids:
        raise ApiError("Select at least one contact.")
    ph = placeholders(len(ids))
    if action == "delete":
        res = db.execute(f"DELETE FROM contacts WHERE id IN ({ph}) AND id NOT IN "
                         f"(SELECT contact_id FROM email_queue WHERE status='sending')", ids)
        return ok(message=f"{res.rowcount} contact(s) deleted.")
    if action in ("add_to_group", "remove_from_group"):
        gid = to_int(data.get("group_id"))
        if not gid or not db.one("SELECT id FROM contact_groups WHERE id=%s", (gid,)):
            raise ApiError("Choose a group.")
        if action == "add_to_group":
            res = db.executemany("INSERT IGNORE INTO contact_group_members (group_id, contact_id) VALUES (%s,%s)",
                                 [(gid, i) for i in ids])
            return ok(message=f"{max(res.rowcount, 0)} contact(s) added to the group.")
        res = db.execute(f"DELETE FROM contact_group_members WHERE group_id=%s AND contact_id IN ({ph})", [gid] + ids)
        return ok(message=f"{res.rowcount} contact(s) removed from the group.")
    if action == "set_status":
        status = data.get("status")
        if status not in STATUSES:
            raise ApiError("Invalid status.")
        now = datetime.now()
        res = db.execute(
            f"UPDATE contacts SET status=%s, "
            f"unsubscribed_at=CASE WHEN %s='unsubscribed' THEN COALESCE(unsubscribed_at,%s) ELSE NULL END, "
            f"bounced_at=CASE WHEN %s='bounced' THEN COALESCE(bounced_at,%s) ELSE NULL END WHERE id IN ({ph})",
            [status, status, now, status, now] + ids)
        return ok(message=f"{res.rowcount} contact(s) updated.")
    raise ApiError("Unknown action.")


@bp.get("/contacts/export")
def export_contacts():
    db = get_db()
    where, args = _filters()
    rows = db.query(
        f"SELECT c.email AS Email, c.name AS Name, c.first_name AS `First Name`, c.last_name AS `Last Name`, "
        f"c.company AS Company, c.status AS Status, c.source AS Source, c.created_at AS `Created At`, "
        f"(SELECT GROUP_CONCAT(g.name SEPARATOR ', ') FROM contact_group_members m JOIN contact_groups g "
        f" ON g.id=m.group_id WHERE m.contact_id=c.id) AS `Groups` FROM contacts c WHERE {where} ORDER BY c.id",
        args)
    df = pd.DataFrame(rows, columns=["Email", "Name", "First Name", "Last Name", "Company", "Status", "Source",
                                     "Created At", "Groups"])
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Contacts")
        _autosize(writer.sheets["Contacts"])
    buf.seek(0)
    return send_file(buf, as_attachment=True,
                     download_name=f"contacts_{datetime.now():%Y%m%d_%H%M}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def _autosize(ws):
    for column in ws.columns:
        width = max((len(str(c.value)) for c in column if c.value is not None), default=8)
        ws.column_dimensions[column[0].column_letter].width = min(max(width + 2, 10), 60)


# -------------------------------------------------------------------- import
def _upload_path(token):
    if not re.fullmatch(r"[0-9a-f]{32}", token or ""):
        raise ApiError("Upload expired. Please upload the file again.")
    folder = Path(current_app.config["UPLOAD_DIR"])
    matches = list(folder.glob(f"{token}.*"))
    if not matches:
        raise ApiError("Upload expired. Please upload the file again.")
    return matches[0]


@bp.post("/contacts/import/preview")
def import_preview():
    f = request.files.get("file")
    if not f or not f.filename:
        raise ApiError("Choose an Excel or CSV file to upload.")
    original = secure_filename(f.filename) or "upload.csv"
    ext = Path(original).suffix.lower()
    if ext not in importer.ALLOWED_EXTENSIONS:
        raise ApiError("Unsupported file type. Upload .xlsx, .xlsm or .csv")
    folder = Path(current_app.config["UPLOAD_DIR"])
    folder.mkdir(exist_ok=True)
    _cleanup_old_uploads(folder)
    token = uuid.uuid4().hex
    path = folder / f"{token}{ext}"
    f.save(path)
    try:
        df = importer.read_table(path)
    except ValueError as exc:
        path.unlink(missing_ok=True)
        raise ApiError(str(exc))
    if df.empty or not len(df.columns):
        path.unlink(missing_ok=True)
        raise ApiError("The file is empty.")
    info = importer.preview(df)
    info.update(token=token, filename=original)
    return ok(**info)


@bp.post("/contacts/import/commit")
def import_commit():
    db = get_db()
    data = payload()
    path = _upload_path(str(data.get("token") or ""))
    mapping = {k: (data.get("mapping") or {}).get(k) or None for k in importer.HEADER_HINTS}
    group_id = to_int(data.get("group_id"))
    new_group = text(data, "new_group", 150)
    if new_group:
        existing = db.one("SELECT id FROM contact_groups WHERE name=%s", (new_group,))
        group_id = existing["id"] if existing else db.execute(
            "INSERT INTO contact_groups (name) VALUES (%s)", (new_group,)).lastrowid
    elif group_id and not db.one("SELECT id FROM contact_groups WHERE id=%s", (group_id,)):
        raise ApiError("Selected group no longer exists.")
    try:
        df = importer.read_table(path)
        summary = importer.import_contacts(db, df, mapping, group_id=group_id,
                                           source=f"import:{data.get('filename') or path.name}",
                                           update_existing=bool(data.get("update_existing")))
    except ValueError as exc:
        raise ApiError(str(exc))
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    return ok(summary=summary, group_id=group_id)


def _cleanup_old_uploads(folder):
    cutoff = datetime.now().timestamp() - 6 * 3600
    for p in folder.iterdir():
        if p.is_file() and p.name != ".gitkeep" and p.stat().st_mtime < cutoff:
            p.unlink(missing_ok=True)


# -------------------------------------------------------------------- groups
@bp.get("/groups")
def list_groups():
    rows = get_db().query(
        "SELECT g.id, g.name, g.description, g.created_at, COUNT(m.contact_id) AS members, "
        "SUM(CASE WHEN c.status='active' THEN 1 ELSE 0 END) AS active_members "
        "FROM contact_groups g LEFT JOIN contact_group_members m ON m.group_id=g.id "
        "LEFT JOIN contacts c ON c.id=m.contact_id GROUP BY g.id ORDER BY g.name")
    for r in rows:
        r["members"] = int(r["members"] or 0)
        r["active_members"] = int(r["active_members"] or 0)
    return ok(items=rows)


@bp.post("/groups")
def create_group():
    db = get_db()
    data = payload()
    name = text(data, "name", 150, required=True, label="Group name")
    if db.one("SELECT id FROM contact_groups WHERE name=%s", (name,)):
        raise ApiError("A group with this name already exists.", 409)
    gid = db.execute("INSERT INTO contact_groups (name, description) VALUES (%s,%s)",
                     (name, text(data, "description", 500) or None)).lastrowid
    return ok(id=gid, message="Group created.")


@bp.put("/groups/<int:gid>")
def update_group(gid):
    db = get_db()
    data = payload()
    name = text(data, "name", 150, required=True, label="Group name")
    if db.one("SELECT id FROM contact_groups WHERE name=%s AND id<>%s", (name, gid)):
        raise ApiError("A group with this name already exists.", 409)
    res = db.execute("UPDATE contact_groups SET name=%s, description=%s WHERE id=%s",
                     (name, text(data, "description", 500) or None, gid))
    if not res.rowcount and not db.one("SELECT id FROM contact_groups WHERE id=%s", (gid,)):
        raise ApiError("Group not found.", 404)
    return ok(message="Group updated.")


@bp.delete("/groups/<int:gid>")
def delete_group(gid):
    res = get_db().execute("DELETE FROM contact_groups WHERE id=%s", (gid,))
    if not res.rowcount:
        raise ApiError("Group not found.", 404)
    return ok(message="Group deleted. Its contacts were kept.")
