"""Per-venue Approve / Deny checkboxes on a Search Grid Cells pull request, and the review issues for undecided venues.

search-cells.yml saves the candidate venues in venue-review/cells-<issue>.json and puts a "Decisions" block (see
decision_block) at the bottom of the pull request description, two task-list items per venue. After the pull request
merges, the venue-review workflow runs `merge`:
  - Approve ticked        -> the venue is folded into venues.json (fold_pending_venues.py gives it an id)
  - Deny ticked           -> dropped and added to excluded-venues.json so later searches skip it
  - neither (or both)     -> held: a `venue-review` issue is opened with the venue's data
Adding the `approve-venue` label to such an issue runs `approve`, which folds that venue in; closing the issue without
the label leaves the venue off the map.

Pasting a menu into a comment on such an issue runs `menu`, which reads the prices from it and rewrites the data block
in the issue body (the venue is still added only when the label is applied).

Usage: python venue_review.py merge | issues | approve | deny | menu
  merge:   PR_BODY                               (reads venue-review/cells-<N>.json, N from "Closes #N" in PR_BODY)
  issues:  PR_URL, PR_NUMBER                     (opens an issue for each venue merge left on hold)
  approve: ISSUE_BODY, ISSUE_NUMBER
  deny:    ISSUE_BODY                            (adds the venue to excluded-venues.json; DENY_REASON optional)
  menu:    ISSUE_BODY, ISSUE_NUMBER, COMMENT_BODY, GEMINI_API_KEY  (a comment of `app: 17.99`-style lines sets prices directly)"""
import os
import re
import sys
import json
import datetime
import subprocess

import fold_pending_venues as fold

REVIEW_DIR = "venue-review"
LABEL = "venue-review"
APPROVE_LABEL = "approve-venue"
DENY_LABEL = "deny-venue"
EXCLUDED_FILE = "excluded-venues.json"
HELD_FILE = os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), "held-venues.json")
DATA_START = "<!-- venue-data"
DATA_END = "venue-data -->"
BOX = re.compile(r"^\s*[-*] \[([ xX])\] (Approve|Deny) <!-- v(\d+) -->\s*$", re.M)

def decision_block(venues):
    lines = ["## Decisions", "",
             "Tick **Approve** or **Deny** for each venue. Leave both empty to hold a venue: it is not added when you merge, "
             "and gets its own `venue-review` issue where you can approve it later.", ""]
    for i, v in enumerate(venues):
        lines += [f"### {v['name']}", f"- [ ] Approve <!-- v{i} -->", f"- [ ] Deny <!-- v{i} -->", ""]
    return "\n".join(lines).rstrip()

def parse_decisions(body, count):
    """Return a list of 'approve' / 'deny' / 'hold', one per venue. Both boxes ticked, or neither, means hold."""
    ticked = {}
    for mark, kind, idx in BOX.findall(body or ""):
        if mark.lower() == "x":
            ticked.setdefault(int(idx), set()).add(kind.lower())
    out = []
    for i in range(count):
        t = ticked.get(i, set())
        out.append("approve" if t == {"approve"} else "deny" if t == {"deny"} else "hold")
    return out

def issue_body(venue, source_url):
    data = json.dumps(venue, indent=2)
    prices = ", ".join(f"{label} ${venue[k]:g}" for k, label in
                       [("app", "appetizer"), ("casualMain", "casual main"), ("premiumMain", "premium main"),
                        ("drink", "drink"), ("dessert", "dessert")] if k in venue)
    notes = [n for n in venue.get("reviewNotes") or [] if str(n).strip()]
    flagged = ("### ⚠️ Flagged for double-checking\n\nThe importer flagged this venue during the grid search:\n\n"
               + "\n".join(f"- {n}" for n in notes) + "\n\n") if notes else ""
    town = ", ".join(p for p in (venue.get("city"), venue.get("state")) if p) or "unknown (add city and state to the JSON below)"
    return (f"Held from {source_url} for later review.\n\n"
            f"- **Cuisine:** {venue.get('category', '?')}\n- **Town:** {town}\n- **Website:** {venue.get('website', 'none')}\n"
            f"- **Prices:** {prices}\n\n"
            f"{flagged}"
            f"Add the `{APPROVE_LABEL}` label to put this venue on the map. Add the `{DENY_LABEL}` label to leave it off and keep "
            "it from coming back in later searches. Close the issue to leave it off without blacklisting it. "
            "Fix the prices or cuisine first by editing the JSON below.\n\n"
            f"{DATA_START}\n{data}\n{DATA_END}")

