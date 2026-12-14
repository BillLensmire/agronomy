# Inputs, recipes & chelated minerals

## Materials
The Core catalog lists about 45 organic inputs: mineral salts, chelating agents, carbon buffers, biologicals,
amendments and fertility products. Each has its chemistry (formula, molecular weight, % of each element), organic
status, safety notes and typical rates. A material's **price** comes from your farm's latest purchase of it,
falling back to the catalog price.

**Organic status** is a guide only. Synthetic micronutrient salts (sulfates of Cu, Fe, Mn, Zn, Co; boric acid;
sodium molybdate) are allowed under the USDA National Organic Program **only when a soil or tissue test documents
a deficiency.** Link each application to that test (the *Justified by* field). Confirm every product with your certifier.

## Recipe kinds
* **Formulated mineral stock (chelate):** structured ingredients, with a calculator. See below.
* **Ferment:** KNF (IMO, FPJ, FFJ, OHN, LAB, WCA, WCaP), JADAM (JMS, JLF), fish hydrolysate.
* **Compost tea / extract:** AACT, compost extract.
* **General.**

## The formulation calculator
On a stock recipe page:

* **Scale** the batch to any volume (1 gal → 5 gal, 1 L…). Weights are shown in g and oz.
* **Stock analysis:** grams of the target element, ligand:metal molar ratio, stock ppm and batch cost.
  ppm assumes the *final volume*: dissolve everything, then top up to the batch volume.
* **Audit badges:** when a recipe states its own figures (stock ppm, ratio, cost), the calculator recomputes
  them. A difference of more than 2 % is flagged. That is how the original sheet's 50 g calcium acetate error
  was caught (it should be 219.8 g).
* **Dilution table:** mL of stock per gallon (or per tank) for the LOW / MID / HIGH targets, passes per batch,
  and cost per pass.
* **Step checklist** and a **safety banner** to use while mixing.

## Batches
**Make a batch** records the date, volume and cost, using your real purchase prices. If the recipe needs time
(24 h stabilisation for stocks, or ferment days), a **"Ready to use"** reminder is created. Applications that use
the batch subtract from its remaining volume.

## Tank mixes
A tank mix combines stock recipes (at a target ppm) and materials (per gallon, or as %). Pick the beds you will
spray and the page shows gallons needed (at your gal/100 ft rate), mL of each stock, element ppm in the tank, cost,
and **warnings**: copper over 50 ppm, calcium mixed with sulfates or phosphates, boron limits, and "jar test first".

**Never combine concentrated stocks.** Add them one at a time to a mostly full tank, with calcium last.

## Copying from Core
Core recipes, tank mixes, materials and crops can be used as they are. Use **Copy to my farm** to change one:
the copy is yours, and the Core original stays the same for everyone. If a curator later updates the Core
original, your copy shows **"Core updated since you copied it."**

## Cost per application
`Application cost = stock used × batch cost per mL` (or material quantity × price) + any extra cost.
The application list also shows **cost per 100 bed-feet** across the beds treated.

## Inventory and reorder alerts
**Purchases** add to inventory. Stock goes down by itself when you:

* log an **application** of a material straight from the shelf (not from a batch), or
* make a **batch**: the recipe's ingredients are taken, scaled to the batch size. Deleting a batch puts them back.

Only materials you track are touched: an item appears in **Inputs → Inventory** the first time you buy it (or add
it there by hand). Units convert automatically (an application in oz from a stock counted in lb); a volume can't
come off a stock counted by weight, so those are skipped.

Set **Reorder at** on an item. When the amount on hand falls to that level:

* a **Reorder …** reminder lands on the General board, due today, with the last supplier and price, and
* owners and managers get a phone notification and/or email (their profile settings choose).

It alerts once per dip. A purchase that brings the stock back above the level completes the reminder, so the
next dip alerts again. If you correct counts after a stock-take, the alert follows within the hour.

## Weather on applications
A new application's **Weather** field fills itself in: the conditions right now (temperature, humidity, wind, sky) plus
the day's high and low, from the farm's weather. If you log an application later for an earlier day and leave the field
empty, that day's recorded weather is used. Edit the text to match what you see. Foliar sprays work best below 80 °F,
with little wind and humidity above 50%.

## Spray programs
A **spray program** plans a season of foliar sprays or drenches: one tank mix, on chosen beds, on a repeat.
Open a tank mix and press **📅 Schedule this mix**, or go to **Inputs → Spray programs → + Spray program**.

* **Where:** pick any mix of **blocks** (every active bed in the block), **crops** (the beds where that crop is
  planted that year, worked out again on each spray date; only the planted length counts) and single **beds**.
* **Water:** *by area* is bed-feet ÷ 100 × gallons per 100 ft. Leave the rate blank to use the applicator's
  calibrated output. *Fixed* is the same volume every time.
* **When:** a start date, a repeat (weekly, every 10th day, bi-weekly…), and an end date or **stop at first fall frost**.
  Changing the dates or the repeat rebuilds the planned sprays. Recorded and skipped sprays are kept.

Every spray in the program is a reminder on the **Crops** board (drenches go on **Soil**). That puts it on the
reminder list, the calendar and the morning digest. Drag it to another day and the spray moves with it.

### Label rates per acre
A tank-mix line can also be a **rate per acre** (for example 1 qt/acre, 2 lb/acre). Unlike per-gallon and % lines,
it scales with the **area sprayed**, not the water. On a tank-mix page, choose beds to see the amounts. Until you
do, the line shows *pick beds*.

### The mix sheet
Open any spray (from the program, the reminder or the calendar) for a phone-friendly, printable mix sheet:

* the beds, area and gallons,
* how many tanks: full tanks plus one partial,
* the amount of every product **per full tank and for the partial tank**, in the order to add them, in mL, tsp,
  tbsp, cups or gallons (g, oz or lb for dry products),
* tank-mix warnings, and the weather right now.

### Recording a spray
* **Tick it** on the reminder list or drop it on *Done* on the board: the planned amounts are recorded.
* Or press **✔ Record application** on the mix sheet to enter what you **actually** used.

Either way an **application** is logged, with one line per product, the beds, the applicator, the weather and the
lab test that justified it. Materials come off **inventory**. Stock solutions come out of the oldest ready
**batch** that has enough left (or the batch you choose). Unticking, or **↺ Plan again**, deletes the application
and puts everything back. **Skip** a spray (rain, too hot) to close it without using anything.

### Applicators and calibration
**Inputs → Applicators** lists Core sprayers (backpack, hand pump, ATV boom, hose-end, watering can, drip injector)
with typical outputs. **Copy one to your farm and calibrate it:**

1. Fill it with water. Time how many seconds it takes to spray 100 bed-feet at your normal pace and pressure.
2. Spray into a measuring jug for a set time (say 20 seconds) and read the fluid ounces.
3. Enter the three numbers on the applicator. Its output in gallons per 100 bed-ft is worked out and dated.

### What the sprays need, and ordering
**Inputs → Spray programs → 📋 What we need** totals the planned sprays in a date range (the next 30 days, or the
rest of the season), against:

* what's on hand,
* what's in your batches,
* orders not yet received.

A stock solution you're short of becomes the **batches to make** and their ingredients. Everything is grouped by
supplier: the material's own suppliers first, then whoever you last bought it from.

**Create orders** makes one **Ordered** purchase per supplier with the shortfall. Adjust them to package sizes. An
ordered purchase adds nothing to inventory, and its price isn't used for costs. Press **Mark received** on the
Purchases page when it arrives: then its lines go on the shelf.
