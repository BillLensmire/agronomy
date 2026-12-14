# Managing Core content

**Core** is the shared library every farm can see: articles, recipes (including the chelated mineral stocks), tank
mixes, applicators (sprayers), materials, suppliers, crops and varieties. Only **Core Curators** change it. Superusers are curators
automatically. To make someone else a curator, tick **Core curator** on their account in `/admin/` → Users.

Curators work from inside any farm they belong to. Core items show a blue **CORE** badge.

## Adding to Core

| How | Where |
|---|---|
| **Build it on your farm, test it, then publish** (recommended for recipes and tank mixes) | Open your farm's recipe, tank mix, material, crop… → **⬆ Publish to Core** |
| **Save straight to Core** | On any *New* form, tick **Save to Core**. If your role on that farm is below Manager, new items can only go to Core. |
| Library articles, files and web pages | Tick **save to Core (shared)** in the library quick-add box or the bookmarklet |
| A farm's suggestion | **📚 Curate** (`/core/suggestions/`) → Approve: library items, recipes and tank mixes |
| In bulk | Edit `seed/*.yaml` → `manage.py seed_core`, or `manage.py import_healthresearch <lib> --to core` |

**What gets published with it.** Other farms must be able to see everything a Core item uses. When you publish
a recipe that uses one of your farm's own materials, or a tank mix that uses one of your farm's recipes, those are
published too, and the message lists them. If the ingredient is your farm copy of a Core item, the Core original
is used instead. Links to private farm library items are dropped.

If a Core item already has the same name, the new one gets your farm's name added, e.g. *"Zinc stock (Home Farm)"*.

## Updating Core
* **Edit it directly:** open the Core item → *Edit*.
* **Or work on a copy, then push it:** *Copy to my farm*, change and test the copy, then **⬆ Update Core
  original**. Use **⬆ Publish as new Core item** to keep the original and add yours alongside it.

Either way the Core item's version goes up, and every farm with a copy sees **"Core updated since you copied it."**
Their copies never change by themselves.

## Suggestions from farms
Farm **managers and owners** who aren't curators see **💡 Suggest this recipe / tank mix for the Core Library**
at the bottom of their farm's recipe and tank mix pages (and on library items). If it's a copy of a Core item,
they choose whether it's *an improvement to the Core original* or *a new Core item*, and add a note (what they
changed, what results they saw).

On **📚 Curate** you see each proposal in full: ingredients, calculator result (ppm, ratio, cost), targets, steps
and safety. For a proposed change, the **current Core version** is shown alongside. Items marked **FARM** are used
only on that farm, and are published along with it when you approve.

* **Approve** publishes it, exactly as *Publish to Core* would. A change updates the Core original and raises its
  version.
* **Reject** with a note: the farm sees the status and your note on its page.
* The curator reviews the recipe **as it is when approving**, so farms should finish editing first. Suggesting the
  same item again updates the pending suggestion instead of adding a second one.

## After publishing
Your farm item stays yours. It becomes a tracked copy of the new Core item, so you can keep refining it and later
**Update Core original** again.

## Removing Core content
* One item: open it → *Delete*. If farms have used it (e.g. made batches from a recipe), it can't be deleted.
* A seeded or imported batch: `manage.py delete_batch <batch>` (see *Admin commands*).