def parse_issue_venue(body):
    m = re.search(re.escape(DATA_START) + r"\s*(.*?)\s*" + re.escape(DATA_END), body or "", re.S)
    if not m:
        raise SystemExit("No venue data block found in the issue.")
    return json.loads(m.group(1))

def gh(*args):
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout

def write_pending(name, venues):
    os.makedirs(fold.PENDING_DIR, exist_ok=True)
    with open(os.path.join(fold.PENDING_DIR, name), "w") as f:
        json.dump(venues, f, indent=2)
        f.write("\n")

def merge():
    """Fold the approved venues and delete the review file. Held venues go to HELD_FILE for issues() to open once the
    push has succeeded (the fold is redone from a fresh checkout if the push is rejected, so it must not open issues)."""
    body = os.environ["PR_BODY"]
    m = re.search(r"Closes #(\d+)", body)
    if not m:
        raise SystemExit("No 'Closes #N' in the pull request description.")
    path = os.path.join(REVIEW_DIR, f"cells-{m.group(1)}.json")
    if not os.path.exists(path):
        print(f"{path} not found; nothing to do.")
        return
    with open(path) as f:
        venues = json.load(f)
    decisions = parse_decisions(body, len(venues))
    approved = [v for v, d in zip(venues, decisions) if d == "approve"]
    held = [v for v, d in zip(venues, decisions) if d == "hold"]
    denied = [v for v, d in zip(venues, decisions) if d == "deny"]
    print(f"{len(approved)} approved, {len(held)} held, {decisions.count('deny')} denied.")
    if approved:
        write_pending(f"cells-{m.group(1)}.json", approved)
    os.remove(path)
    fold.main()
    exclude(denied, "denied in venue review")
    with open(HELD_FILE, "w") as f:
        json.dump(held, f)

def open_review_venues():
    """[(issue number, venue)] for every open `venue-review` issue whose venue-data block can be read. [] when the issues
    cannot be listed, so a lookup failure never stops a run (it only means a duplicate issue may be opened)."""
    try:
        out = gh("issue", "list", "--label", LABEL, "--state", "open", "--limit", "1000", "--json", "number,body")
        issues_found = json.loads(out)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        print(f"Could not list open review issues ({e}); duplicates are not checked.")
        return []
    found = []
    for issue in issues_found:
        try:
            found.append((issue["number"], parse_issue_venue(issue.get("body"))))
        except (SystemExit, ValueError, KeyError, TypeError):
            continue
    return found

def issues():
    """Open a review issue for each held venue, unless an open review issue already holds the same venue (see
    triage.held_match). Then it comments on that issue instead of opening another."""
    if not os.path.exists(HELD_FILE):
        return
    with open(HELD_FILE) as f:
        held = json.load(f)
    if not held:
        return
    import triage  # here, not at the top: triage imports this module
    pr_url = os.environ.get("PR_URL", f"pull request #{os.environ.get('PR_NUMBER', '?')}")
    known = open_review_venues()
    for v in held:
        number = triage.held_match(v, known)
        if number is not None:
            try:
                prices = ", ".join(f"{k} ${v[k]:g}" for k in ("app", "casualMain", "premiumMain", "drink", "dessert") if k in v)
                gh("issue", "comment", str(number), "--body",
                   f"Found again in {pr_url} and held again, so no new review issue was opened. The venue data above was "
                   f"not changed. This search read: {prices or 'no prices'}.")
            except (OSError, subprocess.SubprocessError) as e:
                print(f"Could not comment on #{number} ({e}).")
            print(f"{v['name']} already has open review issue #{number}; skipped.")
            continue
        url = gh("issue", "create", "--title", f"[Venue Review]: {v['name']}", "--label", LABEL,
                 "--body", issue_body(v, pr_url)).strip()
        print(f"Opened a review issue for {v['name']}.")
        m = re.search(r"/issues/(\d+)", url)
        if m:
            known.append((int(m.group(1)), v))  # two copies of one venue in the same run get one issue

