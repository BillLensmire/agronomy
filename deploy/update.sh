#!/usr/bin/env bash
# Update an existing install from a fresh checkout. Run as root from that checkout:
#   git pull && sudo ./deploy/update.sh
# Backs up the database first, then syncs code, rebuilds, restarts. STANDARD.md F.4, F.7.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$(dirname "$HERE")"
source "$HERE/deploy.conf"

[ "$(id -u)" -eq 0 ] || { echo "Run as root (sudo)."; exit 1; }
[ -f "$APP_DIR/.env" ] || { echo "$APP_DIR is not installed; run install.sh first."; exit 1; }

"$HERE/backup-db.sh"
"$HERE/sync-code.sh" "$SRC" "$APP_DIR"
"$HERE/build.sh" "$APP_DIR" "$PYTHON"

# Re-apply the service unit and nginx site so template changes in the repo reach the server.
render "$HERE/service.template" > "/etc/systemd/system/$APP_NAME.service"
systemctl daemon-reload
render "$HERE/nginx.conf" > "/tmp/$APP_NAME.nginx.new"
if grep -q 'listen 443' "/etc/nginx/sites-available/$APP_NAME"; then
    echo "NOTE: nginx site was extended by certbot; not overwritten. Merge changes from deploy/nginx.conf by hand if needed."
else
    install -m 644 "/tmp/$APP_NAME.nginx.new" "/etc/nginx/sites-available/$APP_NAME"
fi
rm -f "/tmp/$APP_NAME.nginx.new"
# Maintenance mode hook (see maintenance-on.sh). Idempotent: patches sites extended by certbot, and sites
# that only had the hook on "location /". Every proxied location must include the switch.
SITE="/etc/nginx/sites-available/$APP_NAME"
MAINT_INC="/etc/nginx/$APP_NAME-maintenance.conf"
[ -f "$MAINT_INC" ] || echo "# maintenance off" > "$MAINT_INC"
cp -p "$SITE" "$SITE.pre-update"
grep -q 'location = /maintenance.html' "$SITE" || \
    sed -i "/^    location \/ {\$/i\\    error_page 503 /maintenance.html;\\n    location = /maintenance.html { internal; root $APP_DIR/deploy; }\\n" "$SITE"
for LOC in '    location / {' "    location ~ ^$LOGIN_PATH {" '    location ~ ^/admin/login/ {' '    location /admin/ {'; do
    awk -v loc="$LOC" -v inc="        include $MAINT_INC;" \
        '{ print } $0 == loc { if ((getline nxt) > 0) { if (nxt != inc) print inc; print nxt } }' \
        "$SITE" > "$SITE.new" && cat "$SITE.new" > "$SITE"
    rm -f "$SITE.new"
done
if nginx -t; then
    systemctl reload nginx
    rm -f "$SITE.pre-update"
else
    # Do not leave a broken site behind; the app still gets restarted below.
    cp -p "$SITE.pre-update" "$SITE"
    echo "WARNING: nginx rejected the updated site; restored the previous one ($SITE.pre-update kept). Fix deploy/nginx.conf and re-run."
fi

if [ -f "$HERE/local-update.sh" ]; then
    echo "== App-specific steps (deploy/local-update.sh)"
    source "$HERE/local-update.sh"
fi

systemctl restart "$APP_NAME"
echo "Updated. Check: systemctl status $APP_NAME"
