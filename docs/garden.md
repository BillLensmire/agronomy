# Garden records

**Farm → Block → Bed → Planting.** Beds default to 30″ wide. The length can vary per bed, and rates and costs are
shown per **100 bed-feet**.

**Duplicate a bed** with the ⧉ button on the Beds list, a bed card, or the bed page (managers). The copy keeps the block, size and notes, gets a new name such as "A-01 copy", and opens for editing. Plantings, records and the map spot are not copied.

| Record | What to capture | Why |
|---|---|---|
| **Planting** | Crop, variety, bed, year, seed / transplant / first-harvest dates, rows and spacing | The dates fill in from the crop calendar and your frost dates, and appear on the reminder list. |
| **Observation** | Plant Health Pyramid level (1–4), vigour, pest / disease / weed pressure, what you saw, photos | Shows which Pyramid level the crop has reached. Pests are messengers. |
| **Brix** | Reading, tissue, **time of day** | The daily health dashboard. Compare with the crop's poor → excellent range. |
| **Lab test** | Soil, sap (new or old leaf), tissue, water, soil biology, produce nutrient density. Attach the PDF and type key values (`Ca: 1450`) | Justifies inputs and tracks change over the years. |
| **Field test** | pH, EC, soil temp, moisture, penetrometer, infiltration, slake, worms, smell | Cheap yearly soil-health scores. |
| **Harvest** | Quantity, unit, Brix, quality 1–5, shelf life | The outcome, including nutrient-density clues. |

**Bed page:** one timeline per bed (plantings, tests, applications, observations, harvests) across years, with
two charts: **Brix over time** (shaded band = the crop's poor → excellent range) and **Harvest by year**.

## Farm map

**Garden → Map** draws every active bed to scale. Colour the beds by:

* **What's growing**: planted or empty, with the crop's name on the bed.
* **Brix vs crop target**: this year's average Brix in each bed, scored against *that crop's own* poor → excellent
  range (so lettuce and melons compare fairly). Darker = closer to or above excellent. Grey = no reading, or the
  crop has no Brix target.
* **Days since checked**: the last observation, Brix reading or field test. Dark beds are the ones nobody has
  looked at lately: walk those first.
* **Harvest per 100 ft**: this year's weighed harvest (lb, oz, kg) per 100 bed-feet.

Tap a bed to open its page. Use **+ / −** to zoom; on a phone you can also pinch.

**Laying out the map (managers):** new beds start in tidy rows, one row per block. Press **✋ Arrange beds**, then
drag beds to where they really are (or drag a block's name to move the whole block). Tap a bed and press **Turn**
for beds that run left-right. Press **Save map**. **Reset layout** puts everything back in the default rows.

## Trends

**Garden → Trends** (pick a year):

* **Average Brix by week**, this year against last year, all beds together. A rising line means plant health is
  climbing; compare the same weeks, since Brix moves through the season.
* **Harvest by month** in pounds.
* **Average Brix per bed**, with a tick at the crop's "excellent" reading.
* **Harvest per 100 bed-feet**, so short and long beds compare fairly.

Hover or tap a point or bar for details; every chart has a **Table** view underneath. Harvests counted in bunches,
pints or stems are listed on the bed page but can't be added to pounds.

**Crop calendar:** seeding and planting windows for this year, from your farm's frost dates and each crop's week
offsets. The Core crops are set up for zone 5b (ZIP 53036). Copy a crop to your farm to adjust its timing.

**Annuals and perennials:** each crop has a life cycle. *Annual* crops have days to maturity, successions and a
last sowing date. *Perennial* crops (strawberries, raspberries, blueberries, asparagus…) have an **expected life in
years**, **years to first harvest** (0 = the planting year) and up to **two calendar harvest windows** (e.g. Jun 5 –
Jul 5, plus a fall flush for everbearers). A variety can set its own life and harvest windows; left blank, it uses
the crop's. *Perennial grown as annual* (dahlias lifted each fall) is planned like an annual.

A perennial planting keeps the year it was planted and stays on its bed every season until you mark it finished.
Its first-harvest date fills in from the harvest window, and each later season a "Harvest window opens" reminder
appears about two months ahead, until the planting reaches the end of its expected life.

**Quick Log** (phone): big buttons for Observation, Brix, Harvest, Application, Field test and Reminder.

## Legacy notes (imported from the old garden log)
Notes brought over from the previous garden-log app sit on an inactive bed called **Legacy**, one Observation per day
with the original text and photos (scores left blank). Make the export with `tools/export_legacy_logs.py`, copy the zip to
the server and run `manage.py import_legacy_logs legacy-logs.zip --farm <id> [--user <email>]` (a dry run; add `--commit`
to import). Running it again skips what is already there; `manage.py delete_batch legacy-logs` removes it all.