def approve():
    venue = parse_issue_venue(os.environ["ISSUE_BODY"])
    write_pending(f"review-{os.environ['ISSUE_NUMBER']}.json", [venue])
    fold.main()

def exclude(venues, reason):
    """Put each venue on excluded-venues.json so later searches skip it. Venues already listed (same name key) are left
    alone, so a rerun after a rejected push does not add duplicates."""
    import add_city
    if not venues:
        return
    with open(EXCLUDED_FILE) as f:
        excluded = json.load(f)
    known = {add_city.name_key(e["name"]) for e in excluded}
    for v in venues:
        key = add_city.name_key(v["name"])
        if key in known:
            print(f"{v['name']} is already on {EXCLUDED_FILE}.")
            continue
        known.add(key)
        excluded.append({"name": v["name"], "reason": reason})
        print(f"Added {v['name']} to {EXCLUDED_FILE} ({reason}).")
    with open(EXCLUDED_FILE, "w") as f:
        json.dump(excluded, f, indent=2, ensure_ascii=False)
        f.write("\n")

def deny():
    """Put the venue on excluded-venues.json so later searches skip it. The reason is the optional DENY_REASON."""
    venue = parse_issue_venue(os.environ["ISSUE_BODY"])
    reason = (os.environ.get("DENY_REASON") or "").strip() or "denied in venue review"
    exclude([venue], reason)

def set_output(key, value):
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a") as f:
            one_line = re.sub(r"[\r\n]+", " ", str(value))  # outside the f-string: Python 3.11 forbids backslashes inside one
            f.write(f"{key}={one_line}\n")

PRICE_KEYS = ("app", "casualMain", "premiumMain", "drink", "dessert")
OVERRIDE_LINE = re.compile(r"^\s*(app|casualMain|premiumMain|drink|dessert)\s*:\s*\$?\s*(\d+(?:\.\d+)?)\s*$", re.I)

def parse_price_overrides(text):
    """Return {key: price} when every non-blank line of the comment is a `key: price` line, else {} (a pasted menu)."""
    lines = [l for l in (text or "").splitlines() if l.strip()]
    found = {}
    for line in lines:
        m = OVERRIDE_LINE.match(line)
        if not m:
            return {}
        key = next(k for k in PRICE_KEYS if k.lower() == m.group(1).lower())
        found[key] = float(m.group(2))
    return found

