# Deploying on Linode

One small server runs everything without Docker: **nginx** (HTTPS, throttling), **gunicorn** (the website) and
the **worker** (background jobs and reminder emails) as systemd services, and **PostgreSQL 17 with pgvector**.
The install kit in `deploy/` comes from the shared `app-hardening` project (rules in its `STANDARD.md`). Do not
edit its scripts per app. RegenAgro's own steps are in `deploy/local-install.sh`, `deploy/local-update.sh`,
`deploy/env.app.example`, `deploy/worker.service.template` and `deploy/nginx-locations.conf`.

## 1. Server
* Create a **Linode 4 GB** (Shared CPU) with **Debian 13** ("trixie") in the Chicago region. Add your SSH key.
  The kit also supports Ubuntu 24.04. Ubuntu 22.04 is too old (Python 3.10; Django 6 needs 3.12 or newer).
* Create a normal user with sudo and your SSH key, and log in as that user. The installer turns off SSH password
  login only if a key is already installed, so test a **second** SSH session before closing the first.
* Point DNS: an **A record** for `garden.firedotsoftware.com` → the Linode's IPv4 address (and AAAA for IPv6).
  The certificate step needs this to be live.
* Optional: put the Linode Cloud Firewall in front (allow 22, 80, 443). The installer also sets up `ufw`.

## 2. Install
```bash
sudo apt update && sudo apt install -y git
git clone <your repo> ~/regenagro && cd ~/regenagro
# Domain and app name are already set in deploy/deploy.conf. Pass your address for certificate warnings:
sudo EMAIL=you@example.com ./deploy/install.sh
```
The installer is safe to run again. It installs packages (nginx, PostgreSQL + pgvector, certbot, fail2ban, ufw,
unattended-upgrades), creates the database role with a random password, copies the code to `/var/www/regenagro`
(owned by root, read-only to the app), writes `.env` (mode 640, never printed), runs migrations, starts the
`regenagro` and `regenagro-worker` services, gets the certificate, and sets the firewall, fail2ban and SSH rules.

Then:
```bash
sudo -u www-data sh -c 'cd /var/www/regenagro && venv/bin/python manage.py createsuperuser'   # asks username, email, password
sudo -u www-data sh -c 'cd /var/www/regenagro && venv/bin/python manage.py seed_core'
```
Open `https://garden.firedotsoftware.com`, type your username and open the link emailed to you (needs SMTP, below; the password is only for `/admin/`), and create your farm under **My farms → New farm**.
Then invite people from the farm's **Users** page.

Options (set on the command line): `SKIP_SSL=1` (plain HTTP while DNS is not ready), `SKIP_FIREWALL=1`,
`SKIP_SSH_HARDENING=1`, `STRICT_CHECK=1`, `ADMIN_ALLOW="1.2.3.4"` (only these addresses reach `/admin/`).

**Where things are**

| What | Where |
|---|---|
| Code | `/var/www/regenagro` (read-only to the app) |
| Settings and secrets | `/var/www/regenagro/.env` (root:www-data, 640). Read it with `sudo`, never paste it anywhere |
| Uploads, push keys (`vapid.json`) | `/var/lib/regenagro/data` (backed up) |
| Embedding model cache | `/var/lib/regenagro/models` (not backed up; downloaded again if lost) |
| Logs | `journalctl -u regenagro`, `journalctl -u regenagro-worker`, `/var/log/nginx/` |
| Backups | `/var/backups/regenagro` |

**Keep `FIELD_ENCRYPTION_KEY` safe** (in a password manager). Without it, stored Anthropic API keys cannot be decrypted.

