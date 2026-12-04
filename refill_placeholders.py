"""Placeholder prices on the map: record them for venues saved before they were recorded, and re-read them after a fix.

A venue whose menu priced the casual mains but not every other category is saved with typical stand-ins for the rest
and a `placeholders` field ({field: cause}, see menu_log.PLACEHOLDER_FIELDS and PLACEHOLDER_CAUSES). The map marks those
prices as estimates and the weekly report groups them by cause, so a gap is fixed in the importer once for every venue
that has it. This script closes the loop:

    python refill_placeholders.py backfill   add `placeholders` to venues saved before Nov 30, from the menu log. No keys.
    python refill_placeholders.py refill     run the importer again on up to LIMIT venues with placeholders and keep, in a
                                             patch file, only the placeholder fields the new read priced. Needs the keys.
    python refill_placeholders.py apply      apply the patch to venues.json (run after a reset to main, so a rejected
                                             push costs no second read)

backfill: a venue gets placeholders only while its saved prices still equal what the importer logged for it (a venue
someone fixed by hand is left alone), its prices came from a menu (not a web search), and nobody pasted the menu (a
pasted menu keeps saved values for what it lacks, so an empty category there is not a stand-in).

refill keeps a new value only when the new read came from the restaurant's own menu with nothing flagged (the same test
triage.py uses for approval) and it adds no price sanity warning. Real prices already saved are never touched, not even
the casual main. A field the new read still could not price stays a placeholder, with the current stand-in
(pricing_rules.stand_in_prices, so the drink moves to 0.7 times the casual main) and the new cause.

Environment: LIMIT (default 10), CAUSE (only placeholders with this cause, such as drinks_page_unreadable), FIELD (only
this field: app, premiumMain, drink, dessert), TARGET_VENUE (one venue by name), RUN_BUDGET_USD, RUNNER_TEMP,
GITHUB_STEP_SUMMARY. Venues are taken oldest lastUpdated first."""
import datetime
import json
import os
import subprocess
import sys
import tempfile

import menu_log
import pricing_rules
import triage

VENUES_FILE = os.environ.get("VENUES_FILE", "venues.json")
PATCH_FILE = os.path.join(os.environ.get("RUNNER_TEMP") or tempfile.gettempdir(), "refill-patch.json")
TIERS = ((50, "#38bdf8"), (100, "#22c55e"), (150, "#eab308"), (200, "#f97316"))  # add_venue_from_issue.calculate_tier_color


def tier_color(total):
    return next((color for limit, color in TIERS if total < limit), "#ef4444")


def total_for(venue):
    """The importer's total for two, with taco places counting two casual mains."""
    is_taco = pricing_rules.is_taco_place(venue.get("name", ""), venue.get("category", "")) \
        and pricing_rules.per_taco_prices(venue["app"], venue["casualMain"])
    total = round((venue["app"] + (2 if is_taco else 1) * venue["casualMain"] + venue["premiumMain"]
                   + 2 * venue["drink"] + venue["dessert"]) * 1.30)
    return total, is_taco


def load_venues():
    with open(VENUES_FILE) as f:
        return json.load(f)


def save_venues(venues):
    with open(VENUES_FILE, "w") as f:
        json.dump(venues, f, indent=2)


def backfill_placeholders(venues, entries):
    """Add `placeholders` to venues that have none recorded, from the menu log. Returns the names changed."""
    latest, finals = menu_log.log_index(entries)
    changed = []
    for v in venues:
        if "placeholders" in v:
            continue
        key = menu_log.name_key(v.get("name"))
        placeholders = menu_log.saved_placeholders(v, latest.get(key), finals.get(key))
        if placeholders:
            v["placeholders"] = placeholders
            changed.append(v["name"])
    return changed


def selected(venues):
    cause, field = os.environ.get("CAUSE", "").strip(), os.environ.get("FIELD", "").strip()
    target = menu_log.name_key(os.environ.get("TARGET_VENUE", ""))
    try:
        limit = int(os.environ.get("LIMIT") if os.environ.get("LIMIT", "").strip() else 10)
    except ValueError:
        limit = 10  # 0 reads none (the workflow then only backfills)
    rows = []
    for v in venues:
        placeholders = v.get("placeholders") or {}
        if not placeholders or (target and menu_log.name_key(v.get("name")) != target):
            continue
        if cause and cause not in placeholders.values():
            continue
        if field and field not in placeholders:
            continue
        rows.append(v)
    rows.sort(key=lambda v: v.get("lastUpdated") or "")
    return rows[:limit]


def issue_body(venue):
    """The Add Venue form text the importer reads, from the saved venue (as add_city.issue_body does from a Places result)."""
    lng, lat = venue["coords"]
    fields = [("Restaurant Name", venue["name"]),
              ("Street Address or City", ", ".join(p for p in (venue.get("city"), venue.get("state")) if p)),
              ("Coordinates or Google Maps Link (Optional)", f"{lat}, {lng}"),
              ("Website URL", venue.get("website", "")),
              ("Cuisine Category", venue.get("category", ""))]
    return "\n\n".join(f"### {label}\n\n{value or '_No response_'}" for label, value in fields)


