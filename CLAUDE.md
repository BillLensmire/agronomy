# RegenAgro: notes for AI assistants and contributors

## Architecture in one minute
Server-rendered Django + HTMX. Postgres holds everything, including pgvector embeddings (384-dim, local
fastembed `bge-small-en-v1.5`). Slow work (page fetches, PDF text, embeddings, Claude calls) runs in the
database-backed job queue in `core/jobs.py`, processed by `manage.py worker`. New job handlers must be imported
in `core.jobs.load_handlers()`.

## Tenancy: the rule that matters most
* `FarmScoped` rows belong to one farm: always query with `.for_farm(request.farm)`.
* `CoreOrFarm` rows (library items, claims, crops, recipes…) have `farm=NULL` for Core (curated, read by every
  farm) or a farm. Query with `.visible_to(farm)`; farms adapt Core rows by copying (`copied_from`, `version`).
* Core rows are edited only by curators (`user.can_curate()`); use `accounts.permissions.can_edit_shared` /
  `require_edit_shared`. Farm rows need manager or above. `tests/test_tenancy.py` and the per-app tests check isolation.
* Seeded or imported rows carry `import_batch`; `manage.py delete_batch` removes them.

## AI
All Claude calls go through `agronomist.claude.call()`: the farm's own encrypted key, prompt caching, structured
output via pydantic, usage logged to `AIUsage`. System prompts never contain dates or farm data (cache). **Claude
never writes unreviewed data**: chat and plans create `Proposal`s a manager approves; extracted claims are
`draft` until a person accepts them; a claim's `ai_confidence` is only a suggestion beside the person's `confidence`.
Chat answers use tools (`agronomist/tools.py`, loop in `claude.call_tools`): lookup tools add numbered sources;
`log_*` tools only create `LogDraft`s that a helper+ confirms (`save_draft`). Validate every tool input; never let a
tool read another farm's data (`ToolBox` is built per farm). Never let Claude invent values: extraction checks quotes against the source text (`ClaimSource.quote_verified`).

## Knowledge → practice
`knowledge` (claims) → `trials` (Hypothesis → Trial → outcome; Recommendation with `reasons`). Trial results
(`trials/measure.py`) are plain means with a cautious verdict: never add significance claims for a handful of beds.
Hypotheses and recommendations from the agronomist are `LogDraft`s a Manager must save.

## Alerts
`alerts`: `Rule` is plain data (metric, comparison, threshold, optional `claim`), never code. `alerts/engine.py` makes one
`Alert` per rule+bed while the condition holds; dismissed stays quiet until it clears. Evaluated by the periodic job in
`alerts/jobs.py` and on rule save. Rotation check is `alerts/rotation.py` (uses `Crop.family`). Offline log queue lives in
`core/templates/pwa/sw.js` (QUEUE_PATH whitelist) with the banner in `static/app/app.js`.

## Security (app-hardening standard)
Rules live in the shared `app-hardening` project (`STANDARD.md`, kept next to this repo); `deploy/` is that kit (don't edit its scripts, put app
steps in `deploy/local-*.sh`). Production is native (nginx + gunicorn + `regenagro-worker` under systemd, PostgreSQL + pgvector);
Docker is only the dev database. Nobody has a password except the superuser (at `/admin/`, locked out by `accounts/throttle.py`). Everyone signs in by
username with a single-use, 15-minute emailed link (`accounts/loginlinks.py`, `LoginLink`, hashed; usernames are lowercase, unique, fixed
once chosen); `manage.py send_login_link <email>` bootstraps an account that has no username yet; `core/audit.py` writes `AuditLog` for signed-in
changes (never secrets: add secret-looking field names to `SECRET`, exclude noisy models in `EXCLUDE`); invitation links are
stored as hashes (`Invitation.new_token`). Privacy: only a superuser sees other people's emails or superuser accounts (`mask_email`/`person` filters in `core/templatetags/agro.py`, `_visible_memberships` in `accounts/views.py`); never show another user's email in a new template. Turn user text into HTML only with `core/markdown.render`. A new URL must refuse
anonymous visitors or be added to `PUBLIC` in `tests/test_security.py` with a reason. Run `check.sh .` from `app-hardening`.

## Testing
`venv/bin/python -m pytest` (needs the dev database container). Claude is replaced by a mock HTTP transport
(`tests/test_agronomist.py` `fake`/`keyed` fixtures), and semantic search is off in tests. Add a test file per
app; cover tenancy and role checks for every new view.

## Conventions
* User-facing docs live in `docs/*.md` (served at `/help/`); update the page for any feature you change.
* Don't write `.env` files; use `.env.dist` (dev) and `deploy/env.*.example` (server). Django 6.1 uses `MAILERS`, not `EMAIL_*`.
* The domain is named in `deploy/deploy.conf` (`DOMAIN`) and, on the server, `.env` (`SITE_DOMAIN`); nowhere in code.
