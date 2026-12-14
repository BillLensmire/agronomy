# Alerts & rotation

## Rules
A rule watches one measurement and speaks up when it crosses a line you choose: *Brix is below 8*, *penetrometer is
above 300 psi*, *forecast low is below 34°F*, *a lab value* such as `Ca_sat_pct` below 65. Each rule can name the
**claim** behind it and what you'd like to **do**, so every alert shows its reason and a next step.

* Beds are judged on their **latest** record within the look-back days (default 14). Forecast rules look ahead that many days.
* An alert appears once, not every check. **Dismiss** it and it stays quiet until the condition clears; when it clears
  it's marked cleared, and if it happens again you get a new one.
* Rules are checked every few hours and when you save one. Managers and owners get a push or email when new alerts appear
  (by their notification settings). **Check now** runs it immediately.
* Managers write rules; helpers can dismiss alerts; viewers can read.
* On any claim, **🔔 Alert me** starts a rule from it.

## Rotation check
*Alerts → Rotation check* lists beds where an annual crop's family (Tomato, Pepper → Solanaceae) grew in the same bed in
the previous 3 years. Set the **family** on a crop so it can be checked; crops without one are listed as unchecked.

Not built yet: rules the agronomist proposes from claims, pest and amendment entities.
