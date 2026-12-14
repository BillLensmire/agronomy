# Getting started

RegenAgro is a notebook, record book and planner for regenerative, organic market gardens. Use it to learn
from the regenerative teachers, record what actually happens in each bed, and connect what you apply to how
plants respond.

## How it is organised

| Area | What it holds |
|---|---|
| **Today** | Your farm's dashboard: reminders due, recent records, batches getting ready. |
| **Reminders** | The daily to-do list, with Past Due, Today, Tomorrow and Upcoming sections. Planting dates and batch "ready" times appear here automatically. |
| **Planner** | Kanban boards per area (Soil, Crops, Pest & Weed, General, and any you add), the All board, My tasks, a combined calendar, and recurring regen templates. |
| **Weather** | Automatic weather and frost warnings, GDD, rain, sensor devices (Raspberry Pi) and manual readings. |
| **Library** | Two libraries. **Core** is shared by every farm and kept by curators. **My Farm** is private to your farm. Both have the same shelves: Soil, Crops, Water & Climate, Pest & Weed, Sustainability, Materials & Inputs, DIY Recipes, Teachers & Sources. |
| **Claims** | The knowledge layer: single, sourced statements about plant physiology and soil, each with its mechanism and a confidence rating. Claude proposes them from library items; you review. See [Claims & physiology](/help/knowledge/). |
| **Trials** | Turn claims into tests: hypotheses, treated vs control beds, outcomes, recommendations with reasons, and a year-by-year comparison. See [Trials & recommendations](/help/trials/). |
| **Garden** | A to-scale **farm map**, Brix and yield **trends**, Blocks → Beds → Plantings, plus Observations (Plant Health Pyramid), Brix, Lab tests (soil/sap), Field tests and Harvests. |
| **Inputs & Recipes** | Materials catalog, DIY recipes (KNF, JADAM, teas, **chelated mineral stocks**), Tank mixes, Batches, Purchases (receipts), Inventory and the Application log with cost per application. |
| **Agronomist** | The AI agronomist (Claude): ask questions with sources, interpret lab tests, make plans, diagnose photos. Uses your farm's own Anthropic key. See [Agronomist](/help/agronomist/). |
| **Quick Log** | Big buttons for logging in the field from a phone. |
| **Alerts** | Rules that watch your Brix, field tests, lab values and the forecast, each tied to the knowledge behind it, plus a crop-family rotation check. See [Alerts & rotation](/help/alerts/). |
| **Phone app** | Install RegenAgro on your home screen for full-screen use, offline copies of pages and push notifications. See [Phone app & notifications](/help/app/). |

## First steps for a new farm

1. **Farm settings:** set your ZIP code, average last spring frost and first fall frost dates, and time zone.
   The planting calendar and reminders use these.
2. **Garden → + Many beds:** create your beds in one go (e.g. prefix `A-`, 1–30, 50 ft long, 30″ wide).
   Group them into blocks if you like.
3. **Garden → Crop calendar:** see this year's seeding and transplant windows for every Core crop, and click
   **+ plant** to put a crop into a bed. Its dates go onto the reminder list.
4. **Inputs → Recipes:** look at the Core recipes. To change one for your farm, **Copy to my farm** and edit the copy.
5. **Planner → Templates:** switch on the recurring jobs you want (soil tests, Brix walks, cover crops…).
6. **Agronomist (optional):** the farm owner pastes the farm's Anthropic API key into **Farm settings**.
7. **Members:** invite helpers (they can log), managers (they can edit everything on the farm) and viewers.

## The learning loop

> **Test → apply → observe → record → compare.**

* Take a **Brix** reading or a **sap test** before you apply anything.
* Log the **application** and link it to the test that justified it.
* Take **Brix after** (30–60 min for a foliar spray) and an **observation** a few days later, recording the Pyramid level, pests and disease.
* At harvest, record yield, Brix and quality. The bed page shows the whole story on one timeline.

See the Core Library's **Teachers & Sources** shelf for John Kempf's Plant Health Pyramid and the other frameworks this app is built around.
