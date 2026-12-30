# Farms, roles & the Core Library

| Role | Can |
|---|---|
| **Viewer** | Read everything on the farm and in Core. |
| **Helper** | + log observations, Brix, harvests, field tests, applications and batches; add and tick reminders. |
| **Manager / Author** | + edit beds, plantings, recipes, materials, purchases and the farm library; copy Core content to the farm. |
| **Owner** | + farm settings (frost dates, Anthropic API key) and members. |
| **Core Curator** (site-wide) | Edit Core Library items, recipes, materials, tank mixes and crops; review suggestions. |

* **Invite-only.** Owners invite people by email from *Members*. The link is valid for 14 days. The person chooses a unique **username** when they accept; after that they sign in by typing the username and opening the one-time link we email them (valid 15 minutes). The email also holds an 8-character **code**: in an installed app (home-screen icon), where the link would open in your browser instead, tap *I have a code from the email* and type your username and the code. Either one signs in once and cancels the other; five wrong code guesses cancel it too. There are no passwords. Owners see other people by username, never by email, and invited addresses appear masked (j***@example.com); superuser accounts are invisible to owners (they appear as "Administrator" in logs) and cannot be changed or removed by them. Only a superuser sees every email address.
* Every farm's records are private to that farm. Only Core content is shared.
* **Suggest to Core:** if a library item, recipe or tank mix would help everyone, a manager can suggest it, and a curator reviews it.
* **Curators** publish farm recipes, tank mixes, materials and crops to Core (see *Managing Core content*).
* **Anthropic API key:** each farm uses its own key for the AI Agronomist (Phase 3). It is stored encrypted, and
  only the last 4 characters are ever shown.
