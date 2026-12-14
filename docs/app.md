# Phone app & notifications

RegenAgro is a web app you can **install** on a phone or computer. Installed, it opens full-screen from its own
icon, keeps copies of the pages you've opened for when there's no signal in the field, and can show
**notifications**.

## Install it

* **Android (Chrome):** open the site, then menu **⋮ → Install app** (or the **⬇ Install app** button on your
  profile page).
* **iPhone / iPad (Safari, iOS 16.4 or later):** **Share → Add to Home Screen**. Notifications on iPhone only
  work from the installed app, so open RegenAgro from the home-screen icon before turning them on.
* **Computer (Chrome / Edge):** the install icon at the right of the address bar.

Long-press the app icon for shortcuts to **Quick Log** and **Reminders**.

## Turn on notifications

On your **profile page** (👤 at the top right), under **Phone app & notifications**, press
**🔔 Turn on notifications on this device** and allow them. Do it once on each phone or computer you use.
**Send a test notification** checks it works. Remove old devices from the list there.

You get:

| Notification | When |
|---|---|
| **Reminder alerts** | 2 h, 1 h or 15 min before a reminder that has a time (tick the boxes on the reminder). |
| **Morning summary** | After 6 am farm time: how many tasks are due or overdue, and any frost risk. Switch it off under **Planner → My tasks**. |
| **Low stock** | Owners and managers, when an inventory item falls to its reorder level. |

Two switches on the profile page choose how alerts reach you: **on my phone (push)** and **by email**. With both
on you get both. Tapping a notification opens the page it's about.

## Offline

Pages you have opened recently still open with no signal (a banner says you're offline). Signing out clears the saved pages from the device.

**Logging with no signal:** a new observation, Brix reading, harvest, field test or application that you save while
offline is kept on the phone (photos too) and sent automatically when you're back online. A yellow bar shows how many
are waiting. Open the form once while online first, so the phone has it. Anything else (editing, chat, the agronomist)
still needs a connection.

## For the administrator

Push needs HTTPS (the production site has it; `localhost` also works for testing). The server's push keys are
created once in the data volume (`/data/vapid.json`) and included in the nightly backup. If they are lost or
changed, every device has to turn notifications on again. To pin them in `.env` instead, see `VAPID_PRIVATE_KEY`
in `deploy/env.app.example`.
