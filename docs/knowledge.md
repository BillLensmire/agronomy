# Claims & physiology

The Library holds documents. **Claims** turn what those documents say into single, checkable statements, so
you can search, rate and use the knowledge, and (soon) test it on your own beds.

> *"Boron is needed to move calcium into developing fruit."* — one claim, with the physiology behind it, how sure
> we are, and the passages that support it.

## What a claim holds
* **The claim:** one testable statement in plain words.
* **Why it is thought to be true:** the mechanism (the plant physiology).
* **Topic:** photosynthesis, nutrient uptake, proteins & the Plant Health Pyramid, secondary metabolites, roots &
  exudates, soil biology, chemistry, structure, pests & disease, inputs, practice.
* **Crop:** optional. Blank means plants in general.
* **Confidence:** *Established*, *Plausible*, *Practitioner experience*, *Contested* or *Not rated*.
* **Sources:** library items, each with an optional exact quote and page or timestamp. A green **✓ quote found**
  means the quote appears word for word in the item's text; **⚠ not found** means check it before trusting it.
* **Related claims:** link one claim to another (*supports*, *contradicts*, *leads to*, *requires*).

## Two ratings
You set the confidence. Claude also **suggests** one, with a one-line reason (for example "peer-reviewed field
trial" or "teacher's observation, no data"). Claude's suggestion never replaces yours: it is shown in a box, and
**Use this rating** copies it over when you agree.

## Getting claims out of a document
1. Open a library item (a paper, a talk transcript, an article) and press **✨ Extract claims**.
2. Claude reads the text in the background and proposes up to 15 claims. They appear as **drafts**, visible only
   to people who can edit them. Drafts are not searched and the agronomist doesn't use them.
3. Open **Claims → Drafts to review**. Check each against its quote, fix the wording, then **Accept** or
   **Discard**. **Accept all** on the item takes the whole batch at once.
4. Set the confidence on the ones you accepted.

Each extraction is billed to your farm's Anthropic key (shown under Agronomist usage as *Claim extraction*).
Very long items are read only in part, and the item says so.

## Core and My Farm
* **Core claims** are kept by curators and visible to every farm. Curators can add and edit them, and extract
  claims from Core library items. Their extraction is billed to the farm they are working in.
* **My farm** claims are private to your farm. **Copy to my farm** adapts a Core claim without changing the original.

## Search and the agronomist
Claim search works like library search: words **and** meaning, so *"leaf curl calcium"* also finds *"blossom-end
rot"*. When you ask the agronomist a question, the best matching accepted claims go in with the library
excerpts, with their mechanism and confidence, and the answer cites them like any other source.
