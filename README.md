# RegenAgro

A notebook, record book and planner for regenerative, organic market gardens: multi-farm, invite-only, with a
shared **Core** library kept by curators and each farm's private data on top. Django 6.1, PostgreSQL + pgvector,
HTMX, no JavaScript build step.

## Run it locally
```bash
./run.sh            # starts the regenagro-db container, migrates, runs the worker and the dev server
venv/bin/python -m pytest
```
The Django dev server address is the last line of `run.sh`. Settings come from environment variables
(see `.env.dist` for development and `deploy/env.production.example` + `deploy/env.app.example` for the server).

## What is in it
| App | Purpose |
|---|---|
| `accounts` | Users, farms, roles (viewer, helper, manager, owner), invitations, Core curators |
| `core` | Farm scoping base classes, stored files, the background job queue, PWA and push, charts |
| `library` | Core + farm library: capture (paste, files, bookmarklet), PDF text, keyword + semantic search |
| `knowledge` | **Claims**: sourced statements with mechanism and confidence, extracted by Claude, reviewed by people |
| `garden` | Blocks, beds, crops, plantings, observations, Brix, lab and field tests, harvests |
| `inputs` | Materials, recipes (chelates, KNF, JADAM), tank mixes, batches, spray programs, inventory |
| `planner` | Boards, calendar, reminders, templates, daily digest |
| `environment` | Weather, frost alerts, sensors |
| `agronomist` | Claude: chat with citations, lab interpretation, plan builder, photo diagnosis |

User documentation is in `docs/` and is served inside the app at `/help/`. Curator tasks: `DEV-NOTES.md`.
Deployment: `docs/deploy.md`. Conventions for contributors and AI assistants: `CLAUDE.md`.

## License

Copyright (C) 2026 Bill. Licensed under the GNU Affero General Public License, version 3 (AGPL-3.0); see [LICENSE](LICENSE).
If you run a modified version of this app as a network service, you must offer its users the source of your modified
version. Dependencies keep their own licenses; **PyMuPDF** (PDF text extraction) is also AGPL-3.0 (or commercial), which
fits this license. It is installed from `requirements.txt` and is not included in this repository.
Content in `seed/` summarises other sources and links to them; those sources keep their own terms.