def menu():
    """Read prices from a menu pasted into a comment and write them into the venue data block of the issue body.
    The venue is not added to the map; add the `approve-venue` label afterward to do that."""
    # Imported here because it creates a Gemini client on import and the other commands do not need one
    import statistics
    import add_venue_from_issue as add
    import pricing_rules

    number = os.environ["ISSUE_NUMBER"]
    body = os.environ["ISSUE_BODY"]
    comment = os.environ.get("COMMENT_BODY", "")
    venue = parse_issue_venue(body)
    overrides = parse_price_overrides(comment)
    defaulted, kept = [], []
    if overrides:
        # A comment of "app: 17.99" style lines sets those prices directly; any price left out keeps its saved value
        merged = {k: overrides.get(k, venue.get(k)) for k in PRICE_KEYS}
        missing = [k for k in PRICE_KEYS if merged[k] is None]
        if missing:
            set_output("error", "Those prices leave out " + ", ".join(missing) + ", and the venue has no saved value for "
                                "it. Include all five: app, casualMain, premiumMain, drink, dessert.")
            sys.exit(1)
        app, casual, premium, drink, dessert = (merged[k] for k in PRICE_KEYS)
        source = "the prices you gave"
    else:
        # A partial menu (a dessert-only page, say) updates only the categories it has prices for
        pricing = add.pricing_from_menu_text(comment, require_main=False)
        if not pricing:
            set_output("error", "I could not read prices from that text. Reply with the full menu page (open it, select all, "
                                "copy, paste); it needs at least a handful of dish prices like $12.99. Or reply with lines "
                                "like `app: 17.99`.")
            sys.exit(1)

        def found(pricing_key):
            return round(statistics.median(pricing[pricing_key]), 2) if pricing.get(pricing_key) else None

        casual = found("casualMains") or venue.get("casualMain")
        if casual is None:
            set_output("error", "That text has no main course prices and the venue has no saved casual main. Paste the "
                                "dinner menu, or reply with a line like `casualMain: 27.70`.")
            sys.exit(1)
        # For each category: the menu's median, else the saved value, else a stand-in based on the casual main
        sv = pricing_rules.stand_in_prices(casual)
        stand_ins = {"premiumMains": ("premiumMain", sv["premiumMain"], "premium main"),
                     "apps": ("app", sv["app"], "appetizer"),
                     "drinks": ("drink", sv["drink"], "drink"),
                     "desserts": ("dessert", sv["dessert"], "dessert")}
        values, kept, defaulted = {}, [], []
        for pricing_key, (venue_key, stand_in, label) in stand_ins.items():
            values[venue_key] = found(pricing_key)
            if values[venue_key] is None:
                if venue.get(venue_key) is not None:
                    values[venue_key] = venue[venue_key]
                    kept.append(label)
                else:
                    values[venue_key] = stand_in
                    defaulted.append(label)
        premium, app, drink, dessert = values["premiumMain"], values["app"], values["drink"], values["dessert"]
        source = "your menu"
        replaced = {venue_key for pricing_key, (venue_key, _, _) in stand_ins.items() if found(pricing_key) is not None}
    if overrides:
        replaced = set(overrides)
    # Prices given in the comment are no longer placeholders; a new stand-in is one (see menu_log.placeholder_causes)
    placeholders = {k: c for k, c in (venue.get("placeholders") or {}).items() if k not in replaced}
    labels = {"premium main": "premiumMain", "appetizer": "app", "drink": "drink", "dessert": "dessert"}
    placeholders.update({labels[l]: "not_on_menu" for l in defaulted if l in labels})
    if placeholders:
        venue["placeholders"] = placeholders
    else:
        venue.pop("placeholders", None)

    # Whole dollars, like every saved price (pricing_rules.whole_dollar)
    app, casual, premium, drink, dessert = (pricing_rules.whole_dollar(p) for p in (app, casual, premium, drink, dessert))
    is_taco = pricing_rules.is_taco_place(venue.get("name", ""), venue.get("category", "")) \
        and pricing_rules.per_taco_prices(app, casual)
    total = round((app + (2 if is_taco else 1) * casual + premium + 2 * drink + dessert) * 1.30)
    venue.update({"app": app, "casualMain": casual, "premiumMain": premium, "drink": drink, "dessert": dessert,
                  "tierColor": add.calculate_tier_color(total),
                  "lastUpdated": datetime.date.today().isoformat()})
    if is_taco:
        venue["isTaco"] = True
    else:
        venue.pop("isTaco", None)

    m = re.match(r"Held from (.*?) for later review\.", body)
    gh("issue", "edit", number, "--body", issue_body(venue, m.group(1) if m else "an earlier search"))

    summary = (f"Prices updated from {source}: appetizer ${app:g}, casual main ${casual:g}, premium main ${premium:g}, "
               f"drink ${drink:g}, dessert ${dessert:g} (about ${total} for two).")
    if kept:
        summary += " Your menu had no " + (", ".join(kept)) + " prices, so the saved " + ("value was" if len(kept) == 1 else "values were") + " kept."
    if defaulted:
        summary += " No menu price was found for the " + ", ".join(defaulted) + ", so a typical stand-in was used."
    if premium < casual:
        summary += (f" Check the tiers: the premium main (${premium:g}) is lower than the casual main (${casual:g}), so the "
                    "dishes may have been sorted wrongly. Reply with lines like `casualMain: 27.70` to correct it.")
    summary += f" Add the `{APPROVE_LABEL}` label to put the venue on the map."
    set_output("summary", summary)
    print(summary)

if __name__ == "__main__":
    {"merge": merge, "issues": issues, "approve": approve, "deny": deny, "menu": menu}[sys.argv[1]]()
