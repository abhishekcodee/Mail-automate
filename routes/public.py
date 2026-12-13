"""Public (no login) routes: unsubscribe pages, including RFC 8058 one-click."""
from datetime import datetime

from flask import Blueprint, render_template, request

from core.db import get_db
from core.security import read_unsubscribe_token

bp = Blueprint("public", __name__)


def _mask(email):
    local, _, domain = email.partition("@")
    return (local[:2] + "***@" + domain) if local else email


@bp.route("/u/<token>", methods=["GET", "POST"])
def unsubscribe(token):
    contact_id, campaign_id = read_unsubscribe_token(token)
    db = get_db()
    contact = db.one("SELECT id, email, status FROM contacts WHERE id=%s", (contact_id,)) if contact_id else None
    if not contact:
        return render_template("unsubscribe.html", state="invalid"), 404

    if request.method == "POST":
        if contact["status"] == "active":
            db.execute("UPDATE contacts SET status='unsubscribed', unsubscribed_at=%s WHERE id=%s",
                       (datetime.now(), contact["id"]))
        db.execute("UPDATE email_queue SET status='suppressed', last_error='Contact unsubscribed' "
                   "WHERE contact_id=%s AND status='pending'", (contact["id"],))
        if request.form.get("List-Unsubscribe") == "One-Click":
            return "", 200  # mail client one-click request
        return render_template("unsubscribe.html", state="done", email=_mask(contact["email"]))

    state = "already" if contact["status"] == "unsubscribed" else "confirm"
    return render_template("unsubscribe.html", state=state, email=_mask(contact["email"]), token=token)
