#!/usr/bin/env bash
# First-time install on Debian 13 or Ubuntu 24.04 (Python 3.12+ needed for Django 6; Ubuntu 22.04 is too old). Run as root from a checkout of the project:
#   sudo ./deploy/install.sh
# Reads deploy/deploy.conf (APP_NAME, DOMAIN, EMAIL, WSGI_MODULE are required).
# The domain must already point at this server: the script gets a Let's Encrypt certificate and
# redirects all HTTP to HTTPS.
#   SKIP_SSL=1             plain HTTP only (testing before DNS is ready)
#   SKIP_FIREWALL=1        leave ufw alone (the cloud provider's firewall already does it)
#   SKIP_SSH_HARDENING=1   leave sshd alone
# Safe to re-run: it keeps an existing .env and database.
# DB_ENGINE (postgres or sqlite) is set in deploy.conf; engine-specific steps are in deploy/db/.
# STANDARD.md: A.4, E.1 to E.11, F.1, F.4.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$(dirname "$HERE")"
source "$HERE/deploy.conf"

[ "$(id -u)" -eq 0 ] || { echo "Run as root (sudo)."; exit 1; }
SKIP_SSL="${SKIP_SSL:-}"
if [ -n "$SKIP_SSL" ]; then SCHEME=http; HTTPS=False; else SCHEME=https; HTTPS=True; fi

echo "== Packages"
apt-get update
# cron, openssl, sudo, curl and python3-systemd are not in every minimal Debian image (cron writes the backup job;
# fail2ban reads sshd logins from the journal on Debian 13, which has no auth.log).
apt-get install -y nginx $(db_packages) rsync python3 python3-venv python3-dev certbot python3-certbot-nginx ufw fail2ban unattended-upgrades \
    cron openssl sudo curl ca-certificates python3-systemd
[ -z "$OFFSITE_REMOTE" ] || apt-get install -y rclone

echo "== Database ($DB_ENGINE)"
db_setup
db_check_exposure

echo "== Code to $APP_DIR"
mkdir -p "$APP_DIR"
"$HERE/sync-code.sh" "$SRC" "$APP_DIR"

echo "== Environment file"
if [ ! -f "$APP_DIR/.env" ]; then
    [ -n "$DB_ENV_READY" ] || { echo "No .env and the database already exists. Create $APP_DIR/.env by hand from deploy/env.production.example."; exit 1; }
    SECRET_KEY="$(openssl rand -base64 48 | tr -d '\n/+=')"
    render "$HERE/env.production.example" | sed \
        -e "s|__SECRET_KEY__|$SECRET_KEY|" \
        -e "s|__SCHEME__|$SCHEME|" \
        -e "s|__HTTPS__|$HTTPS|" \
        -e "s|__DATABASE_URL__|$(db_url)|" > "$APP_DIR/.env"
    echo "Wrote $APP_DIR/.env (review TIME_ZONE and the mail settings; do not print the file)."
fi
# Optional app-specific settings (deploy/env.app.example): appended once, with the same placeholders plus
# __FERNET_KEY__. Keeps the standard env.production.example untouched (E.12).
if [ -f "$HERE/env.app.example" ] && ! grep -q '^# --- app settings ---' "$APP_DIR/.env"; then
    { echo; echo '# --- app settings ---'
      render "$HERE/env.app.example" | sed -e "s|__FERNET_KEY__|$(openssl rand -base64 32 | tr '+/' '-_' | tr -d '\n')|"; } >> "$APP_DIR/.env"
fi
chown root:www-data "$APP_DIR/.env"
chmod 640 "$APP_DIR/.env"

echo "== Python environment, migrations, static files"
"$HERE/build.sh" "$APP_DIR" "$PYTHON"

echo "== systemd"
render "$HERE/service.template" > "/etc/systemd/system/$APP_NAME.service"
systemctl daemon-reload
systemctl enable --now "$APP_NAME"

echo "== Nightly database backup (2:00)"
echo "0 2 * * * root $APP_DIR/deploy/backup-db.sh >> /var/log/$APP_NAME-backup.log 2>&1" > "/etc/cron.d/$APP_NAME-backup"
chmod 644 "/etc/cron.d/$APP_NAME-backup"

echo "== nginx"
install -m 644 "$HERE/nginx-proxy.conf" "/etc/nginx/$APP_NAME-proxy.conf"
{
    if [ -n "$ADMIN_ALLOW" ]; then
        for ip in $ADMIN_ALLOW; do echo "allow $ip;"; done
        echo "deny all;"
    else
        echo "# ADMIN_ALLOW is empty: /admin/ is open to anyone (it still requires a staff login)."
    fi
} > "/etc/nginx/$APP_NAME-admin-acl.conf"
chmod 644 "/etc/nginx/$APP_NAME-admin-acl.conf"
[ -f "/etc/nginx/$APP_NAME-locations.conf" ] || echo "# no app-specific locations" > "/etc/nginx/$APP_NAME-locations.conf"
[ -f "/etc/nginx/$APP_NAME-maintenance.conf" ] || echo "# maintenance off" > "/etc/nginx/$APP_NAME-maintenance.conf"
render "$HERE/nginx.conf" > "/etc/nginx/sites-available/$APP_NAME"
ln -sf "/etc/nginx/sites-available/$APP_NAME" "/etc/nginx/sites-enabled/$APP_NAME"
nginx -t
systemctl reload nginx

