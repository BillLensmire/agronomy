# Library

The library works like HealthResearch's: three panes, with shelves and tags on the left, results in the middle,
and the item on the right.

## Adding things
* **Paste** into the quick-add box: a URL is fetched and its article text saved (tick *keep a full copy of web pages* to also keep a
  full single-file copy of the page); other text becomes a clipping, and its first line becomes the title.
* **Drop files** (PDF, images, documents). PDF text is extracted so it can be searched (scanned PDFs without a
  text layer are stored but can't be searched yet).
* **New note** for your own writing (Markdown).
* **Markdown fields** (notes, steps, recipe and task notes, recommendations…) open as formatted text. Press **✎ Edit** to change the Markdown and **👁 Formatted view** to see it again. Empty fields open ready to type.
* **Bookmarklet** (*Library → Bookmarklet*): drag it to your browser's bookmarks bar. On any page, click it to save
  the page, or just the text you have selected, straight into your farm library.

## Core vs My Farm
* **Core** items are written and kept by curators and visible to every farm. The starter content includes the
  teachers (Kempf, Ingham, Brown, Reams/Andersen, Albrecht/Kinsey, Fortier, Frost, Cho Han Kyu, JADAM, Christine
  Jones, Kittredge) and practical guides (Brix, sap analysis, foliar technique, field tests, weeds as indicators,
  zone 5 cover crops, local 53036 context).
* **Copy to my farm** makes your own editable copy, with its files. **Suggest to Core** sends one of your items to
  the curators.

## Search
Search uses words (ranked, with highlighted snippets) **and meaning**. A local AI model finds related passages
even when the words differ, e.g. *"leaf curl calcium"* also finds *"blossom-end rot"*. Pick *Exact words* or
*Meaning only* to use just one. Search covers notes, page text and PDF text in Core and your farm.

## Deleting
Every item has a **Delete** button. Imported or seeded collections can be removed in one go by an admin
(`manage.py delete_batch`, see *Admin commands*).
