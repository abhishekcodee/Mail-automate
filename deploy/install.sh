#!/usr/bin/env bash
# One-command setup on a fresh Ubuntu server (Oracle Cloud Always Free, etc.)
#
#   git clone https://github.com/abhishekcodee/Mail-automate.git
#   cd Mail-automate
#   sudo bash deploy/install.sh
#
# Installs Docker, opens ports 80/443, writes .env with random secrets
# (asks for your domain), and starts the app with automatic HTTPS.
# Safe to run again: an existing .env is kept.
set -euo pipefail

cd "$(dirname "$0")/.."
APP_DIR="$(pwd)"

if [ "$(id -u)" -ne 0 ]; then
  echo "Please run with sudo:  sudo bash deploy/install.sh"
  exit 1
fi

say() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
# Random hex string of $1 characters (reads exactly enough bytes; no early pipe close)
rand() { od -An -tx1 -N "$(( ${1:-64} / 2 ))" /dev/urandom | tr -d ' \n'; }

# ---------------------------------------------------------------- Docker
if ! command -v docker >/dev/null 2>&1; then
  say "Installing Docker"
  curl -fsSL https://get.docker.com | sh
fi
systemctl enable --now docker >/dev/null 2>&1 || true
if [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != "root" ]; then
  usermod -aG docker "$SUDO_USER" || true
fi

# ---------------------------------------------------------------- Swap (small servers)
mem_mb=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)
if [ "$mem_mb" -lt 1900 ] && ! swapon --show | grep -q .; then
  say "Adding 2 GB swap (server has ${mem_mb} MB RAM)"
  fallocate -l 2G /swapfile || dd if=/dev/zero of=/swapfile bs=1M count=2048
  chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

# ---------------------------------------------------------------- Firewall
say "Opening ports 80 and 443 on this server"
if command -v ufw >/dev/null 2>&1 && ufw status | grep -q "Status: active"; then
  ufw allow 80/tcp >/dev/null; ufw allow 443/tcp >/dev/null; ufw allow 443/udp >/dev/null
fi
# Oracle Cloud Ubuntu images ship iptables rules that reject everything but SSH.
if iptables -S INPUT 2>/dev/null | grep -q "REJECT"; then
  for p in 80 443; do
    iptables -C INPUT -p tcp --dport "$p" -m state --state NEW -j ACCEPT 2>/dev/null \
      || iptables -I INPUT 5 -p tcp --dport "$p" -m state --state NEW -j ACCEPT
  done
  iptables -C INPUT -p udp --dport 443 -j ACCEPT 2>/dev/null || iptables -I INPUT 5 -p udp --dport 443 -j ACCEPT
  if command -v netfilter-persistent >/dev/null 2>&1; then netfilter-persistent save >/dev/null 2>&1 || true; fi
fi

# ---------------------------------------------------------------- .env
if [ ! -f .env ]; then
  say "Creating .env"
  public_ip=$(curl -fsS --max-time 5 https://api.ipify.org || echo "<this server's IP>")
  echo "Your domain must already point to this server (${public_ip})."
  echo "Use a subdomain such as mail.wokhman.in (add an A record for it at your DNS provider)."
  domain="${DOMAIN:-}"
  while ! printf '%s' "$domain" | grep -Eq '^[A-Za-z0-9.-]+\.[A-Za-z]{2,}$'; do
    read -r -p "Domain (e.g. mail.wokhman.in): " domain
    domain="${domain#http://}"; domain="${domain#https://}"; domain="${domain%%/*}"
  done
  setup_code=$(rand 12)
  cp .env.server.example .env
  sed -i \
    -e "s|^DOMAIN=.*|DOMAIN=${domain}|" \
    -e "s|^SECRET_KEY=.*|SECRET_KEY=$(rand 64)|" \
    -e "s|^SETUP_CODE=.*|SETUP_CODE=${setup_code}|" \
    -e "s|^DB_PASSWORD=.*|DB_PASSWORD=$(rand 32)|" \
    -e "s|^DB_ROOT_PASSWORD=.*|DB_ROOT_PASSWORD=$(rand 32)|" \
    .env
  chmod 600 .env
  [ -n "${SUDO_USER:-}" ] && chown "$SUDO_USER" .env || true
else
  say "Keeping existing .env"
  domain=$(grep -E '^DOMAIN=' .env | cut -d= -f2-)
  setup_code=$(grep -E '^SETUP_CODE=' .env | cut -d= -f2-)
fi
mkdir -p secrets

# ---------------------------------------------------------------- Start
say "Building and starting (first time takes a few minutes)"
docker compose up -d --build

say "Waiting for the app to become healthy"
for _ in $(seq 60); do
  if docker compose exec -T app python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:5000/healthz',timeout=3)" >/dev/null 2>&1; then
    ok=1; break
  fi
  sleep 5
done

echo
if [ "${ok:-0}" = 1 ]; then
  echo "============================================================"
  echo "  Done!  Open:  https://${domain}/setup"
  echo "  Setup code:   ${setup_code}"
  echo "  (also stored as SETUP_CODE in ${APP_DIR}/.env)"
  echo ""
  echo "  HTTPS may take a minute the first time."
  echo "  On your phone: open the address, sign in, then"
  echo "  'Add to Home screen' / 'Install app'."
  echo "============================================================"
else
  echo "The app did not report healthy yet. Check the logs with:"
  echo "  cd ${APP_DIR} && docker compose logs --tail 50 app"
  exit 1
fi
