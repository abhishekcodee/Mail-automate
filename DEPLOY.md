# Run it online, 24/7 (and use it from your phone)

This guide moves the Email Automation System from your laptop to a small cloud
server. Once it is set up:

- the dashboard is at **https://your-domain** from any phone or computer,
- sending keeps going when your laptop is off,
- unsubscribe links in emails work for recipients (they can't reach `127.0.0.1`),
- you can install it on your phone's home screen like an app.

The server runs three containers with Docker Compose:

| Container | What it does |
|-----------|--------------|
| `caddy`   | Public web server. Gets a free HTTPS certificate automatically and forwards requests to the app. Only ports 80 and 443 are open. |
| `app`     | This application with its single sending worker (one process on purpose: never run two copies). |
| `db`      | MySQL 8.4. It is not reachable from the internet. Data lives in a Docker volume. |

**Cost:** a small virtual server (VPS) is usually about **$5–12 a month**. A domain
is about $10 a year, or you can use a free subdomain (see step 2).

---

## Free option: Oracle Cloud "Always Free" ($0)

Oracle Cloud gives every account a small server that is **free with no time limit**.
Use a subdomain of a domain you already own (or a free DuckDNS name). That's $0 a month.

> **Why not Render, Railway, Vercel, Netlify and similar?** Their free plans either put
> the app to sleep when nobody visits, or can't run a background process or MySQL at all.
> A sleeping app stops sending in the middle of a campaign, so they don't work for this app.

**A. Create the free server**

1. Sign up at <https://www.oracle.com/cloud/free/>. A card is needed to verify who you
   are; Always Free resources are not charged. Pick a **home region** close to you. It
   can't be changed later.
2. **Compute → Instances → Create instance**
   - **Image:** Canonical **Ubuntu 24.04**
   - **Shape:** *Ampere* **VM.Standard.A1.Flex**, 1–2 OCPU and 6–12 GB RAM (Always Free
     eligible). If Oracle says it is "out of capacity", try again later or pick another
     availability domain. The tiny *VM.Standard.E2.1.Micro* also works; the installer
     adds swap for it.
   - **SSH keys:** *Generate a key pair* and **download the private key**.
   - Click **Create** and copy the **Public IP address**.
3. **Open the web ports in Oracle's network:** on the instance page click the
   **Subnet → Security List → Add Ingress Rules**:
   - Source CIDR `0.0.0.0/0`, IP protocol TCP, destination port **80**
   - Source CIDR `0.0.0.0/0`, IP protocol TCP, destination port **443**

**B. Point your domain at the server**

Use a **subdomain**, e.g. `mail.wokhman.in`, so your main website keeps working.

- **Domain at GoDaddy (DNS managed by GoDaddy):** GoDaddy → **My Products → Domains →
  wokhman.in → DNS → Add New Record**:
  - Type **A**
  - Name **`mail`**
  - Value: the server's **public IP**
  - TTL: 1/2 hour

  Save.
- **Domain on Cloudflare (zone status *Active*):** **DNS → Add record**:
  - Type **A**
  - Name **`mail`**
  - IPv4: the server IP
  - **Proxy status: DNS only (grey cloud)**. Caddy handles HTTPS itself, and the orange
    proxy would hide visitors' real IPs from the login lockout.
- **No domain?** A free DuckDNS subdomain works too: create one at
  <https://www.duckdns.org> and set it to the server IP.

Wait a few minutes until `ping mail.wokhman.in` shows the server IP.

**C. Install (about 5 minutes)**

From your laptop (Windows PowerShell), connect with the downloaded key:

```powershell
ssh -i C:\path\to\ssh-key.key ubuntu@<server IP>
```

On the server:

```bash
sudo apt update && sudo apt -y install git
git clone https://github.com/abhishekcodee/Mail-automate.git
cd Mail-automate
sudo bash deploy/install.sh
```

The installer:
- installs Docker,
- opens ports 80/443 in the server's own firewall,
- asks for your domain (e.g. `mail.wokhman.in`),
- generates all passwords and keys into `.env`,
- starts everything.

At the end it prints your address and a **setup code**. Open
`https://your-domain/setup`, enter the code and create your admin account. Then follow
[step 7](#7-put-it-on-your-phone) to put it on your phone.

To update later: `cd Mail-automate && git pull && sudo docker compose up -d --build`.

> **Sending with Gmail on Oracle:** outbound port 25 is blocked, but ports **587/465**
> (Gmail SMTP with an App Password) and HTTPS (Gmail API) work.

The rest of this guide is the manual version, for any paid VPS provider. The same
installer works there too.

---

## 1. Rent a server

Any provider that sells an Ubuntu VPS works (Hetzner, DigitalOcean, Vultr, Linode,
AWS Lightsail, OVH and others).

- **Image:** Ubuntu 24.04 LTS
- **Size:** at least **2 GB RAM** (MySQL 8 is unhappy with 1 GB)
- **Login:** add your SSH key if the provider offers it

> **Check outbound mail ports.** Some providers block outgoing SMTP on new accounts
> (ports 25, 465 and 587). If you plan to send with **SMTP / Gmail App Password**,
> make sure port 587 or 465 is allowed, or ask support to unblock it. The **Gmail API**
> option sends over HTTPS (port 443) and is never blocked.

Note the server's **public IP address**.

## 2. Point a domain at the server

HTTPS needs a domain name, and Google sign-in (Gmail API) does not accept a bare IP address.

- **Your own domain:** at your domain registrar, add a DNS record
  `A  mail.yourdomain.com  →  <server IP>`.
- **Free option:** create a subdomain at <https://www.duckdns.org> (for example
  `mycompany-mail.duckdns.org`) and set it to the server IP.

Wait until `ping your-domain` shows the server IP (usually a few minutes).

## 3. Prepare the server

Connect with SSH (on Windows: PowerShell or Windows Terminal):

```bash
ssh root@<server IP>
```

Then:

```bash
# Updates and a basic firewall: SSH, HTTP and HTTPS only
apt update && apt -y upgrade
ufw allow OpenSSH && ufw allow 80 && ufw allow 443/tcp && ufw allow 443/udp && ufw --force enable

# Docker (official install script)
curl -fsSL https://get.docker.com | sh
```

## 4. Get the project

On the **server**:

```bash
apt -y install git
cd /opt && git clone https://github.com/abhishekcodee/Mail-automate.git email-automation
cd email-automation
```

> Shortcut: `sudo bash deploy/install.sh` does steps 5 and 6 for you.

## 5. Configure

```bash
cp .env.server.example .env
python3 -c "import secrets; print(secrets.token_hex(32))"   # run 4 times for 4 values
nano .env
```

Fill in:

| Setting | Value |
|---------|-------|
| `DOMAIN` | your domain from step 2, e.g. `mail.yourdomain.com` (no `https://`) |
| `SECRET_KEY` | a random value. **Moving your laptop data?** Use your laptop's key instead (see step 9). |
| `SETUP_CODE` | a random value. You type it once to create the admin account. |
| `DB_PASSWORD`, `DB_ROOT_PASSWORD` | two different random values |
| `SMTP_*` | optional. You can also add sending accounts later in the dashboard. |

Save with `Ctrl+O`, `Enter`, `Ctrl+X`, then protect the file:

```bash
chmod 600 .env
```

### Gmail API (only if you use the OAuth option)

1. In Google Cloud Console, open your OAuth client (**APIs & Services → Credentials**) and add
   this **Authorised redirect URI**: `https://YOUR-DOMAIN/oauth/google/callback`
   (keep the `127.0.0.1` one if you still use the laptop copy).
2. Add the domain under **OAuth consent screen → Authorised domains**.
3. Put the client file on the server as `secrets/credentials.json`:

   ```powershell
   # from your laptop
   scp credentials.json root@<server IP>:/opt/email-automation/secrets/credentials.json
   ```

4. After the app is running, open **Sending Accounts** and click **Connect with Google** again.
   Tokens from the laptop are tied to the old address.

## 6. Start it

```bash
docker compose up -d --build
docker compose logs -f app      # Ctrl+C to stop watching; the app keeps running
```

When you see `Email Automation System is running at https://your-domain`, open
**https://your-domain** in your browser. The first visit can take up to a minute while
Caddy gets the certificate.

On the **Create admin account** page, enter your `SETUP_CODE`, your name, e-mail and a
password of at least 12 characters.

The containers restart automatically after a crash or a server reboot.

## 7. Put it on your phone

Open **https://your-domain** on the phone and sign in.

- **Android (Chrome):** menu **⋮ → Install app** (or **Add to Home screen**).
- **iPhone (Safari):** **Share** button **→ Add to Home Screen**.

It opens full-screen like an app. Sending happens on the server, so you can close the
app or lose signal and campaigns keep running. Your contacts and data are not stored on
the phone.

## 8. Day-to-day commands

Run these in `/opt/email-automation`:

| Task | Command |
|------|---------|
| Status | `docker compose ps` |
| Live logs | `docker compose logs -f app` |
| Restart | `docker compose restart app` |
| Stop everything | `docker compose down` (data is kept) |
| Update to the latest version | `git pull && docker compose up -d --build` |

**Backups.** Back up the database every night, keep 14 days:

```bash
mkdir -p /opt/backups
crontab -e
# add this line:
15 3 * * * cd /opt/email-automation && docker compose exec -T db sh -c 'mysqldump -u root -p"$MYSQL_ROOT_PASSWORD" --single-transaction "$MYSQL_DATABASE"' | gzip > /opt/backups/db-$(date +\%F).sql.gz && find /opt/backups -name 'db-*.sql.gz' -mtime +14 -delete
```

Copy the backups off the server from time to time, and keep a copy of `.env` in a safe place.
Without `SECRET_KEY`, stored SMTP passwords and Google tokens cannot be decrypted.

## 9. Optional: move your existing laptop data

1. On the laptop, export the database (Command Prompt, in the MySQL `bin` folder or with MySQL on PATH):

   ```
   mysqldump -u root -p --single-transaction email_automation > backup.sql
   ```

2. Copy the laptop's key into the server's `.env` as `SECRET_KEY`. The key is the
   `SECRET_KEY` from the laptop's `.env` or, if that was left as `change-me…`, the contents of
   the laptop's `instance\secret_key` file. Copy `ENCRYPTION_KEY` too if you set one.
   Without the same key, saved SMTP passwords must be typed in again.
3. Upload and import, then restart the app:

   ```bash
   # laptop
   scp backup.sql root@<server IP>:/opt/email-automation/
   # server
   cd /opt/email-automation
   docker compose up -d db
   docker compose exec -T db sh -c 'mysql -u root -p"$MYSQL_ROOT_PASSWORD" "$MYSQL_DATABASE"' < backup.sql
   docker compose up -d --build
   rm backup.sql
   ```

You then sign in with your laptop's admin account, and `SETUP_CODE` is no longer used.

**Don't run both copies against the same Gmail account at the same time.** Each copy
counts its own daily limit, so together they could go over Gmail's limit. Pause or stop
campaigns on the laptop once the server is live.

---

## Security, built in

- HTTPS everywhere. Login cookies are `Secure` and `HttpOnly`, and HSTS is sent.
- The first admin account can only be created with `SETUP_CODE`, so a stranger can't
  claim a fresh server.
- **Failed logins:** after 5 failed sign-ins, that IP address and that account are locked
  for 15 minutes (`LOGIN_MAX_ATTEMPTS`).
- **Passwords:** on a public server they need at least 12 characters.
- MySQL and the app port are not exposed. Only Caddy (80/443) is.
- Credentials stay in `.env` and `secrets/`. They are never baked into the image, sent to
  the browser, or written to logs.
- Sending limits, the unsubscribe handling and the pause-on-error rules work exactly as on
  the laptop.

## Other ways to host

You can also run the image on a platform that hosts containers, with a managed MySQL.
Requirements:

- **Always on.** Exactly **one instance**, so no scale-to-zero and no serverless. The
  sending worker lives inside the app process.
- Set `APP_HOST=0.0.0.0`, `APP_BASE_URL=https://your-app-address`, `TRUST_PROXY=1`,
  `SETUP_CODE`, a fixed `SECRET_KEY`, and the `DB_*` values. Most platforms set `PORT`
  themselves, and the app reads it.
- **Managed MySQL:** set `DB_SSL=true` (or `DB_SSL_CA=/path/to/ca.pem`). If the
  database user may not create databases, create the database first; the tables are
  created automatically.

## Troubleshooting

| Problem | Fix |
|---------|-----|
| Browser says the site can't be reached | Check that DNS points to the server (`ping your-domain`), the firewall allows 80/443, and `docker compose ps` shows all three containers *running*. |
| Certificate error in the first minutes | Caddy is still getting the certificate. Check `docker compose logs caddy`. Ports 80 and 443 must be reachable from the internet. |
| "Set SETUP_CODE…" on the setup page | Add `SETUP_CODE` to `.env`, then run `docker compose up -d`. |
| "Too many failed sign-ins" | Wait 15 minutes, or run `docker compose restart app`. |
| SMTP "Cannot connect" | Your provider blocks outbound SMTP (step 1). Ask them to unblock it, or use the Gmail API option. |
| Google says `redirect_uri_mismatch` | The redirect URI in Google Cloud must be exactly `https://YOUR-DOMAIN/oauth/google/callback`. |
| Stored SMTP password "cannot be decrypted" | `SECRET_KEY` is different from the one used to save it. Restore the old key, or re-enter the password. |
