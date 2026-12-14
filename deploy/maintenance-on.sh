#!/usr/bin/env bash
# Maintenance mode ON: nginx answers 503 with deploy/maintenance.html on the site, /login/ and /admin/
# for everyone except the MAINTENANCE_BYPASS addresses (space-separated, in deploy.conf). Run as root:
#   sudo ./deploy/maintenance-on.sh            # or: sudo MAINTENANCE_BYPASS="1.2.3.4" ./deploy/maintenance-on.sh
#   sudo YES=1 ./deploy/maintenance-on.sh      # allow an empty bypass list (nobody gets in, including you)
# Needs the nginx hook, which install.sh and update.sh put in place. Turn off with maintenance-off.sh.
# STANDARD.md E.13.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$HERE/deploy.conf"

[ "$(id -u)" -eq 0 ] || { echo "Run as root (sudo)."; exit 1; }
SITE="/etc/nginx/sites-available/$APP_NAME"
INC="/etc/nginx/$APP_NAME-maintenance.conf"
grep -q "$APP_NAME-maintenance.conf" "$SITE" 2>/dev/null || {
    echo "The maintenance hook is not in $SITE. Run deploy/update.sh (or install.sh) first."; exit 1; }

BYPASS="${MAINTENANCE_BYPASS:-}"
if [ -z "$BYPASS" ] && [ "${YES:-}" != 1 ]; then
    echo "MAINTENANCE_BYPASS is empty: everyone, including you, would get the maintenance page."
    echo "Set it in deploy.conf (or on the command line), or run with YES=1 to confirm."
    exit 1
fi
# Plain addresses only (no CIDR): they are compared as text with $remote_addr. IPv6 must be written the way
# nginx reports it (compressed, lower case).
for ip in $BYPASS; do
    if ! [[ "$ip" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ || "$ip" =~ ^[0-9a-fA-F:]*:[0-9a-fA-F:]*$ ]]; then
        echo "Not an IP address: '$ip'"; exit 1
    fi
done

OLD="$(cat "$INC" 2>/dev/null || true)"
{
    echo "set \$maint 1;"
    for ip in $BYPASS; do echo "if (\$remote_addr = $ip) { set \$maint 0; }"; done
    echo 'if ($maint) { return 503; }'
} > "$INC"
if nginx -t; then
    systemctl reload nginx
    echo "Maintenance mode ON (bypass: ${BYPASS:-none}). End it with: sudo ./deploy/maintenance-off.sh"
else
    printf '%s\n' "${OLD:-# maintenance off}" > "$INC"
    echo "nginx rejected the maintenance settings; restored the previous ones."
    exit 1
fi