## 3. Email
Invitations, sign-in links and reminder alerts need SMTP. If a pre-existing account has no username yet, run `manage.py send_login_link <email>` once; it picks its username after opening the link. A free tier of Brevo, Postmark or Mailgun is enough.
Verify the sending domain (SPF/DKIM DNS records) so mail isn't marked as spam. In `.env` set `EMAIL_HOST`,
`EMAIL_PORT=465`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_SSL=True` (port 587 with
`EMAIL_USE_TLS=1` also works), then `sudo systemctl restart regenagro regenagro-worker`.
With `EMAIL_HOST` blank, emails are printed to `journalctl -u regenagro` instead.

## 4. Backups
The installer adds a nightly job (02:00, `/etc/cron.d/regenagro-backup`): `pg_dump` of the database plus a tarball of
`/var/lib/regenagro/data`, keeping the newest 30 of each in `/var/backups/regenagro`.

**Off-server copy (recommended).** Create a Linode Object Storage bucket with an access key that can write but not
delete, run `sudo rclone config` to add a remote (type *s3*, provider *Linode*), then re-run the installer or set
`OFFSITE_REMOTE="linode:regenagro-backups"` in `deploy/deploy.conf`. It uses `rclone copy`, never `sync`, so a
hacked server cannot erase the remote copies.

**Test a restore** (once, and again after big changes), ideally on a spare server first:
```bash
sudo ./deploy/restore-db.sh /var/backups/regenagro/regenagro-YYYYMMDD-HHMMSS.sql.gz   # replaces the database
sudo tar -xzf /var/backups/regenagro/regenagro-media-YYYYMMDD-HHMMSS.tar.gz -C /var/lib/regenagro/data
sudo chown -R www-data:www-data /var/lib/regenagro/data
```
Write the date of the last successful restore test here: ______

## 5. Updating
```bash
cd ~/regenagro && git pull && sudo ./deploy/update.sh
```
It backs up the database first, copies the code, installs the pinned packages, runs migrations, refreshes the
service files and restarts both services. For planned downtime use `sudo ./deploy/maintenance-on.sh` (set
`MAINTENANCE_BYPASS` to your own IP in `deploy/deploy.conf` first) and `sudo ./deploy/maintenance-off.sh`.

**Updating dependencies.** Edit `requirements.txt`, then in a clean virtualenv with the server's Python version run
`pip install -r requirements.txt && pip freeze > requirements.lock` (keep the first comment line). Run
`pip-audit -r requirements.lock` and the tests before deploying.

## 6. Security
The rules the install applies, and how to check them:

* **App**: `DEBUG` off, no default secret key, hosts and origins from `.env`, HTTPS-only cookies and HSTS (one year,
  no preload, no subdomains), passwordless sign-in by single-use emailed link (15 minutes, 5 requests per hour per user), and for the superuser
  12-character passwords with lockout after 5 failed `/admin/` sign-ins in 15 minutes, invitation links stored only as hashes, an activity log (**📜** on the farm page, owners only).
* **nginx**: version hidden, security headers, throttled sign-in (5/min per address), site-wide rate limit, unknown
  host names and bare-IP requests dropped.
* **Services**: gunicorn and the worker run as `www-data` in a systemd sandbox. The only writable folder is `/var/lib/regenagro`.
  `systemd-analyze security regenagro` shows the score.
* **Host**: ufw (SSH, 80, 443), fail2ban (`fail2ban-client status`), key-only SSH, automatic security updates with a
  04:00 reboot when needed. PostgreSQL listens on localhost only.
* **Check from your computer**: `/path/to/app-hardening/check.sh . https://garden.firedotsoftware.com`

Debian 13 notes: there is no `auth.log`, so fail2ban reads SSH logins from the journal (`python3-systemd` is
installed); check `sudo fail2ban-client status sshd` after the install. Run `sudo unattended-upgrade --dry-run -d` once
to confirm security updates are picked up.

Optional: install `monolith` (single-file page archives) from github.com/Y2Z/monolith into `/usr/local/bin`. Without it,
web capture keeps the page's raw HTML.

If **semantic search** or the worker fails with "Operation not permitted" in the journal, the systemd syscall filter
blocked a system call the embedding library needs (`SystemCallFilter` in `deploy/worker.service.template`; the web
unit comes from the shared kit). Find the call in the journal, allow only that one, and note it here. This has not been
tested on a real server yet.

## Changing the domain later
1. Add a DNS A record for the new domain.
2. In `deploy/deploy.conf` set `DOMAIN`. In `/var/www/regenagro/.env` set `SITE_DOMAIN`, `ALLOWED_HOSTS`,
   `CSRF_TRUSTED_ORIGINS` and `DEFAULT_FROM_EMAIL`.
3. `sudo ./deploy/install.sh` again. It rewrites the nginx site and gets a new certificate; the database and `.env` stay.

Invitation links, emails and allowed hosts all follow these settings. Bookmarklets created on the old domain need
to be dragged to the bookmarks bar again.

## Local development
Development still uses one Docker container for the database only (PostgreSQL 17 with pgvector). Everything else runs from your virtualenv.
```bash
cp .env.dist .env   # once; then edit if needed
./run.sh            # starts the database container, migrations, the worker, and the site
venv/bin/pytest     # tests (use the same database)
```
