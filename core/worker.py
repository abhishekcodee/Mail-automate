"""Background sending worker.

One daemon thread processes the persistent MySQL queue one message at a time:

  1. pick the next pending message of a running campaign
  2. atomically claim it (pending -> sending)
  3. personalise and send it
  4. store the result (sent / retry / failed) and a log row
  5. respect the interval, batch pause, daily limit and schedule
  6. repeat until the campaign is completed

A MySQL named lock (GET_LOCK) guarantees only one worker sends, even if the
application is accidentally started twice.
"""
import logging
import threading
import time
import traceback
from datetime import datetime, timedelta

from config import Config
from core import services
from core.db import connect
from core.mailer import SendError, build_message, send_message
from core.personalize import build_email
from core.security import unsubscribe_url

log = logging.getLogger("email_worker")

LOCK_NAME = "email_automation_worker"


class EmailWorker(threading.Thread):
    def __init__(self):
        super().__init__(name="EmailWorker", daemon=True)
        self._stop_event = threading.Event()
        self._wake = threading.Event()
        self._db = None
        self._lock_held = False
        self._last_campaign_send = {}
        self._consecutive_errors = {}
        self.state = {
            "alive": False, "has_lock": False, "last_tick": None, "last_error": None,
            "schedule_open": True, "campaigns": {}, "started_at": None,
        }

    # ----------------------------------------------------------- lifecycle
    def wake(self):
        self._wake.set()

    def stop(self):
        self._stop_event.set()
        self._wake.set()

    def _ensure_db(self):
        if self._db is None:
            self._db = connect()
        else:
            self._db.ping()
        if not self._lock_held:
            got = self._db.scalar("SELECT GET_LOCK(%s, 0) AS l", (LOCK_NAME,), 0)
            self._lock_held = bool(got)
            self.state["has_lock"] = self._lock_held
            if self._lock_held:
                self._recover_interrupted()
        return self._db

    def run(self):
        self.state["alive"] = True
        self.state["started_at"] = datetime.now().isoformat(timespec="seconds")
        while not self._stop_event.is_set():
            worked = False
            try:
                db = self._ensure_db()
                if self._lock_held:
                    worked = self._tick(db)
                else:
                    self.state["last_error"] = ("Another instance of the application is already sending. "
                                                "This instance will not send emails.")
                self.state["last_tick"] = datetime.now().isoformat(timespec="seconds")
            except Exception as exc:  # keep the worker alive no matter what
                log.error("Worker error: %s\n%s", exc, traceback.format_exc())
                self.state["last_error"] = f"{type(exc).__name__}: {exc}"[:500]
                if self._db is not None:
                    self._db.close()
                self._db, self._lock_held = None, False
                self._stop_event.wait(5)
                continue
            self._wake.wait(0.2 if worked else 1.0)
            self._wake.clear()
        if self._db is not None:
            self._db.close()
        self.state["alive"] = False

    def _recover_interrupted(self):
        """Messages left in 'sending' were interrupted by a crash/shutdown.

        We cannot know whether the provider accepted them, so they are marked
        failed (never re-sent automatically) to rule out duplicates. The user
        can explicitly retry failed messages from the Campaigns page.
        """
        db = self._db
        rows = db.query("SELECT q.id, q.campaign_id, q.contact_id, q.email, q.retry_count, c.name, c.subject "
                        "FROM email_queue q JOIN campaigns c ON c.id=q.campaign_id WHERE q.status='sending'")
        msg = ("Interrupted while sending (application stopped). Not retried automatically to avoid a "
               "duplicate - use 'Retry failed' if it was not delivered.")
        for r in rows:
            db.execute("UPDATE email_queue SET status='failed', last_error=%s, locked_at=NULL WHERE id=%s",
                       (msg, r["id"]))
            self._log(db, r["campaign_id"], r["id"], r["contact_id"], None, r["email"], r["name"],
                      r["subject"], "failed", msg, r["retry_count"])
        if rows:
            log.warning("Recovered %d interrupted message(s)", len(rows))

    # ---------------------------------------------------------------- tick
    def _tick(self, db):
        settings = services.get_settings(db)
        now = datetime.now()
        services.suppress_inactive(db)

        campaigns = db.query("SELECT * FROM campaigns WHERE status='running'")
        status_map = {}
        open_now = services.schedule_allows(settings, now)
        self.state["schedule_open"] = open_now

        campaigns.sort(key=lambda c: self._last_campaign_send.get(c["id"], 0))
        for camp in campaigns:
            cid = camp["id"]
            if services.complete_if_done(db, cid):
                status_map[cid] = {"state": "completed", "message": "Campaign completed"}
                log.info("Campaign %s completed", cid)
                continue
            if not open_now:
                status_map[cid] = {"state": "waiting", "message": "Outside the sending schedule"}
                continue

            account = services.resolve_account(db, camp["smtp_account_id"])
            if not account:
                services.pause_campaign(db, cid, "No sending account configured. Add one under Email Accounts.")
                continue
            if not account["is_active"]:
                services.pause_campaign(db, cid, f"Sending account '{account['name']}' is disabled.")
                continue

            if camp["batch_pause_until"] and now < camp["batch_pause_until"]:
                status_map[cid] = {"state": "waiting", "message": "Batch complete - pausing between batches",
                                   "next_at": camp["batch_pause_until"].isoformat(timespec="seconds")}
                continue

            limit = services.daily_limit_for(settings, account)
            used = services.sent_today(db, account["id"])
            if used >= limit:
                tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
                status_map[cid] = {"state": "waiting",
                                   "message": f"Daily limit reached ({used}/{limit}) - continues tomorrow",
                                   "next_at": tomorrow.isoformat(timespec="seconds")}
                continue

            interval = int(settings["interval_seconds"])
            if account["last_sent_at"]:
                next_at = account["last_sent_at"] + timedelta(seconds=interval)
                if now < next_at:
                    status_map[cid] = {"state": "waiting", "message": "Waiting for sending interval",
                                       "next_at": next_at.isoformat(timespec="seconds")}
                    continue

            item = db.one("SELECT * FROM email_queue WHERE campaign_id=%s AND status='pending' "
                          "AND (next_attempt_at IS NULL OR next_attempt_at <= %s) ORDER BY id LIMIT 1",
                          (cid, now))
            if not item:
                nxt = db.scalar("SELECT MIN(next_attempt_at) AS n FROM email_queue WHERE campaign_id=%s "
                                "AND status='pending'", (cid,))
                status_map[cid] = {"state": "waiting", "message": "Waiting to retry temporary failures",
                                   "next_at": nxt.isoformat(timespec="seconds") if nxt else None}
                continue

            claimed = db.execute("UPDATE email_queue SET status='sending', locked_at=%s "
                                 "WHERE id=%s AND status='pending'", (now, item["id"])).rowcount
            if not claimed:
                continue

            self._last_campaign_send[cid] = time.time()
            status_map[cid] = {"state": "sending", "message": f"Sending to {item['email']}"}
            self.state["campaigns"] = status_map
            self._process(db, camp, account, item, settings)
            self.state["campaigns"] = status_map
            return True  # one message per tick: interval checks run again before the next

        self.state["campaigns"] = status_map
        return False

    # ------------------------------------------------------------- process
    def _process(self, db, camp, account, item, settings):
        cid = camp["id"]
        contact = db.one("SELECT * FROM contacts WHERE id=%s", (item["contact_id"],))
        if not contact or contact["status"] != "active":
            db.execute("UPDATE email_queue SET status='suppressed', locked_at=NULL, last_error=%s WHERE id=%s",
                       ("Contact unsubscribed, bounced or deleted", item["id"]))
            return

        unsub = unsubscribe_url(contact["id"], cid) if camp["include_unsubscribe"] else None
        try:
            subject, html_body, text_body = build_email(camp["subject"], camp["body_html"], camp["body_text"],
                                                        contact, camp["include_unsubscribe"], unsub or "")
            msg = build_message(account, contact["email"], contact.get("name"), subject, html_body, text_body,
                                unsub)
            message_id = send_message(account, msg, services.save_refreshed_token(db, account["id"]))
        except SendError as err:
            self._handle_error(db, camp, account, item, settings, err)
            return
        except Exception as exc:
            # Unexpected (e.g. template bug): never guess - put back and pause for review.
            log.error("Unexpected error sending queue item %s: %s\n%s", item["id"], exc, traceback.format_exc())
            db.execute("UPDATE email_queue SET status='pending', locked_at=NULL, last_error=%s WHERE id=%s",
                       (f"Unexpected error: {exc}"[:1000], item["id"]))
            services.pause_campaign(db, cid, f"Unexpected error: {exc}")
            return

        now = datetime.now()
        db.execute("UPDATE email_queue SET status='sent', sent_at=%s, locked_at=NULL, last_error=NULL, "
                   "message_id=%s WHERE id=%s", (now, str(message_id)[:255], item["id"]))
        db.execute("UPDATE smtp_accounts SET last_sent_at=%s, last_error=NULL WHERE id=%s", (now, account["id"]))
        self._log(db, cid, item["id"], contact["id"], account["id"], contact["email"], camp["name"], subject,
                  "sent", None, item["retry_count"])
        self._consecutive_errors[cid] = 0
        self._after_send(db, camp, settings, now)
        services.complete_if_done(db, cid)

    def _after_send(self, db, camp, settings, now):
        counter = int(camp["batch_counter"] or 0) + 1
        if counter >= int(settings["batch_size"]) and int(settings["batch_pause_seconds"]) > 0:
            until = now + timedelta(seconds=int(settings["batch_pause_seconds"]))
            db.execute("UPDATE campaigns SET batch_counter=0, batch_pause_until=%s WHERE id=%s", (until, camp["id"]))
        else:
            db.execute("UPDATE campaigns SET batch_counter=%s WHERE id=%s",
                       (counter % max(int(settings["batch_size"]), 1), camp["id"]))

    def _handle_error(self, db, camp, account, item, settings, err):
        cid, now = camp["id"], datetime.now()
        retry_count = int(item["retry_count"])

        if err.needs_intervention:
            # Message was not delivered: return it to the queue untouched and stop the campaign.
            db.execute("UPDATE email_queue SET status='pending', locked_at=NULL, last_error=%s WHERE id=%s",
                       (err.message, item["id"]))
            db.execute("UPDATE smtp_accounts SET last_error=%s WHERE id=%s", (err.message, account["id"]))
            label = {"auth": "Authentication error", "rate_limit": "Rate limit reached",
                     "config": "Sending account problem"}[err.kind]
            reason = err.message if err.message.lower().startswith(label.lower()) else f"{label}: {err.message}"
            services.pause_campaign(db, cid, reason)
            self._log(db, cid, item["id"], item["contact_id"], account["id"], item["email"], camp["name"],
                      camp["subject"], "retry", f"Campaign paused - {err.message}", retry_count)
            log.warning("Campaign %s paused: %s", cid, err.message)
            return

        # The provider was contacted - keep pacing even after failures.
        db.execute("UPDATE smtp_accounts SET last_sent_at=%s WHERE id=%s", (now, account["id"]))

        if err.kind == "temporary" and retry_count < int(settings["max_retries"]):
            retry_count += 1
            delay = int(settings["retry_delay_seconds"]) * (2 ** (retry_count - 1))
            db.execute("UPDATE email_queue SET status='pending', locked_at=NULL, retry_count=%s, "
                       "next_attempt_at=%s, last_error=%s WHERE id=%s",
                       (retry_count, now + timedelta(seconds=delay), err.message, item["id"]))
            self._log(db, cid, item["id"], item["contact_id"], account["id"], item["email"], camp["name"],
                      camp["subject"], "retry", f"{err.message} (retry {retry_count} in {delay}s)", retry_count)
        else:
            db.execute("UPDATE email_queue SET status='failed', locked_at=NULL, last_error=%s WHERE id=%s",
                       (err.message, item["id"]))
            self._log(db, cid, item["id"], item["contact_id"], account["id"], item["email"], camp["name"],
                      camp["subject"], "failed", err.message, retry_count)
            if err.bounce:
                db.execute("UPDATE contacts SET status='bounced', bounced_at=%s WHERE id=%s AND status='active'",
                           (now, item["contact_id"]))

        if err.kind == "temporary":
            n = self._consecutive_errors.get(cid, 0) + 1
            self._consecutive_errors[cid] = n
            if n >= Config.MAX_CONSECUTIVE_ERRORS:
                self._consecutive_errors[cid] = 0
                services.pause_campaign(db, cid, f"{n} consecutive sending errors - check your connection or "
                                                 f"account. Last error: {err.message}")
        else:
            self._consecutive_errors[cid] = 0
        services.complete_if_done(db, cid)

    @staticmethod
    def _log(db, campaign_id, queue_id, contact_id, account_id, email, campaign_name, subject, status, error,
             retry_count):
        db.execute("INSERT INTO email_logs (campaign_id, queue_id, contact_id, smtp_account_id, recipient_email, "
                   "campaign_name, subject, status, error_message, retry_count, created_at) "
                   "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                   (campaign_id, queue_id, contact_id, account_id, email, campaign_name,
                    (subject or "")[:500], status, (error or None) and str(error)[:1000], retry_count,
                    datetime.now()))


worker = EmailWorker()
