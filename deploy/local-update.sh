# RegenAgro-only update steps. Sourced by update.sh before the web unit restarts. STANDARD.md E.12.
render "$HERE/nginx-locations.conf" > "/etc/nginx/$APP_NAME-locations.conf"
nginx -t && systemctl reload nginx
render "$HERE/worker.service.template" > "/etc/systemd/system/$APP_NAME-worker.service"
systemctl daemon-reload
systemctl restart "$APP_NAME-worker"