def read_again(venue, work_dir, number):
    """Run the importer on a scratch copy holding only this venue. Returns (new venue, menu-log record) or (None, None)."""
    scratch = os.path.join(work_dir, f"venues-{number}.json")
    with open(scratch, "w") as f:
        json.dump([venue], f)
    out = os.path.join(work_dir, f"output-{number}.txt")
    open(out, "w").close()
    env = {**os.environ, "ISSUE_BODY": issue_body(venue), "ISSUE_TITLE": "", "GITHUB_OUTPUT": out, "VENUES_FILE": scratch,
           "PRICING_CACHE_FILE": os.path.join(work_dir, f"pricing-{number}.json"), "MENU_LOG": menu_log.log_path()}
    here = os.path.dirname(os.path.abspath(__file__))
    # The importer appends a menu url to urls.py when the form names one; this form names none, so the checkout is untouched
    result = subprocess.run([sys.executable, os.path.join(here, "add_venue_from_issue.py")], env=env)
    if result.returncode != 0:
        return None, None
    with open(scratch) as f:
        new = json.load(f)
    record = triage.local_records(menu_log.log_path()).get(triage.name_key(venue["name"]))
    return (new[0] if new else None), record


def warnings_for(v):
    import add_venue_from_issue as add  # creates a Gemini client on import, so only here
    _, is_taco = total_for(v)
    return add.price_sanity_warnings(v["app"], v["casualMain"], v["premiumMain"], v["drink"], v["dessert"],
                                     casual_count=2 if is_taco else 1)


def merge(old, new, record):
    """(changes {field: value} for the patch, note) for one venue. changes is {} when nothing should change."""
    if new is None or record is None:
        return {}, "the importer did not finish"
    problems = triage.record_problems(record)
    if problems:
        return {}, "kept as is: " + "; ".join(problems)
    still = new.get("placeholders") or {}
    old_ph = old.get("placeholders") or {}
    updated = dict(old)
    filled, placeholders = [], {}
    stand_in = pricing_rules.stand_in_prices(old["casualMain"])
    for field, cause in old_ph.items():
        if field not in still and new.get(field) is not None:
            updated[field] = pricing_rules.whole_dollar(new[field])
            filled.append(field)
        else:
            updated[field] = stand_in[field]
            placeholders[field] = still.get(field, cause)
    if len(warnings_for(updated)) > len(warnings_for(old)):
        return {}, "kept as is: the new prices drew a price sanity warning"
    changes = {f: updated[f] for f in old_ph if updated[f] != old[f]}
    if placeholders != old_ph:
        changes["placeholders"] = placeholders
    if not changes:
        return {}, "nothing new: the menu still lists none of " + ", ".join(old_ph)
    total, _ = total_for(updated)
    changes["tierColor"] = tier_color(total)
    changes["lastUpdated"] = datetime.date.today().isoformat()
    labels = [menu_log.PLACEHOLDER_FIELDS.get(f, f) for f in filled]
    note = (f"read {', '.join(labels)} from the menu" if filled else "no new prices read") + \
           (f"; still placeholders: {', '.join(placeholders)}" if placeholders else "; no placeholders left") + \
           f" (about ${total} for two)"
    return changes, note


def refill():
    venues = load_venues()
    # Venues saved before placeholders were recorded are found the same way apply() records them, so the first run reads them too
    backfill_placeholders(venues, menu_log.load_entries())
    rows = selected(venues)
    work_dir = tempfile.mkdtemp()
    patch, lines = {}, ["| Venue | Result |", "| --- | --- |"]
    import gemini_usage
    for i, v in enumerate(rows):
        if gemini_usage.run_budget_spent():
            lines.append(f"| {v['name']} | not read: this run used its Gemini allowance |")
            continue
        print(f"\n=== {v['name']}: placeholders {v.get('placeholders')}")
        new, record = read_again(v, work_dir, i)
        changes, note = merge(v, new, record)
        if changes:
            patch[v["name"]] = changes
        lines.append(f"| {v['name'].replace('|', '/')} | {note.replace('|', '/')} |")
        print(note)
    with open(PATCH_FILE, "w") as f:
        json.dump(patch, f)
    text = f"Refill: {len(rows)} venue(s) read, {len(patch)} with new prices.\n\n" + "\n".join(lines)
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(text + "\n")


def apply():
    venues = load_venues()
    changed = backfill_placeholders(venues, menu_log.load_entries())
    if changed:
        print(f"Recorded placeholders for {len(changed)} venue(s) saved before they were recorded: {', '.join(changed)}")
    patch = {}
    if os.path.exists(PATCH_FILE):
        with open(PATCH_FILE) as f:
            patch = json.load(f)
    for v in venues:
        changes = patch.get(v["name"])
        if not changes:
            continue
        v.update(changes)
        if not v.get("placeholders"):
            v.pop("placeholders", None)
        _, is_taco = total_for(v)
        if is_taco:
            v["isTaco"] = True
        else:
            v.pop("isTaco", None)
    if changed or patch:
        save_venues(venues)
    print(f"Applied: {len(changed)} backfilled, {len(patch)} refilled.")


def main():
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "backfill":
        venues = load_venues()
        changed = backfill_placeholders(venues, menu_log.load_entries())
        if changed:
            save_venues(venues)
        print(f"Recorded placeholders for {len(changed)} venue(s).")
    elif command == "refill":
        refill()
    elif command == "apply":
        apply()
    else:
        sys.exit("usage: refill_placeholders.py [backfill | refill | apply]")


if __name__ == "__main__":
    main()
