#!/usr/bin/env bash
# One-command setup of RegenAgro on a clean Ubuntu 24.04 server (e.g. a new Linode).
# Run as root from a checkout of this repo, AFTER the server itself is hardened
# (server-setup.sh in server-provisioning: admin user, SSH keys, ufw, fail2ban):
#
#   git clone https://github.com/BillLensmire/agronomy.git && cd agronomy
#   sudo ./deploy/provision.sh garden.example.com you@example.com
#
# This is a thin, checked wrapper around deploy/install.sh (which does the real work: packages,
# PostgreSQL + pgvector, code in /var/www/regenagro, .env, gunicorn + worker units, nginx, Let's
# Encrypt, nightly backup, SSH/ufw/fail2ban/unattended-upgrades). It only adds preflight checks so a
# bad start fails before anything is installed. DOMAIN and EMAIL default to deploy.conf.
# Safe to re-run (install.sh keeps the existing .env and database).
#   SKIP_SSL=1  SKIP_FIREWALL=1  SKIP_SSH_HARDENING=1   are passed through to install.sh.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$(dirname "$HERE")"

[ "$(id -u)" -eq 0 ] || { echo "Run as root (sudo)." >&2; exit 1; }
[ -f "$SRC/manage.py" ] || { echo "manage.py not found in $SRC: run this from a checkout of the project." >&2; exit 1; }

# Arguments override deploy.conf (which reads DOMAIN / EMAIL from the environment).
[ -z "${1:-}" ] || export DOMAIN="$1"
[ -z "${2:-}" ] || export EMAIL="$2"
source "$HERE/deploy.conf"

echo "== Preflight"
. /etc/os-release
case "${ID:-}-${VERSION_ID:-}" in
    ubuntu-24.04|ubuntu-26.*|debian-13) ;;
    *) echo "!! Tested on Ubuntu 24.04 and Debian 13; this is ${PRETTY_NAME:-unknown}. Python 3.12+ is required." >&2
       exit 1 ;;
esac
case "$EMAIL" in
    *@example.invalid|"") echo "!! Pass a real Let's Encrypt address:  provision.sh DOMAIN you@example.com" >&2; exit 1 ;;
esac

# The certificate request fails (and can hit Let's Encrypt rate limits) if DNS is not ready.
if [ -z "${SKIP_SSL:-}" ]; then
    MY_IP="$(curl -4fsS --max-time 10 https://api.ipify.org 2>/dev/null || true)"
    DNS_IP="$(getent ahostsv4 "$DOMAIN" | awk 'NR==1{print $1}')"
    if [ -z "$DNS_IP" ]; then
        echo "!! $DOMAIN does not resolve yet. Create the A record first (or SKIP_SSL=1 to test over HTTP)." >&2; exit 1
    elif [ -n "$MY_IP" ] && [ "$DNS_IP" != "$MY_IP" ]; then
        echo "!! $DOMAIN resolves to $DNS_IP but this server is $MY_IP. Fix the A record (or SKIP_SSL=1)." >&2; exit 1
    fi
fi

# install.sh hardens sshd only when a key exists; say so now rather than silently skipping.
SSH_USER="${SUDO_USER:-root}"
SSH_HOME="$(getent passwd "$SSH_USER" | cut -d: -f6)"
if [ ! -s "$SSH_HOME/.ssh/authorized_keys" ] && [ ! -s /root/.ssh/authorized_keys ]; then
    echo "NOTE: no authorized SSH key found, so SSH hardening will be skipped (STANDARD.md E.8)."
fi

echo "== Installing $APP_NAME on $DOMAIN (database: $DB_ENGINE)"
"$HERE/install.sh"

cat <<MSG

Provisioned. Still to do by hand:
  1. Add your Claude key in the app (Settings), and review $APP_DIR/.env (TIME_ZONE, mail settings).
  2. Test a backup restore once and note the date (STANDARD.md F.5).
  3. Check headers from your workstation:  app-hardening/check.sh <repo-dir> https://$DOMAIN
MSG