if [ -z "$SKIP_SSL" ]; then
    echo "== Let's Encrypt certificate (HTTP redirects to HTTPS)"
    certbot --nginx -d "$DOMAIN" -m "$EMAIL" --agree-tos --no-eff-email \
        --redirect --non-interactive --keep-until-expiring
    systemctl list-timers certbot.timer --no-pager || true
fi

echo "== Catch-all for unknown host names and bare-IP scans"
# NOTE: only one default_server may exist per server. On a host with several apps, the first app
# installed owns this; later installs overwrite their own copy harmlessly because nginx -t guards it.
rm -f /etc/nginx/sites-enabled/default
render "$HERE/nginx-default.conf" > "/etc/nginx/sites-available/00-$APP_NAME-default"
if [ -z "$SKIP_SSL" ]; then
    cat >> "/etc/nginx/sites-available/00-$APP_NAME-default" <<'NGINX'

server {
    listen 443 ssl default_server;
    listen [::]:443 ssl default_server;
    server_name _;
    ssl_reject_handshake on;
}
NGINX
fi
ln -sf "/etc/nginx/sites-available/00-$APP_NAME-default" "/etc/nginx/sites-enabled/00-$APP_NAME-default"
if nginx -t; then
    systemctl reload nginx
else
    echo "WARNING: the catch-all block was rejected by nginx (another app probably owns the default_server); removing it. The site itself is unaffected."
    rm -f "/etc/nginx/sites-enabled/00-$APP_NAME-default"
    systemctl reload nginx
fi

echo "== Automatic security updates (reboots at 04:00 when a kernel needs it)"
install -m 644 "$HERE/unattended-upgrades.conf" /etc/apt/apt.conf.d/52app-upgrades
echo 'APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";' > /etc/apt/apt.conf.d/20auto-upgrades

echo "== SSH hardening (keys only)"
# Only when a key is already installed for root or the sudo user; otherwise this would lock you out.
SSH_USER="${SUDO_USER:-root}"
SSH_HOME="$(getent passwd "$SSH_USER" | cut -d: -f6)"
if [ -z "${SKIP_SSH_HARDENING:-}" ] && { [ -s "$SSH_HOME/.ssh/authorized_keys" ] || [ -s /root/.ssh/authorized_keys ]; }; then
    mkdir -p /etc/ssh/sshd_config.d
    # Shared by every app on this host, so the file name is not app-specific.
    install -m 644 "$HERE/sshd-hardening.conf" /etc/ssh/sshd_config.d/00-hardening.conf
    if [ "$SSH_USER" != root ] && [ -s "$SSH_HOME/.ssh/authorized_keys" ]; then
        echo "PermitRootLogin no" >> /etc/ssh/sshd_config.d/00-hardening.conf
    else
        echo "PermitRootLogin prohibit-password" >> /etc/ssh/sshd_config.d/00-hardening.conf
        echo "NOTE: you are root-only. Create a sudo user with your key, then set PermitRootLogin no."
    fi
    if sshd -t; then
        systemctl reload ssh 2>/dev/null || systemctl reload sshd
        echo "SSH now needs a key. Test a NEW login in another terminal before closing this one."
    else
        echo "WARNING: sshd rejected the hardening file; removing it."
        rm -f /etc/ssh/sshd_config.d/00-hardening.conf
    fi
else
    echo "Skipped: no authorized SSH key found (or SKIP_SSH_HARDENING set). See STANDARD.md E.8."
fi

echo "== Firewall (ssh, http, https only) and fail2ban"
if [ -z "${SKIP_FIREWALL:-}" ]; then
    ufw allow OpenSSH
    ufw allow 'Nginx Full'
    ufw --force enable
fi
install -m 644 "$HERE/fail2ban-jail.local" "/etc/fail2ban/jail.d/$APP_NAME.local"
systemctl enable --now fail2ban
systemctl restart fail2ban

# Optional app-specific steps (extra packages, seed data, groups). Not part of the standard.
if [ -f "$HERE/local-install.sh" ]; then
    echo "== App-specific steps (deploy/local-install.sh)"
    source "$HERE/local-install.sh"
fi

cat <<MSG

Installed. Next steps:
  1. Create the first user:   sudo -u www-data sh -c 'cd $APP_DIR && venv/bin/python manage.py createsuperuser'
  2. Confirm the headers from your workstation:   app-hardening/check.sh <repo-dir> https://$DOMAIN
  3. Test a backup restore once (STANDARD.md F.5), and record the date.
MSG
