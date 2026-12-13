# Email Automation System

A complete email automation dashboard that runs on your own Windows laptop,
or online 24/7 on a cloud server that you can use from your phone
(**see [DEPLOY.md](DEPLOY.md)**, including a $0 hosting option).

| Dashboard | Campaigns | Phone | Dark mode |
|---|---|---|---|
| ![Dashboard](docs/screenshots/02-dashboard.jpg) | ![Campaigns](docs/screenshots/05-campaigns.jpg) | ![Phone](docs/screenshots/12-mobile-dashboard.jpg) | ![Dark](docs/screenshots/13-dark-dashboard.jpg) |

**Quick links:** [Windows install](#windows-installation-step-by-step) ·
[Free online hosting](DEPLOY.md#free-option-oracle-cloud-always-free--duckdns-0) ·
[Connect Gmail](#connecting-an-email-account)
Upload an Excel/CSV list of contacts, write a personalised email, and the
background worker sends it **one message at a time**, respecting your sending
interval, batch size, daily limit and schedule. Progress survives restarts, and
no recipient ever receives the same campaign twice.

- **Frontend:** HTML, CSS, JavaScript, Bootstrap 5 (all assets bundled, works offline)
- **Backend:** Python Flask
- **Database:** MySQL 8 (MariaDB 10.5+ also works)
- **Sending:** SMTP (incl. Gmail App Passwords) or the Gmail API with OAuth 2.0
- **Import/Export:** Pandas + OpenPyXL
- **Background processing:** a persistent MySQL-backed queue processed by a worker thread
- **Online / mobile:** Docker Compose with automatic HTTPS (Caddy), installable on
  Android and iPhone home screens, step-by-step guide in [DEPLOY.md](DEPLOY.md)

---

## Features

| Area | What you get |
|---|---|
| Dashboard | Total contacts, campaigns, sent, pending, failed, remaining, completion %, 14-day chart, live campaign progress, recent activity |
| Contacts | Excel/CSV import with automatic e-mail column detection, validation, de-duplication, column mapping, groups, search/filter, edit, delete, bulk actions, Excel export |
| Campaigns | Subject + HTML (visual or source) + plain-text bodies, personalisation (`{{name}}`, `{{email}}`, `{{first_name\|fallback}}`, any imported column), preview (desktop/mobile/text), test email, recipients by group or all contacts, duplicate |
| Automation | Start / Pause / Resume / Stop, interval (seconds or minutes), max per day, batch size + pause between batches, automatic retry with exponential back-off, weekday/time schedule, live status ("next email in 12s", "daily limit reached") |
| Queue | One message at a time, atomic claiming, unique per campaign+recipient, survives restarts, never re-sends a message that may already have been delivered |
| Logs | Recipient, campaign, subject, date/time, status, error, retry count; filters; export to Excel |
| Compliance | Unsubscribe link + RFC 8058 one-click `List-Unsubscribe` header, automatic suppression of unsubscribed and bounced addresses |
| Safety | Pauses the campaign on authentication errors, rate limits, or repeated failures — it never tries to work around provider limits |
| Appearance | Light and dark mode (toggle in the top bar; follows your Windows setting until you choose, and is remembered per browser), responsive down to phone size |
| Security | Admin login, CSRF protection, passwords/tokens encrypted at rest (or kept only in `.env`), never sent to the browser or written to logs |

---

## Windows installation (step by step)

### 1. Install the prerequisites

1. **Python 3.10 or newer** — <https://www.python.org/downloads/windows/>
   During setup tick **"Add python.exe to PATH"**.
2. **MySQL Server 8** — <https://dev.mysql.com/downloads/installer/>
   Choose *Server only* (or *Developer Default*), set a **root password** and keep the
   default port **3306**. Make sure the Windows service **MySQL80** is running
   (`Win + R` → `services.msc`).

Check both in a new **Command Prompt**:

```bat
python --version
mysql --version
```

(`mysql` may not be on PATH — that is fine, the app does not need the client.)

### 2. Set up the project

Download the code: on GitHub click **Code → Download ZIP** and unzip it, or run
`git clone https://github.com/abhishekcodee/Mail-automate.git`.

Open **Command Prompt** in the project folder (the one containing `app.py`):

```bat
cd C:\path\to\Mail-automate
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
notepad .env
```

In `.env` set at least your MySQL password:

```ini
DB_USER=root
DB_PASSWORD=your-mysql-root-password
```

Optionally generate a fixed secret key and paste it into `SECRET_KEY`:

```bat
python -c "import secrets; print(secrets.token_hex(32))"
```

(If you leave it, a key is generated once and stored in `instance\secret_key`.
Keep that file — it encrypts your stored SMTP passwords.)

### 3. Run it

```bat
python app.py
```

The app creates the `email_automation` database and all tables automatically,
starts the sending worker and opens <http://127.0.0.1:5000> in your browser.
On first visit you create your admin account.

Next time, just run:

```bat
venv\Scripts\activate
python app.py
```

or double-click **`start.bat`**.

> Prefer to create the database by hand? Run `mysql -u root -p < database\schema.sql`.
> The app will detect the existing tables.

---

## Connecting an email account

Open **Email Accounts** in the sidebar. Until an account is configured,
campaigns cannot start (you'll see a clear message).

### Option A — Gmail with an App Password (quickest)

1. Turn on **2-Step Verification**: <https://myaccount.google.com/security>
2. Create an App Password: <https://myaccount.google.com/apppasswords>
   (name it "Email Automation"). Copy the 16-character password.
3. In the app click **Gmail · App Password**, enter your Gmail address as
   *From e-mail* and *Username*, paste the App Password, and save.
4. Click **Test connection**.

Or put it in `.env` instead of the database (the password then never leaves `.env`):

```ini
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_SECURITY=starttls
SMTP_USERNAME=you@gmail.com
SMTP_PASSWORD=abcdefghijklmnop
SMTP_FROM_EMAIL=you@gmail.com
SMTP_FROM_NAME=Your Name
SMTP_DAILY_LIMIT=400
```

Restart the app — an account called **Default (.env)** appears.

### Option B — Gmail API with OAuth 2.0 (most secure)

1. Go to <https://console.cloud.google.com/>, create a project.
2. **APIs & Services → Library →** enable **Gmail API**.
3. **OAuth consent screen:** User type *External*, fill in the app name, add your
   Gmail address under **Test users**.
4. **Credentials → Create credentials → OAuth client ID**, type **Web application**,
   Authorised redirect URI: `http://127.0.0.1:5000/oauth/google/callback`
   (on a cloud server: `https://YOUR-DOMAIN/oauth/google/callback`, see DEPLOY.md)
5. Download the JSON, rename it **`credentials.json`** and put it in the project folder
   (or set `GOOGLE_CLIENT_SECRETS_FILE` in `.env`).
6. In the app click **Gmail API · OAuth 2.0**, save, then **Connect with Google**.

Only the `gmail.send` scope is requested. The token is encrypted in the database
and refreshed automatically; if it is revoked, campaigns pause with a clear message.

### Option C — any other SMTP server

Outlook/Office 365 (`smtp.office365.com:587`, STARTTLS), Zoho, your web host,
Amazon SES, SendGrid, Mailgun… Choose **Other SMTP server** and enter the details.

### Sending limits

Set each account's **daily limit** below your provider's limit
(Gmail ≈ 500/day for free accounts, ≈ 2,000/day for Google Workspace).
The effective limit is the lower of the account limit and **Automation → Max emails / day**.
Test emails count too. The app never exceeds these limits.

---

## Typical workflow

1. **Contacts → Import:** drop your `.xlsx` or `.csv`. The e-mail column is detected
   automatically (you can change the mapping). Invalid addresses and duplicates are
   skipped and reported. Put the import into a group, e.g. "Trade show 2026".
   A sample file is included: `sample_contacts.csv`.
2. **Campaigns → New campaign:** name, subject, body. Click the variable chips to insert
   `{{first_name}}`, `{{company}}` etc. Any extra column from your file is available too
   (column `City` → `{{city}}`). Use `{{first_name|there}}` for a fallback.
3. Choose **recipients** (groups or all active contacts) and **Save**.
4. **Preview** with real contacts, then **Send test** to yourself.
5. **Automation:** set the interval (e.g. 30 seconds), daily max, batch size, schedule.
6. **Start**. Watch live progress on the Dashboard, Campaigns or Automation page.
   Pause, resume or stop at any time.
7. **Email Logs:** filter and **Export to Excel**.

### How the queue works

For each running campaign the worker:

1. picks the next pending recipient,
2. atomically marks it *sending* (so it can never be picked twice),
3. personalises and sends the email,
4. records *sent* / *retry* / *failed* and writes a log row,
5. waits for the interval (and the batch pause, daily limit and schedule),
6. continues until no recipients are left → campaign **completed**.

| Situation | What happens |
|---|---|
| Temporary error (network, 4xx) | Retried later: delay × 2ⁿ, up to *Max retries*, then *failed* |
| Recipient rejected (5xx, e.g. user unknown) | *Failed*; contact marked **bounced** and suppressed everywhere |
| Wrong password / revoked token | Campaign **paused** with the reason; message stays queued |
| Provider rate limit / quota | Campaign **paused** with the reason; message stays queued |
| 5 consecutive temporary errors | Campaign **paused** (configurable `MAX_CONSECUTIVE_ERRORS`) |
| App closed or PC restarted | Running campaigns continue automatically on next start |
| App crashed in the middle of a send | That one message is marked *failed* (not re-sent, to avoid a duplicate). Use **Retry failed** if it was not delivered |
| App started twice | Only one instance sends (MySQL lock); the other shows a warning |

Stopping a campaign cancels the unsent messages; **Start again** sends only the
recipients who have not received it yet.

---

## Unsubscribe links — important

Every campaign (unless you switch it off) gets an unsubscribe footer and a
one-click `List-Unsubscribe` header. Unsubscribed contacts are suppressed
in all campaigns immediately.

The link uses `APP_BASE_URL`. With the default `http://127.0.0.1:5000`,
**recipients cannot open it**, because it points to their own computer. For real
campaigns, either:

- run it on a cloud server with your own domain ([DEPLOY.md](DEPLOY.md)). This is
  set up automatically there, **or**
- expose the app with a tunnel (e.g. Cloudflare Tunnel / ngrok) and set
  `APP_BASE_URL=https://your-tunnel-address`, **or**
- write your own opt-out instruction into the body (e.g. "reply STOP") and mark those
  contacts *Unsubscribed* in the Contacts page.

---

## Legal & good practice

Only email business contacts who have consented or with whom you otherwise
have a valid legal basis (GDPR, CAN-SPAM, CASL, PECR…). Identify yourself,
honour unsubscribe requests promptly, and keep volumes within your provider's
limits. Bulk unsolicited email can get your account suspended.

---

## Project structure

```
email-automation/
├── app.py                  # entry point: python app.py
├── config.py               # settings loaded from .env
├── requirements.txt
├── .env.example
├── start.bat               # Windows launcher
├── DEPLOY.md               # run it online 24/7 / on your phone
├── Dockerfile, docker-compose.yml, Caddyfile, .env.server.example
├── secrets/                # credentials.json on the cloud server
├── sample_contacts.csv
├── database/
│   └── schema.sql          # all tables, keys and indexes
├── core/
│   ├── db.py               # MySQL connection helper + schema bootstrap
│   ├── security.py         # CSRF, login, encryption, unsubscribe tokens
│   ├── importer.py         # Excel/CSV reading, column detection, validation
│   ├── personalize.py      # {{variables}}, unsubscribe footer, HTML→text
│   ├── mailer.py           # SMTP + Gmail API sending, error classification
│   ├── services.py         # settings, limits, schedule, queue helpers
│   ├── ratelimit.py        # failed-login lockout
│   └── worker.py           # background sending worker
├── routes/
│   ├── auth.py             # setup, login, logout, dashboard page
│   ├── api_contacts.py     # contacts, groups, import, export
│   ├── api_campaigns.py    # campaigns, recipients, controls, preview, test, templates
│   ├── api_accounts.py     # sending accounts, Google OAuth
│   ├── api_system.py       # dashboard stats, automation settings/status, logs
│   └── public.py           # unsubscribe pages
├── templates/              # Jinja2 pages
└── static/                 # CSS, JS, icons, PWA manifest, bundled Bootstrap/Chart.js/fonts
```

### Database tables

`users`, `contacts`, `contact_groups`, `contact_group_members`, `campaigns`,
`campaign_contacts`, `email_templates`, `email_queue`, `email_logs`,
`smtp_accounts`, `automation_settings` — with foreign keys (cascade / set null),
unique keys that make duplicate sends impossible, and indexes for the queue,
logs and daily-limit lookups.

### REST API (used by the dashboard, all under `/api`, login + CSRF header required)

| Method | Path | Purpose |
|---|---|---|
| GET | `/dashboard` | statistics |
| GET/POST | `/contacts` | list (search/filter/paginate) / create |
| GET/PUT/DELETE | `/contacts/<id>` | read / update / delete |
| POST | `/contacts/bulk` | delete, set status, add/remove group |
| POST | `/contacts/import/preview`, `/contacts/import/commit` | two-step import |
| GET | `/contacts/export` | Excel export |
| GET/POST/PUT/DELETE | `/groups[/<id>]` | groups |
| GET/POST/PUT/DELETE | `/campaigns[/<id>]` | campaigns |
| POST | `/campaigns/<id>/start\|pause\|resume\|stop\|retry-failed\|duplicate` | controls |
| GET/POST | `/campaigns/<id>/recipients`, `/recipients/remove` | recipient list |
| POST | `/campaigns/preview`, `/campaigns/test` | preview / test email |
| GET/POST/PUT/DELETE | `/templates[/<id>]` | templates |
| GET/PUT | `/automation/settings` | sending rules |
| GET | `/automation/status` | live worker + campaign status |
| GET | `/logs`, `/logs/export` | history / Excel |
| GET/POST/PUT/DELETE | `/accounts[/<id>]`, `/accounts/<id>/test\|default\|disconnect` | sending accounts |

---

## Troubleshooting

| Problem | Fix |
|---|---|
| `Cannot connect to MySQL` on start | Start the **MySQL80** service; check `DB_HOST/DB_PORT/DB_USER/DB_PASSWORD` in `.env` |
| `Access denied for user` | Wrong `DB_PASSWORD`, or the user lacks `CREATE DATABASE` rights — create the DB with `database/schema.sql` as root |
| Gmail: `Username and Password not accepted` | Use an **App Password**, not your normal password; 2-Step Verification must be on |
| `Stored credential cannot be decrypted` | `SECRET_KEY`/`ENCRYPTION_KEY` changed or `instance\secret_key` was deleted — re-enter the account password |
| Campaign paused with "Rate limit reached" | Your provider throttled you. Wait (often until the next day), lower the daily limit or increase the interval, then **Resume** |
| Port 5000 in use | Set `APP_PORT=5050` and `APP_BASE_URL=http://127.0.0.1:5050` in `.env` |
| Emails land in spam | Send from a real domain with SPF/DKIM/DMARC, personalise content, keep a slower interval |
| `.xls` file not accepted | Open it in Excel and *Save As* `.xlsx` or `.csv` |

Stop the app with **Ctrl + C** in the console window. Sending resumes where it left
off the next time you start it.
