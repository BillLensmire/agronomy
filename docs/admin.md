# Admin commands

Run these with `python manage.py …`. On the server, run them as the app user: `sudo -u www-data sh -c 'cd /var/www/regenagro && venv/bin/python manage.py …'`.

| Command | What it does |
|---|---|
| `seed_core` | Loads the starter Core content from `seed/*.yaml`: teachers and guides, ~45 materials, 18 recipes (5 chelate stocks, KNF/JADAM, teas), 2 tank mixes and ~45 zone-5 crops. Safe to re-run: it updates Core rows by name. `--pdf PATH` attaches the chelate master-reference PDF. |
| `delete_batch` | Without arguments, lists import batches. `delete_batch seed-2026-12` removes a batch. Rows still used by farm records (e.g. a recipe a farm made a batch from) are kept and reported. |
| `import_healthresearch --list` | Lists HealthResearch libraries (read from `~/Research`, read-only). |
| `import_healthresearch <lib> --to core --shelf soil [--ids 1,2] [--query brix] [--kinds pdf,webpage] [--dry-run]` | Copies items (with files up to `--max-file-mb`, default 50) into Core or `--farm <slug>`. Batch `hr-<lib>`. Re-running skips items already imported. |
| `import_upick_reminders --db <U-Pick sqlite file> --farm <slug> --user <email> [--private --area personal] [--dry-run]` | One-time copy of open U-Pick Manager reminders and to-dos. Batch `upick-reminders`. |
| `worker` | Runs background jobs: web page fetching, PDF text, embeddings and reminder emails. Keep it running next to the web server. `--once` processes what is queued, then exits. |
| `createsuperuser` | The first account. Superusers create farms (*My farms → New farm*) and are Core Curators. |

Each farm can also delete any single record with the **Delete** button on its edit page.
