# Agronomist

The Agronomist is Claude, an AI from Anthropic, set up to act as your farm's regenerative agronomist. It sticks
to organic and regenerative practice and draws on John Kempf, Elaine Ingham, Gabe Brown, Reams/Andersen, the
market-garden growers, KNF and JADAM. It reads your own records and library, so its advice is about *your* beds.

It can be wrong. Check rates and safety notes before you mix or spray, and always jar-test a tank mix.

## Setting it up (farm owner)

Each farm uses its **own Anthropic API key**, and that farm's Anthropic account pays for what it uses.

1. Sign in at **console.anthropic.com**, add a little credit (Billing), and create a key under **API keys**.
2. In RegenAgro open **⚙️ Farm settings**, paste the key into *Anthropic key* and save.

The key is stored encrypted and is only ever shown masked (`sk-ant-…abcd`). To remove it, tick *Remove the
stored key*. The farm's spending is under **Agronomist → 💲 Usage** (an estimate; the Claude Console shows
the exact bill). A typical chat answer costs a few cents; a lab interpretation or plan costs a little more.

## What it can do

| Feature | Who | What happens |
|---|---|---|
| **💬 Ask** | Helpers and up | Ask anything, with photos if you like. The answer cites its sources as **S1**, **S2**… Click one to open the library item or the records it came from. |
| **🧫 Interpret a lab test** | Managers and up | On a lab test press **🧑‍🌾 Interpret with AI**. If a PDF is attached and the results are empty, the agronomist reads the values into the test first (check them against the PDF). Then it explains what stands out and proposes an organic amendment and foliar plan. |
| **🗓️ Make a plan** | Managers and up | Describe what you want to get done (e.g. "fall cover crops for every bed that finishes before October"). It proposes tasks and plantings using your beds, crop calendar and frost dates. A chat can also be turned into a plan. |
| **📷 Photo diagnosis** | Helpers and up | Up to 4 photos plus what you're seeing. You get the likely causes (most likely first), what to check to confirm, and an estimated Plant Health Pyramid level. You can save it as an observation on the bed. |

### Nothing is created without you

Plans, lab interpretations and photo diagnoses produce a **proposal** (Agronomist → 📋 Proposals). Untick
anything you don't want, then press **Create the ticked items**. Only then do the tasks appear on your
boards, reminders and calendar (and plantings in the bed, with their dates as reminders). Bed and crop names
are matched against your farm's own beds and crops; anything that doesn't match is listed in the summary
and left out.

## What it sees

For each request it gets:

* **Library:** the best-matching items from the Core Library and *your* farm's library (never another farm's).
* **Your records:** the farm profile (zone, frost dates), beds and current plantings, recent observations,
  lab and field tests, Brix readings, applications, the past week's and next week's weather, and open tasks.
  If you name a bed (e.g. "A-07"), that bed's full history is included.
* For lab interpretations and plans, it also gets your materials, DIY recipes and tank mixes, so it suggests
  what you already have.

Private reminders of other people are never included. Conversations are private to you unless you press
**🔒 Private** to share one with the farm.

## Log by talking to it

Type or **dictate** (the 🎤 button beside the box, in Chrome, Edge and Safari; or your phone keyboard's mic)
what you saw or measured, in the chat or in the **Just say it** box at the top of **Quick Log**:

> *Bed A-14 Brix 9 on the new leaf, some leaf curl on the tomatoes, picked 12 lb.*

The agronomist drafts a **Brix reading**, an **observation** and a **harvest** and shows them as cards under its
answer. **Nothing is saved until you press Save** on a card (Helpers and above, and only in your own
conversation). Discard what's wrong, or log it by hand. If it isn't sure which bed you mean, it asks. A saved
record is linked to the bed's planting for that year when the bed has exactly one.

## Looking things up

While answering, the agronomist can search the library and the claims, and pull a bed's history or your lab
tests, when the sources it was handed don't cover your question. What it finds gets its own **[S#]** number, so
you can still check every statement. Press **📚 Save answer to library** under an answer to keep it, with its
sources, as a note you can search later. On any claim, **🎓 Teach me this** starts a chat that explains the
physiology and how to check it in your own beds.

## Search everything

The **🔎** in the top bar searches your library and Core, claims, observations, bed, lab and field-test notes,
harvest notes, tasks and the agronomist's earlier answers in one box. Other people's private reminders are
never searched.

## When something goes wrong

Work runs in the background, so you can leave the page. Usually it takes 20 seconds to 2 minutes.
If it fails, the page says why, for example a rejected key, no credit left, or a rate limit. Press
**Try again** when it's fixed. Failed attempts are not retried automatically, so you aren't charged twice.

*For the site admin:* the background worker (`manage.py worker`) must be running. The model is set by
`CLAUDE_MODEL` in `.env` (default `claude-opus-5-5`). If Claude declines a request on safety grounds, the API
retries it on a fallback model automatically (`fallbacks: "default"`).
