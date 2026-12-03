"""Ask Google Places whether any venue on the map has closed.

Each venue in venues.json is looked up by name near its saved pin (one Text Search request, the cheap Pro field mask: name,
location and businessStatus), using the matching in audit_venues.py. A match whose businessStatus is CLOSED_PERMANENTLY is
written to closure_flags_places.json as {id, name, evidence}; the workflow (closure-check.yml) opens a "Possible closure:
<name> (ID <id>)" issue for each, the same title batch_update_venues.py uses, so the two never open a second issue.
CLOSED_TEMPORARILY and venues with no Google match near their pin are listed in the run summary only: a place Google no
longer finds may have moved or closed, so a person should look. Nothing is written to venues.json.

CLOSURE_LIMIT=N checks only the first N venues. A run refuses to start when it would use more than today's Places budget."""
import os
import sys
import json
import time

import places_usage
import audit_venues

FIELDS = "places.displayName,places.location,places.businessStatus"
FLAGS_FILE = "closure_flags_places.json"

def classify(venue, place, metres, how):
    """('closed' | 'temporary' | 'open' | 'unmatched', evidence) for one venue and the place Google matched to it."""
    if place is None:
        return "unmatched", "No Google place within range of the saved pin."
    status = place.get("businessStatus") or ""
    name = (place.get("displayName") or {}).get("text", "")
    detail = f"Google Places lists \"{name}\" ({metres} m from the saved pin, matched by {how}) as {status or 'no status'}."
    if status == "CLOSED_PERMANENTLY":
        return "closed", detail
    if status == "CLOSED_TEMPORARILY":
        return "temporary", detail
    return "open", detail

def check(venues, api_key, delay=0.2, search=audit_venues.search):
    results = []
    for i, venue in enumerate(venues, 1):
        place, metres, how = audit_venues.pick(venue, search(venue, api_key, FIELDS))
        state, evidence = classify(venue, place, metres, how)
        results.append({"id": venue.get("id"), "name": venue["name"], "state": state, "evidence": evidence})
        print(f"{i}/{len(venues)} {venue['name']}: {state}")
        time.sleep(delay)
    return results

def report(results):
    count = lambda s: sum(r["state"] == s for r in results)
    lines = ["## Closure check (Google Places)\n",
             f"{len(results)} venues looked up: {count('open')} open, {count('closed')} permanently closed, "
             f"{count('temporary')} temporarily closed, {count('unmatched')} with no Google match.\n"]
    for state, title in (("closed", "Permanently closed (issue opened)"), ("temporary", "Temporarily closed"),
                         ("unmatched", "No Google match near the saved pin (look at these by hand)")):
        rows = [r for r in results if r["state"] == state]
        if rows:
            lines += [f"### {title}\n"] + [f"- {r['name']} (ID {r['id']})" for r in rows] + [""]
    return "\n".join(lines)

def main():
    api_key = os.environ.get("GOOGLE_PLACES_API_KEY", "").strip()
    if not api_key:
        sys.exit("GOOGLE_PLACES_API_KEY is not set")
    with open("venues.json") as f:
        venues = json.load(f)
    limit = int(os.environ.get("CLOSURE_LIMIT") or 0)
    if limit:
        venues = venues[:limit]
    left = places_usage.remaining_today()
    if len(venues) > left:
        sys.exit(f"Not started: {len(venues)} venues take {len(venues)} Places requests, but only {left} of today's "
                 f"{places_usage.DAILY_LIMIT} are left. Run again with CLOSURE_LIMIT set lower, or after midnight Pacific time.")
    results = check(venues, api_key)
    with open(FLAGS_FILE, "w") as f:
        json.dump([{"id": r["id"], "name": r["name"], "evidence": r["evidence"]} for r in results if r["state"] == "closed"], f, indent=2)
    text = report(results)
    print("\n" + text)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write(text + "\n")

if __name__ == "__main__":
    main()
