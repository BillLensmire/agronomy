# RegenAgro-only install steps. Sourced by install.sh (after the web unit and nginx exist). STANDARD.md E.12.
echo "== Worker unit (background jobs)"
render "$HERE/worker.service.template" > "/etc/systemd/system/$APP_NAME-worker.service"
systemctl daemon-reload
systemctl enable --now "$APP_NAME-worker"

echo "== nginx: /files/ may be framed by this site (Library PDF and saved-page previews)"
render "$HERE/nginx-locations.conf" > "/etc/nginx/$APP_NAME-locations.conf"
if nginx -t; then systemctl reload nginx; else echo "WARNING: nginx rejected nginx-locations.conf; the Library previews stay blank until fixed."; fi

echo "== Embedding model (downloaded once into /var/lib/$APP_NAME/models; semantic search)"
install -d -m 700 -o www-data -g www-data "/var/lib/$APP_NAME/models" "/var/lib/$APP_NAME/cache" "/var/lib/$APP_NAME/data"
if ! (cd "$APP_DIR" && sudo -u www-data env HOME="/var/lib/$APP_NAME" venv/bin/python manage.py warm_embeddings); then
    echo "WARNING: model download failed; semantic search stays off until it succeeds. Re-run: sudo -u www-data $APP_DIR/venv/bin/python $APP_DIR/manage.py warm_embeddings"
fi

cat <<'MSG'
Optional: 'monolith' (single-file web page archives) is not installed; page capture falls back to raw HTML.
To add it, download a release from github.com/Y2Z/monolith, verify it, and put it at /usr/local/bin/monolith.
MSG
