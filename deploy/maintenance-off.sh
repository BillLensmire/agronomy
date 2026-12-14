#!/usr/bin/env bash
# Maintenance mode OFF. Run as root:  sudo ./deploy/maintenance-off.sh   STANDARD.md E.13.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$HERE/deploy.conf"

[ "$(id -u)" -eq 0 ] || { echo "Run as root (sudo)."; exit 1; }
echo "# maintenance off" > "/etc/nginx/$APP_NAME-maintenance.conf"
nginx -t
systemctl reload nginx
echo "Maintenance mode OFF."
