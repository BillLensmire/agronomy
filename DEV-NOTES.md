# Managing Core data

You manage Core data while signed in as a **Core Curator**. Your superuser account is one automatically. Work from
inside any farm; Core items show a **CORE** badge. The full guide is in the app at `/help/core/` (docs/core.md).

**Making someone else a curator:** in `/admin/` → Users, tick **Core curator** on their account.

| Core content | Add new | Edit / delete |
|---|---|---|
| Library items | Tick **save to Core (shared)** when pasting, dropping files, adding a note, or in the bookmarklet | On the item |
| Recipes, tank mixes, materials, suppliers, crops, varieties | Tick **Save to Core** on the *New* form, or build it on your farm and click **⬆ Publish to Core** | Open the Core item → Edit / Delete, or **⬆ Update Core original** from your farm copy |
| Suggestions from farms (library items, recipes, tank mixes) | Approve at **📚 Curate** (`/core/suggestions/`): new items, or changes to a Core original | — |

Publishing a recipe or tank mix also publishes the farm-only materials or recipes it uses. Farm copies of Core
items resolve to their Core originals.

In bulk:
- **Seed files:** edit `seed/*.yaml` and run `manage.py seed_core` (updates Core rows by name; farm copies untouched).
- **Imports:** `import_healthresearch <library> --to core --shelf …`
- **Removal:** `manage.py delete_batch <name>`
- **Filtering:** inputs and garden lists have a **Core only** filter.

Each Core save raises its version, so farms that copied it see "Core updated since you copied it". Their copies
don't change.
