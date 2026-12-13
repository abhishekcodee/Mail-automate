"""Email Automation System - entry point.

    python app.py      ->  http://127.0.0.1:5000   (laptop)

The same command runs it on a cloud server (see DEPLOY.md). It is served by
waitress in a single process, so exactly one sending worker runs.
"""
import datetime as _dt
import decimal
import logging
import sys
import threading
import webbrowser

import pymysql
from flask import Flask, jsonify, request, send_from_directory
from flask.json.provider import DefaultJSONProvider
from werkzeug.exceptions import HTTPException, RequestEntityTooLarge

from config import Config, UPLOAD_DIR
from core.db import close_db, connect, init_schema
from core.security import csrf_valid
from core import services
from routes.common import ApiError


class JSONProvider(DefaultJSONProvider):
    @staticmethod
    def default(o):
        if isinstance(o, (_dt.datetime, _dt.date)):
            return o.isoformat(timespec="seconds") if isinstance(o, _dt.datetime) else o.isoformat()
        if isinstance(o, _dt.timedelta):
            return int(o.total_seconds())
        if isinstance(o, decimal.Decimal):
            return int(o) if o == o.to_integral_value() else float(o)
        if isinstance(o, bytes):
            return o.decode("utf-8", "replace")
        return DefaultJSONProvider.default(o)


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)
    app.json_provider_class = JSONProvider
    app.json = JSONProvider(app)
    UPLOAD_DIR.mkdir(exist_ok=True)

    from routes import api_accounts, api_campaigns, api_contacts, api_system, auth, public
    for module in (auth, public, api_contacts, api_campaigns, api_accounts, api_system):
        app.register_blueprint(module.bp)

    app.teardown_appcontext(close_db)

    if Config.TRUST_PROXY > 0:
        from werkzeug.middleware.proxy_fix import ProxyFix
        n = Config.TRUST_PROXY
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=n, x_proto=n, x_host=n, x_port=n)

    @app.get("/healthz")
    def healthz():
        from core.db import get_db
        get_db().ping()
        return jsonify(status="ok")

    # Installable app (PWA). The service worker must be served from the root
    # so it may control the whole site.
    @app.get("/manifest.webmanifest")
    def manifest():
        resp = send_from_directory(app.static_folder, "manifest.webmanifest",
                                   mimetype="application/manifest+json")
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    @app.get("/sw.js")
    def service_worker():
        resp = send_from_directory(app.static_folder, "js/sw.js", mimetype="text/javascript")
        resp.headers["Cache-Control"] = "no-cache"
        resp.headers["Service-Worker-Allowed"] = "/"
        return resp

    @app.before_request
    def csrf_protect():
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.path.startswith("/api/"):
            if not csrf_valid():
                return jsonify(error="Security token expired. Reload the page and try again."), 403
        return None

    @app.after_request
    def security_headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        if Config.IS_HTTPS:
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        if request.path.startswith("/api/"):
            resp.headers.setdefault("Cache-Control", "no-store")
        return resp

    @app.errorhandler(ApiError)
    def api_error(err):
        return jsonify(error=err.message), err.status

    @app.errorhandler(RequestEntityTooLarge)
    def too_large(_err):
        mb = app.config["MAX_CONTENT_LENGTH"] // (1024 * 1024)
        return jsonify(error=f"File is too large (max {mb} MB)."), 413

    @app.errorhandler(pymysql.err.OperationalError)
    def db_down(err):
        app.logger.error("Database error: %s", err)
        return jsonify(error="Database connection problem. Is MySQL running?"), 503

    @app.errorhandler(Exception)
    def unhandled(err):
        if isinstance(err, HTTPException):
            if request.path.startswith("/api/"):
                return jsonify(error=err.description), err.code
            return err
        app.logger.exception("Unhandled error on %s", request.path)
        if request.path.startswith("/api/"):
            return jsonify(error="Unexpected server error. Check the console for details."), 500
        return "Unexpected server error. Check the console for details.", 500

    return app


def prepare_database():
    """Create database/tables and sync the optional .env SMTP account."""
    try:
        init_schema()
        db = connect()
        try:
            services.sync_env_account(db)
        finally:
            db.close()
    except pymysql.err.OperationalError as exc:
        code = exc.args[0] if exc.args else None
        print("\n" + "=" * 70)
        print(" Cannot connect to MySQL.")
        if code == 1045:
            print(" Access denied: check DB_USER and DB_PASSWORD in your .env file.")
        else:
            print(f" Make sure MySQL is running on {Config.DB_HOST}:{Config.DB_PORT}.")
            print(" On Windows: open 'Services' and start 'MySQL80' (or your MySQL service).")
        print(f" Details: {exc}")
        print("=" * 70 + "\n")
        sys.exit(1)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    logging.getLogger("googleapiclient.discovery_cache").setLevel(logging.ERROR)

    prepare_database()
    app = create_app()

    if Config.WORKER_ENABLED:
        from core.worker import worker
        worker.start()

    url = Config.APP_BASE_URL if Config.IS_PUBLIC else f"http://{Config.APP_HOST}:{Config.APP_PORT}"
    print("\n" + "=" * 70)
    print(f"  Email Automation System is running at {url}")
    if Config.IS_PUBLIC and not Config.IS_HTTPS:
        print("  WARNING: APP_BASE_URL is public but not https. Put the app behind")
        print("  HTTPS (see DEPLOY.md) - passwords would otherwise travel unencrypted.")
    print("  Press CTRL+C to stop.")
    print("=" * 70 + "\n")
    if Config.OPEN_BROWSER and not Config.IS_PUBLIC:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()

    try:
        from waitress import serve
    except ImportError:
        serve = None
    if serve:
        logging.getLogger("waitress.queue").setLevel(logging.ERROR)
        # waitress drops X-Forwarded-* headers by default; keep them only when a
        # trusted proxy is configured, so ProxyFix can read the real client IP.
        serve(app, host=Config.APP_HOST, port=Config.APP_PORT, threads=8, ident="email-automation",
              clear_untrusted_proxy_headers=Config.TRUST_PROXY <= 0)
    else:
        # use_reloader=False: the reloader would start a second sending worker.
        app.run(host=Config.APP_HOST, port=Config.APP_PORT, debug=False, use_reloader=False, threaded=True)


if __name__ == "__main__":
    main()
