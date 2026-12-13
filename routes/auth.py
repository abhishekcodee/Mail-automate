"""Login, first-run setup, logout and the dashboard shell page."""
import hmac
import re
from datetime import datetime

from flask import Blueprint, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from config import Config
from core.db import get_db
from core.ratelimit import FailureLimiter
from core.security import csrf_token, csrf_valid, login_required

bp = Blueprint("auth", __name__)
limiter = FailureLimiter(max(1, Config.LOGIN_MAX_ATTEMPTS))
# Stricter rules when the dashboard is reachable from the internet.
MIN_PASSWORD = 12 if Config.IS_PUBLIC else 8


def _client_ip():
    # With TRUST_PROXY set, ProxyFix has already put the real client IP here.
    return request.remote_addr or "unknown"


def _render_auth(mode, **ctx):
    return render_template("auth.html", mode=mode, csrf=csrf_token(), min_password=MIN_PASSWORD,
                           need_code=bool(Config.SETUP_CODE), **ctx)


def _has_users(db):
    return bool(db.scalar("SELECT COUNT(*) AS n FROM users", default=0))


@bp.route("/")
@login_required
def index():
    user = get_db().one("SELECT id, name, email FROM users WHERE id=%s", (session["user_id"],))
    if not user:
        session.clear()
        return redirect(url_for("auth.login"))
    return render_template("index.html", user=user, csrf=csrf_token())


@bp.route("/setup", methods=["GET", "POST"])
def setup():
    db = get_db()
    if _has_users(db):
        return redirect(url_for("auth.login"))
    error = None
    form = {"name": "", "email": ""}
    if Config.IS_PUBLIC and not Config.SETUP_CODE:
        # Otherwise the first visitor of a fresh public server could claim it.
        error = ("Set SETUP_CODE in the server's .env file and restart the app "
                 "before creating the admin account.")
        return _render_auth("setup", error=error, form=form), 403
    if request.method == "POST":
        form = {"name": request.form.get("name", "").strip(), "email": request.form.get("email", "").strip().lower()}
        password = request.form.get("password", "")
        confirm = request.form.get("confirm", "")
        ip_key = "setup:" + _client_ip()
        wait = limiter.retry_after(ip_key)
        if wait:
            error = f"Too many attempts. Try again in {max(1, wait // 60)} minute(s)."
        elif not csrf_valid():
            error = "Your form expired. Please try again."
        elif Config.SETUP_CODE and not hmac.compare_digest(
                request.form.get("setup_code", "").encode(), Config.SETUP_CODE.encode()):
            limiter.fail(ip_key)
            error = "Wrong setup code."
        elif not form["name"] or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", form["email"]):
            error = "Enter your name and a valid e-mail address."
        elif len(password) < MIN_PASSWORD:
            error = f"Password must be at least {MIN_PASSWORD} characters."
        elif password != confirm:
            error = "Passwords do not match."
        else:
            uid = db.execute("INSERT INTO users (name, email, password_hash) VALUES (%s,%s,%s)",
                             (form["name"], form["email"], generate_password_hash(password))).lastrowid
            session.clear()
            session["user_id"] = uid
            session.permanent = True
            return redirect(url_for("auth.index"))
    return _render_auth("setup", error=error, form=form)


@bp.route("/login", methods=["GET", "POST"])
def login():
    db = get_db()
    if not _has_users(db):
        return redirect(url_for("auth.setup"))
    if session.get("user_id"):
        return redirect(url_for("auth.index"))
    error = None
    email = ""
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        keys = ("ip:" + _client_ip(), "user:" + email)
        wait = limiter.retry_after(*keys)
        user = None if wait else db.one("SELECT * FROM users WHERE email=%s", (email,))
        if wait:
            error = f"Too many failed sign-ins. Try again in {max(1, (wait + 59) // 60)} minute(s)."
        elif not csrf_valid():
            error = "Your form expired. Please try again."
        elif not user or not check_password_hash(user["password_hash"], password):
            limiter.fail(*keys)
            error = "Invalid e-mail or password."
        else:
            limiter.reset("user:" + email)
            session.clear()
            session["user_id"] = user["id"]
            session.permanent = True
            db.execute("UPDATE users SET last_login_at=%s WHERE id=%s", (datetime.now(), user["id"]))
            nxt = request.args.get("next") or ""
            return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("auth.index"))
    status = 429 if error and error.startswith("Too many") else 200
    return _render_auth("login", error=error, form={"email": email}), status


@bp.route("/logout", methods=["POST"])
def logout():
    if csrf_valid():
        session.clear()
    return redirect(url_for("auth.login"))
