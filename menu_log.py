"""A running record of how each venue's menu was (or was not) read, so a better menu importer can be built from real cases.

add_venue_from_issue.py calls start() when it begins looking for prices, step() each time one source succeeds or fails,
and finish() once it knows the outcome. That writes one JSON line per venue. The workflows run on throwaway runners, so
each run ends with `python menu_log.py publish`, which appends its lines to menu-log.jsonl on the menu-log branch (kept
off main so it never triggers a site rebuild; the same arrangement as places_usage.py). Read it back with:

    python menu_log.py report [--recent N] [--days D]
                                               problem sites, failure reasons and venues still without a menu
    python menu_log.py placeholders            the venues on the map with placeholder prices, one JSON line per (field, cause)
    python menu_log.py export                  every record as JSON lines, for analysis elsewhere

One record per venue per importer run:
    v, t, run, workflow, issue          when and where it ran
    venue, website, host, website_status, menu_url, reply
                                        the venue and what the importer had to work with. reply is true when someone
                                        pasted a menu into the issue, which is the ground truth the importer failed to
                                        find by itself
    outcome                             menu_read | menu_read_partial | web_search_only | none | reply_unreadable | incomplete
    source                              the source that supplied the prices (or the last one tried)
    defaulted                           categories filled with stand-in numbers (never "drink": see drink_guessed)
    placeholders                        {field: cause} for each category filled with a stand-in (app, premiumMain, drink,
                                        dessert; causes in PLACEHOLDER_CAUSES). The same dict is saved on the venue, so the
                                        map can show those prices as estimates. Absent on records before Nov 30, where
                                        record_placeholders works it out from defaulted, drink_guessed and the steps
    drink_guessed                       true when prices were read but none was a drink, so the drink is the stand-in (the
                                        larger of $8 and 0.7 times the casual main). Kept apart from defaulted so the outcome stays
                                        menu_read and triage.py still approves the venue; absent on records before Nov 28,
                                        where the report infers it from an empty drinks list
    pricing                             the category lists that were read, when there were any
    final                               the five numbers saved on the map
    steps                               every attempt in order: {step, result, url, host, detail, n, platform, chars}

Steps and results are short fixed words so they can be counted. A result of "ok" is a success; anything else is a reason:
    page_combined too_few_prices | gemini_error | no_casual_main | ok        (the short pages of a site read together, each had under 6 prices)
    pasted_text   binary | too_few_prices | gemini_error | no_casual_main | ok
    page_html     too_few_prices | gemini_error | no_casual_main | ok        (a page read with a plain request)
    page_browser  too_few_prices | gemini_error | no_casual_main | ok        (a page read with a headless browser)
                  On these text steps: compacted = characters left after repeated passages were taken out of a text over
                  60,000 characters (compact_repeats); text_cut = true when it was still over 60,000 and Gemini read only the
                  first 60,000. A page read for one category (a Desserts page, a drinks page) needs 3 prices, not 6.
    page_screenshot ok | no_casual_main | no_prices | gemini_error | failed (screenshots of a page whose text gave too
                  few prices, read as a picture after every text read on the site failed; tiles = how many screenshots;
                  the site_pages ok step that follows has detail "screenshot")
    yelp_menu     not_fetched | not_this_venue | too_few_prices | gemini_error | no_casual_main | ok   (the Yelp menu page of a listing the Claude search found)
                  markup_suspect = logged after ok when the prices only look like menu prices once divided by a flat factor (detail "x1.4 share 0.96"); nothing is changed on it
                  markup_fit = logged after ok when no factor reached markup_suspect's share but the best of 1.2-1.5 turns at least 30% of the prices into menu-style prices (detail "x1.3 share 0.45"); a partial fit, nothing is changed on it
                  blocked_site_source = logged after ok when the venue's own site answered with a bot check, so these third-party prices stand in for the restaurant's own (detail "own_site_bot_challenge")
    maps_menu     bot_challenge | limited_view | no_listing | not_this_venue | no_menu_tab | failed | tab_read | too_few_prices | gemini_error | no_casual_main | implausibly_low | ok
                  (the Menu tab of the venue's Google Maps listing, read with a headless browser. tab_read = the tab was opened and its
                  text taken, n = dollar prices seen; it is followed by the result of reading that text. no_menu_tab = the listing has none.
                  limited_view = Google served the signed-out listing, which has no Menu tab. The step runs only when MAPS_MENU=1)
    fetch         http_<code> | guess_404 | bot_challenge | tls_failed | connection_failed | fetch_error | skipped_tls_host | not_a_page
                  | truncated (the page filled the download cap, FETCH_LIMIT, 8 MB; what was read is still used; n = bytes)
    browser       unavailable | limit | failed | bot_challenge | ok   (bot_challenge with detail "same_short_page" = the host refused a
                  plain request and the browser drew the same short page for two different pages of it)
    pdf           download_or_parse_error | no_prices | no_casual_main | too_few_prices | ok  (PDF or image menus.
                  no_casual_main = a page with prices but no main course, such as a starters page; its prices are kept and merged into
                  the page with the mains, see page: partial_pages_merged)
    menu_link     google_search_url                                          (a google.com/search or /searchviewer link, which holds no readable menu)
    site_pages    no_menu_page_found | bot_challenge | social_site | implausibly_low | ok  (the restaurant's own site; social_site = the website is a Facebook or Instagram page, so the site walk and Gemini's site read were skipped; n = pages tried; implausibly_low = prices so low the page is probably template filler, other sources tried first; home_rendered = the home page's plain HTML was a script shell with no menu links, so it was read in a browser for its links, chars = the plain text's length)
    page          load_more | no_prices_links_followed | partial_pages_merged | sibling_pages_merged | menustar_read | slickmenus_read | slickmenus_too_few_prices | duplicate_page | error_redirect      (observations about a page, not failures; partial_pages_merged = pages of the site that had prices but no main course
                  (menu images, PDFs, text pages, tabs) were added to the page that had the mains, n = pages merged;
                  menustar_read = a MenuStar ordering page (themenustar2.com) whose categories were each read through its own
                  functions/restaurant.php call, n = categories read, pages = categories on the page;
                  slickmenus_read = a site built on SlickMenus (ng-app="restaurant.app"), whose own menu page opens only the
                  first category, so its slickmenus.com/restaurants/<slug>/menu page was read in a browser instead (url = that
                  page, n = price-like numbers in its text); slickmenus_too_few_prices = that page gave under 6, so the site's
                  own page was read as before;
                  sibling_pages_merged = the page with the mains had no appetizers or desserts, so up to 3 other linked menu pages were
                  read; n = pages merged, pages = pages read;
                  drinks_page_merged | drinks_page_no_prices | drinks_page_no_drinks | drinks_page_none_linked = the menu that
                  gave the mains priced no drinks, so the drinks, cocktail, bar or wine-and-beer pages the site links to were
                  tried, best first (up to 4 pages, 2 Gemini reads): merged = its drink prices were added (n = prices kept, at
                  most the drink ceiling), no_prices = a web page with fewer than 3 price-like numbers in its text (n = numbers
                  found, pictures = drink menu pictures on it; the first is read and its result follows with picture = its url),
                  no_drinks = read but fewer than 2 usable drink prices, none_linked = the site links no drinks page;
                  detail "after_yelp" = tried on the restaurant's own site after its Yelp menu priced no drinks;
                  duplicate_page = a URL
                  skipped because it is the same page as one already read: another spelling of the address, a redirect to a page
                  already tried, or a made-up path whose text matches a page that had no prices; logged once per page;
                  error_redirect = a URL whose query says the site sent a missing page here, as in /?aspxerrorpath=/menu, never read)
    site_gemini   too_few_prices | lunch_prices_suspected | implausibly_low | error | ok
    search_gemini error | no_sources | searched_no_sources | ok     (the importer's Gemini web search was removed on Nov 26, so nothing logs this any more; older records
                  keep it. no_sources: no search queries and no pages; searched_no_sources: the call ran n search queries but cited no pages)
    prices        apps_above_casual                                          (a note on the prices read, from any source: the appetizers cost more than the
                  casual mains, so they were dropped as misfiled entrees and the stand-in was used; n = how many; apps and casual = the
                  prices in the two lists at that moment, sorted, numbers only, so a later look can tell whether the dropped list was
                  misfiled entrees or real appetizers)
                  premium_overlaps_casual                                    (most premium mains are the same dishes as the casual mains and the
                  medians are within 25%, so the menu has no real premium tier; the venue is flagged for a second look; n = premium items;
                  premium and casual = the prices in the two lists at that moment, sorted, numbers only, so a later look can tell
                  whether the casual list held protein-variant upcharges (Chicken $15.95, Seafood $19.95) of the same dishes)
    gemini        run_budget_reached                                         (the run's Gemini allowance, RUN_BUDGET_USD, was spent; logged once, and every later
                  Gemini call in the run is skipped; see gemini_usage.py and budget.py)
    gemini        cap_reached                                                (Gemini answered 429 RESOURCE_EXHAUSTED "monthly spending cap", or 402 RESOURCE_EXHAUSTED "prepayment credits are depleted"; logged once, and every later
                  Gemini call in the run is skipped, so the steps after it show gemini_error with the detail "spending cap was reached earlier")
    search_claude no_key | error | refused | no_prices | ok         (pages = search results seen; read = pages fetched or cited; searches / fetches = tool uses
                  the API reported, so read=0 with fetches=1 means the fetch ran but returned nothing; tokens_in / tokens_out = API tokens used)
    claude_fetch  failed                                             (a page Claude tried to fetch came back as an error; detail = the API's error code, e.g.
                  url_not_accessible; logged just before the search_claude step; with no url, detail also holds the tool input Claude sent,
                  as in invalid_tool_input)
guess_404 is a made-up menu path (/menu, /food-menu) the site does not have; the report leaves it out of the failure counts.
bot_challenge means the site answered with a bot check ("Just a moment...", a captcha) instead of the page. The importer
stops guessing pages on that host and goes on to Gemini and web search; the venue needs a pasted menu.
Add a new word where the importer learns a new way to fail; the report counts whatever it finds.

The report's list of venues still without a real menu leaves out venues fixed by hand (saved prices differ from the logged
ones) and candidates never added to the map, because neither shows in the log; see classify_unresolved. It reads venues.json
beside this file and skips that check when the file is missing.

Nothing here raises: a logging problem must never stop a venue from being added. Menu text itself is not stored, only
counts and the prices read. Add it later if sample pages are wanted for testing a new importer."""
import atexit
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse
from collections import Counter, defaultdict

BRANCH = "menu-log"
DATA_FILE = "menu-log.jsonl"
VERSION = 1

# Outcomes that count against a site in the report. menu_read_partial priced the main course but had to invent other categories.
PROBLEM_OUTCOMES = {"none", "web_search_only", "menu_read_partial", "reply_unreadable", "incomplete"}
# Outcomes that leave the venue without a real menu on the map. A later menu_read for the same venue resolves it.
UNRESOLVED_OUTCOMES = {"none", "web_search_only", "reply_unreadable", "incomplete"}

PRICE_KEYS = ("app", "casualMain", "premiumMain", "drink", "dessert")


def name_key(name):
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def still_estimates(venue, final):
    """True when the venue's saved prices are exactly the five numbers the importer logged for it."""
    try:
        return all(abs(float(venue[k]) - float(final[k])) < 0.005 for k in PRICE_KEYS)
    except (KeyError, TypeError, ValueError):
        return False


def load_map_venues(path=None):
    """{name_key: venue} for the venues on the map, or None when venues.json cannot be read (nothing is then left out)."""
    try:
        with open(path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "venues.json")) as f:
            return {name_key(v.get("name")): v for v in json.load(f)}
    except (OSError, ValueError, AttributeError, TypeError):
        return None


def classify_unresolved(entries, on_map):
    """Split the venues whose latest import has no real menu into (still_needs_menu, fixed_by_hand, not_on_map).

    The log only records what the importer did. A venue fixed by editing its venue-review issue or with Edit Venue price
    overrides leaves no record, so its last record still says the import failed. A venue needs a menu only while it is on
    the map and its saved prices are still the importer's own numbers. A candidate the grid search found but nobody
    approved is not on the map. With on_map None every such venue counts as still needing a menu. Newest first."""
    latest, last_final = {}, {}
    for e in sorted(entries, key=lambda e: e.get("t", "")):
        key = (e.get("venue") or "").lower()
        latest[key] = e
        if e.get("final"):
            last_final[key] = e["final"]
    needs, fixed, off = [], [], []
    for key, e in latest.items():
        if e.get("outcome") not in UNRESOLVED_OUTCOMES:
            continue
        venue = None if on_map is None else on_map.get(name_key(e.get("venue")))
        final = e.get("final") or last_final.get(key)
        if on_map is None:
            needs.append(e)
        elif venue is None:
            off.append(e)
        elif final and not still_estimates(venue, final):
            fixed.append(e)
        else:
            needs.append(e)
    newest = lambda rows: sorted(rows, key=lambda e: e["t"], reverse=True)
    return newest(needs), newest(fixed), newest(off)


# priceSource values the weekly price refresh (batch_update_venues.py) stamps on what it writes. A venue carrying one of
# them has search-derived (or re-read PDF) prices, so the next refresh may replace them. Edit Venue stamps "hand" or "menu".
REFRESH_SOURCES = ("search", "pdf")


def log_index(entries):
    """({name key: latest menu-log record}, {name key: last logged final prices}). Matched by name: the venue_id in
    the log is not unique (grid runs that ran side by side handed out the same id)."""
    latest, finals = {}, {}
    for e in sorted(entries, key=lambda e: e.get("t", "")):
        key = name_key(e.get("venue"))
        latest[key] = e
        if e.get("final"):
            finals[key] = e["final"]
    return latest, finals


def protection_reason(v, index):
    """Why this venue's saved prices must not be replaced by a web-search estimate, or None when a refresh may.

    The refresh stamps priceSource "search" (or "pdf") on what it writes, so those venues are fair game again. Edit Venue
    stamps "hand" or "menu". Anything else is judged from the menu log: prices that still equal what the importer read
    from the restaurant's own menu, or that differ from the importer's numbers (someone changed them), are protected.
    A venue with no log record has no known source and is refreshed as before."""
    source = v.get("priceSource")
    if source in REFRESH_SOURCES:
        return None
    if source == "hand":
        return "prices were typed in by hand"
    if source == "menu":
        return "prices were read from a menu someone pasted"
    latest, finals = index
    key = name_key(v.get("name"))
    record, final = latest.get(key), finals.get(key)
    if record is None or not final:
        return None
    if not still_estimates(v, final):
        return "saved prices differ from the importer's, so someone changed them"
    if record.get("outcome") in ("menu_read", "menu_read_partial"):
        return "prices were read from the restaurant's own menu"
    return None


# Hints about what builds a menu page; many failures turn out to share a platform, which is what a better importer would target
PLATFORMS = (
    ("toast", ("toasttab.com", "toast.app", "toasttab")), ("popmenu", ("popmenu.com", "popmenu")),
    ("squarespace", ("squarespace.com", "static1.squarespace", "squarespace")), ("wix", ("wixsite.com", "wixstatic.com", "wix.com", "parastorage.com")),
    ("wordpress", ("wp-content", "wp-includes")), ("bentobox", ("getbento.com", "bentobox")), ("owner", ("owner.com",)),
    ("chownow", ("chownow.com",)), ("olo", ("olo.com",)), ("singleplatform", ("singleplatform.com", "singleplatform")),
    ("spoton", ("spoton.com",)), ("clover", ("clover.com",)), ("square", ("square.site", "squareup.com", "squarespace-cdn")),
    ("menufy", ("menufy.com",)), ("doordash", ("doordash.com",)), ("opentable", ("opentable.com",)), ("resy", ("resy.com",)),
    ("gloriafood", ("gloriafood", "foodbooking.com")), ("webflow", ("webflow.com", "webflow.io")), ("duda", ("dudaone.com", "multiscreensite.com")),
    ("slickmenus", ("slickmenus.com", 'ng-app="restaurant.app"')),
)

_cur = None  # the record being built, or None when no venue is being priced


def log_path():
    return os.environ.get("MENU_LOG") or os.path.join(os.environ.get("RUNNER_TEMP") or tempfile.gettempdir(), "menu-log.jsonl")


def host_of(url):
    try:
        return urllib.parse.urlparse(url or "").netloc.lower().removeprefix("www.") or None
    except Exception:
        return None


def platform_of(url="", html=""):
    """A short name for the site builder or ordering platform behind a page, or None. A guess from the URL and the start of the HTML."""
    haystack = ((url or "") + " " + (html or "")[:200000]).lower()
    for name, needles in PLATFORMS:
        if any(n in haystack for n in needles):
            return name
    return None


def _scrub(text, limit=200):
    """Short, single-line, and free of anything that looks like a key or a token."""
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    text = re.sub(r"(?i)(key|token|authorization)=\S+", r"\1=***", text)
    text = re.sub(r"AIza[0-9A-Za-z_\-]{20,}|sk-[A-Za-z0-9_\-]{20,}", "***", text)
    return text[:limit]


def active():
    return _cur is not None


def start(**context):
    """Begin the record for one venue. Steps logged before this are ignored, so fetches made while checking a website's
    identity do not look like menu failures."""
    global _cur
    try:
        _cur = {"context": context, "steps": [], "t0": time.time()}
    except Exception:
        _cur = None


def step(step, result, url=None, detail=None, **extra):
    """Note one attempt. Does nothing outside start()/finish()."""
    if _cur is None:
        return
    try:
        entry = {"step": step, "result": result}
        if url:
            entry["url"] = _scrub(url, 300)
            entry["host"] = host_of(url)
        if detail:
            entry["detail"] = _scrub(detail)
        entry.update({k: v for k, v in extra.items() if v is not None})
        _cur["steps"].append(entry)
    except Exception:
        pass


def finish(outcome, **fields):
    """Write the record. Safe to call when nothing was started."""
    global _cur
    if _cur is None:
        return
    record, _cur = _cur, None
    try:
        context = record["context"]
        website = context.get("website") or ""
        line = {
            "v": VERSION, "t": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "run": os.environ.get("GITHUB_RUN_ID", ""), "workflow": os.environ.get("GITHUB_WORKFLOW", "local"),
            "issue": os.environ.get("ISSUE_NUMBER") or None,
            "venue": context.get("venue"), "website": website or None, "host": host_of(website),
            "website_status": context.get("website_status"), "menu_url": context.get("menu_url") or None,
            "reply": bool(context.get("reply")), "outcome": outcome,
            "seconds": round(time.time() - record["t0"], 1),
            **{k: v for k, v in fields.items() if v not in (None, "", [], {})},
            "steps": record["steps"],
        }
        with open(log_path(), "a") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
    except Exception as e:
        print(f"Could not log the menu import: {e}")


@atexit.register
def _unfinished():
    """A run that ended mid-search (a crash, an abort) still leaves a record."""
    if _cur is not None:
        finish("incomplete")


# ---------------------------------------------------------------- saving to the menu-log branch

def git(*args, cwd=None):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)


def publish():
    """Append this run's lines to menu-log.jsonl on the menu-log branch (created on first use)."""
    path = log_path()
    if not os.path.exists(path) or not os.path.getsize(path):
        print("No menu imports to log.")
        return
    with open(path) as f:
        lines = [l for l in f.read().splitlines() if l.strip()]
    ident = ["-c", "user.name=github-actions[bot]", "-c", "user.email=github-actions[bot]@users.noreply.github.com"]
    work = os.path.join(tempfile.mkdtemp(), "menulog")
    for attempt in range(1, 7):
        if git("worktree", "prune").returncode:
            break
        have_branch = git("fetch", "origin", f"+refs/heads/{BRANCH}:refs/remotes/origin/{BRANCH}").returncode == 0
        if git("worktree", "add", "--detach", work, f"origin/{BRANCH}" if have_branch else "HEAD").returncode:
            break
        if not have_branch:
            # First use: start a history of its own, holding nothing but the log
            git("checkout", "--orphan", BRANCH, cwd=work)
            git("rm", "-rf", "--quiet", ".", cwd=work)
        with open(os.path.join(work, DATA_FILE), "a") as f:
            f.write("\n".join(lines) + "\n")
        git("add", DATA_FILE, cwd=work)
        message = f"Log {len(lines)} menu import(s) from run {os.environ.get('GITHUB_RUN_ID', 'local')}"
        if git(*ident, "commit", "--quiet", "-m", message, cwd=work).returncode == 0:
            pushed = git("push", "origin", f"HEAD:refs/heads/{BRANCH}", cwd=work)
            if pushed.returncode == 0:
                os.remove(path)
                git("worktree", "remove", "--force", work)
                print(f"Logged {len(lines)} menu import(s) to the {BRANCH} branch.")
                return
            print(f"Push rejected (attempt {attempt}): {pushed.stderr.strip()[-200:]}")
        git("worktree", "remove", "--force", work)
    print("Could not save the menu log; this run's menu imports are not recorded.")


def load_entries():
    """Every logged record, read from the menu-log branch on origin."""
    if git("fetch", "origin", f"+refs/heads/{BRANCH}:refs/remotes/origin/{BRANCH}").returncode:
        return []
    entries = []
    for line in git("show", f"origin/{BRANCH}:{DATA_FILE}").stdout.splitlines():
        try:
            entries.append(json.loads(line))
        except ValueError:
            continue
    return entries


# ---------------------------------------------------------------- the report

def within_days(entries, days, now=None, offset=0):
    """Records from the `days` days ending `offset` days before now. offset=days gives the period before that."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    end = now - datetime.timedelta(days=offset)
    start = end - datetime.timedelta(days=days)
    fmt = lambda d: d.strftime("%Y-%m-%dT%H:%M:%S")
    return [e for e in entries if fmt(start) <= (e.get("t") or "")[:19] < fmt(end)]


# Results that record a normal event, not a failure: a guessed menu path (/menu, /food-menu) the site does not have,
# the Maps Menu tab being opened (what its text yielded is the next step), and a script-shell home page read in a browser
QUIET_RESULTS = {("fetch", "guess_404"), ("maps_menu", "tab_read"), ("site_pages", "home_rendered")}

def _failures(entry):
    """(step, result) for every attempt in a record that did not succeed or merely note something."""
    return [(s["step"], s["result"]) for s in entry.get("steps", [])
            if s.get("result") not in ("ok",) and (s.get("step"), s.get("result")) not in QUIET_RESULTS]


def drink_guessed(entry):
    """True when the record's prices were read but held no drink, so the saved drink is a stand-in. Uses the record's
    drink_guessed field, or for records written before it existed, an empty drinks list in the prices read."""
    if "drink_guessed" in entry:
        return bool(entry["drink_guessed"])
    pricing = entry.get("pricing")
    return bool(pricing) and not pricing.get("drinks")


def defaulted_summary(entries):
    """How often each category got a stand-in number, and which venues lacked a dessert (the usual gap).
    Counts imports, so a venue imported twice counts twice. Venues are newest first, one row per venue.
    drink_guessed counts imports whose drink was a stand-in; drinks are not in defaulted (see drink_guessed above)."""
    counts = Counter(c for e in entries for c in set(e.get("defaulted") or []))
    seen, venues = set(), []
    for e in sorted(entries, key=lambda e: e.get("t", ""), reverse=True):
        if "dessert" not in (e.get("defaulted") or []) or e.get("venue") in seen:
            continue
        seen.add(e.get("venue"))
        platform = next((s["platform"] for s in e.get("steps", []) if s.get("platform")), None)
        venues.append({"venue": e.get("venue"), "site": e.get("host"), "platform": platform,
                       "outcome": e.get("outcome"), "date": (e.get("t") or "")[:10]})
    return {"imports": len(entries), "by_category": dict(counts.most_common()),
            "drink_guessed": sum(1 for e in entries if drink_guessed(e)),
            "with_prices": sum(1 for e in entries if e.get("pricing")),
            "dessert_missing": counts.get("dessert", 0), "dessert_missing_venues": venues}


# ---------------------------------------------------------------- placeholder prices

# The venue fields a stand-in can fill (the casual main is always read: a venue without one gets no prices at all), the
# category names the importer writes in `defaulted`, and the words for why each was a stand-in. The importer saves
# {field: cause} on the venue as `placeholders` (see placeholder_causes); the map shows those prices as estimates, the
# weekly report groups them, and refill_placeholders.py re-reads only those fields after an importer fix.
PLACEHOLDER_FIELDS = {"app": "appetizer", "premiumMain": "premium main", "drink": "drink", "dessert": "dessert"}
PLACEHOLDER_CAUSES = {
    "apps_set_aside": "the appetizers read cost more than the casual mains, so they were set aside as misfiled entrees",
    "not_on_menu": "the menu that was read lists none",
    "not_on_other_pages": "the menu that was read lists none, and the site's other menu pages had none either",
    "no_drinks_page": "the menu lists no drinks and the site links no drinks page",
    "drinks_page_unreadable": "the site's drinks page had no prices that could be read",
    "drinks_page_no_drinks": "the site's drinks page was read but gave no usable drink prices",
    "drinks_page_not_tried": "the menu lists no drinks and no drinks page was tried",
}


def placeholder_causes(steps, defaulted=(), drink_guessed=False):
    """{field: cause word} for each category filled with a stand-in, from the import's steps. defaulted holds the
    importer's category names ("premium main", "appetizer", "dessert"); a guessed drink is passed apart, as the record
    keeps it (see drink_guessed). Never raises."""
    try:
        results = {(s.get("step"), s.get("result")) for s in steps or []}
        out = {}
        labels = {label: key for key, label in PLACEHOLDER_FIELDS.items()}
        for label in defaulted or ():
            key = labels.get(label)
            if not key:
                continue
            if key == "app" and ("prices", "apps_above_casual") in results:
                out[key] = "apps_set_aside"
            elif key in ("app", "dessert") and (("page", "sibling_pages_merged") in results
                                                or ("page", "partial_pages_merged") in results):
                out[key] = "not_on_other_pages"
            else:
                out[key] = "not_on_menu"
        if drink_guessed:
            for result, cause in (("drinks_page_no_drinks", "drinks_page_no_drinks"), ("drinks_page_no_prices", "drinks_page_unreadable"),
                                  ("drinks_page_none_linked", "no_drinks_page")):
                if ("page", result) in results:
                    out["drink"] = cause
                    break
            else:
                out["drink"] = "drinks_page_not_tried"
        return out
    except Exception:
        return {}


def own_site_blocked():
    """True when the venue being priced has a website and a bot_challenge step came from that website's host."""
    if _cur is None:
        return False
    own = host_of(_cur["context"].get("website") or "")
    return bool(own) and any(s.get("result") == "bot_challenge" and s.get("host") == own for s in _cur["steps"])


def current_steps():
    """The steps logged so far for the venue being priced ([] outside start()/finish())."""
    return list(_cur["steps"]) if _cur is not None else []


def record_placeholders(entry):
    """{field: cause} for a logged record: its saved placeholders, or for records written before they were saved, the
    same answer worked out from defaulted, drink_guessed and the steps."""
    if isinstance(entry.get("placeholders"), dict):
        return entry["placeholders"]
    if not entry.get("pricing"):
        return {}
    return placeholder_causes(entry.get("steps"), entry.get("defaulted"), drink_guessed(entry))


def saved_placeholders(venue, record, final):
    """{field: cause} for a venue on the map: its `placeholders` field, or for a venue saved before that field existed,
    the ones its latest log record shows, while its saved prices still equal the ones logged (a venue fixed by hand has
    none), its prices came from a menu and nobody pasted it (a pasted menu keeps saved values for what it lacks)."""
    if isinstance(venue.get("placeholders"), dict):
        return venue["placeholders"]
    if venue.get("priceSource") or not record or not final or record.get("reply") or not still_estimates(venue, final):
        return {}
    if record.get("outcome") not in ("menu_read", "menu_read_partial"):
        return {}
    if source_kind(record.get("source")) in ("search", "paste", "other"):
        return {}
    return record_placeholders(record)


def source_kind(source):
    """A short word for where a record's prices came from, for grouping: site, pdf, gemini_site, yelp, maps, search, paste."""
    s = str(source or "")
    for prefix, kind in (("the menu PDF", "pdf"), ("the menu link", "link"), ("the menu on the restaurant's website", "site"),
                         ("Gemini reading", "gemini_site"), ("the venue's Yelp", "yelp"), ("the Menu tab", "maps"),
                         ("a web search", "search"), ("your pasted menu", "paste")):
        if s.startswith(prefix):
            return kind
    return "other"


def record_platform(entry):
    return next((s["platform"] for s in entry.get("steps", []) if s.get("platform")), None)


def placeholder_summary(entries, on_map):
    """The venues on the map that still carry placeholder prices, grouped so a fix for one cause can be made in a batch.

    on_map is {name key: venue} (load_map_venues); a venue's placeholders are saved_placeholders. Returns {"venues": n, "groups": [{field, cause, venues: [...]}], "platforms":
    Counter of (field, platform)}; each venue row has name, host, platform, source and date."""
    latest, finals = log_index(entries)
    groups, platforms, count = defaultdict(list), Counter(), 0
    for key, venue in (on_map or {}).items():
        record = latest.get(key)
        placeholders = saved_placeholders(venue, record, finals.get(key))
        if not placeholders:
            continue
        count += 1
        platform = record_platform(record) if record else None
        row = {"venue": venue.get("name"), "host": host_of(venue.get("website")) or (record or {}).get("host"),
               "platform": platform, "source": source_kind((record or {}).get("source")),
               "date": venue.get("lastUpdated") or ((record or {}).get("t") or "")[:10]}
        for field, cause in placeholders.items():
            groups[(field, cause)].append(row)
            platforms[(field, platform or "?")] += 1
    rows = [{"field": f, "cause": c, "venues": sorted(v, key=lambda r: r["date"] or "", reverse=True)} for (f, c), v in groups.items()]
    rows.sort(key=lambda g: -len(g["venues"]))
    return {"venues": count, "groups": rows, "platforms": platforms}


def blocked_sites(entries):
    """Hosts that answered the importer with a bot check (a bot_challenge step from the plain request, the browser or the
    site walk), newest first, one row per host: the venues, the first url turned away, how many imports hit it, the date it
    was last seen, whether it was the venue's own site or a page it links to (an ordering page, Yelp), and how the venue's
    latest import ended. Kept so a later fix (another fetcher, a different ordering link) has a list to work from."""
    rows = {}
    for e in sorted(entries, key=lambda e: e.get("t", "")):
        hit = {}
        for s in e.get("steps", []):
            if s.get("result") == "bot_challenge" and s.get("host"):
                hit.setdefault(s["host"], s.get("url"))
        for host, url in hit.items():
            row = rows.setdefault(host, {"host": host, "url": url, "venues": [], "imports": 0, "first": e["t"][:10],
                                         "kind": "own site" if host == e.get("host") else "linked page"})
            if e.get("venue") not in row["venues"]:
                row["venues"].append(e.get("venue"))
            row["imports"] += 1
            row["last"] = e["t"][:10]
            row["outcome"] = e.get("outcome")
            row["source"] = e.get("source")
    return sorted(rows.values(), key=lambda r: r["last"], reverse=True)


def third_party_after_block(entries):
    """Imports whose own site answered with a bot check and whose saved prices came from somewhere else (Yelp, a web search),
    newest first, one row per venue, each with the best markup factor for its price lists (pricing_rules.markup_fit).
    Works on older records too, since it reads only the host, steps, source and pricing."""
    import pricing_rules
    rows = {}
    for e in sorted(entries, key=lambda e: e.get("t", "")):
        own = e.get("host")
        walled = own and any(s.get("result") == "bot_challenge" and s.get("host") == own for s in e.get("steps", []))
        if not walled or source_kind(e.get("source")) not in ("yelp", "search", "maps", "other"):
            continue
        fit = pricing_rules.markup_fit(e.get("pricing"))
        rows[e.get("venue")] = {"venue": e.get("venue"), "host": own, "t": e["t"][:10], "outcome": e.get("outcome"),
                                "source": e.get("source"), "fit": f"x{fit[0]} share {fit[1]}" if fit else None}
    return sorted(rows.values(), key=lambda r: r["t"], reverse=True)


def report(entries, recent=15):
    if not entries:
        return "Menu import log: nothing logged yet."
    entries = sorted(entries, key=lambda e: e.get("t", ""))
    out = [f"Menu import log: {len(entries)} import(s) from {entries[0]['t'][:10]} to {entries[-1]['t'][:10]}", ""]

    outcomes = Counter(e.get("outcome") for e in entries)
    out.append("Outcomes")
    for name, n in outcomes.most_common():
        out.append(f"  {name}: {n} ({round(100 * n / len(entries))}%)")

    reasons = Counter(r for e in entries for r in _failures(e))
    out += ["", "Failure reasons, most common first (step: result)"]
    for (step, result), n in reasons.most_common(15):
        out.append(f"  {n:>4}  {step}: {result}")
    if not reasons:
        out.append("  (none)")

    gaps = defaulted_summary(entries)
    out += ["", "Categories filled with a stand-in number (no price read from a menu)"]
    for cat, n in gaps["by_category"].items():
        out.append(f"  {cat}: {n} of {len(entries)} imports ({round(100 * n / len(entries))}%)")
    if not gaps["by_category"]:
        out.append("  (none)")
    out.append(f"  drink (a stand-in, not counted as defaulted): {gaps['drink_guessed']} of {gaps['with_prices']} imports "
               f"with prices ({round(100 * gaps['drink_guessed'] / max(gaps['with_prices'], 1))}%)")
    if gaps["dessert_missing_venues"]:
        out.append(f"  Venues with no dessert price ({len(gaps['dessert_missing_venues'])}), newest first, 15 shown")
        for v in gaps["dessert_missing_venues"][:15]:
            out.append(f"    {v['venue']}  {v['site'] or 'no website'}  [{v['platform'] or '?'}]  {v['outcome']}  {v['date']}")

    on_map = load_map_venues()
    held = placeholder_summary(entries, on_map)
    out += ["", f"Placeholder prices on the map, venues imported in this period ({held['venues']}), grouped by cause, biggest group first. "
                "Each group is one fix to make in the importer; refill_placeholders.py then re-reads only these fields"]
    for g in held["groups"]:
        label = PLACEHOLDER_FIELDS.get(g["field"], g["field"])
        sites = Counter(r["platform"] or "?" for r in g["venues"])
        out.append(f"  {label}: {g['cause']} ({PLACEHOLDER_CAUSES.get(g['cause'], g['cause'])}): {len(g['venues'])} venue(s); "
                   "platforms " + ", ".join(f"{k} {n}" for k, n in sites.most_common()))
        for r in g["venues"][:8]:
            out.append(f"    {r['venue']}  {r['host'] or 'no website'}  [{r['platform'] or '?'}]  via {r['source']}  {r['date']}")
        if len(g["venues"]) > 8:
            out.append(f"    and {len(g['venues']) - 8} more")
    if not held["groups"]:
        out.append("  (none)")

    # A site is a problem when a fetch of it failed or when a venue on it ended without a full menu
    hosts = defaultdict(lambda: {"venues": set(), "reasons": Counter(), "problem_imports": 0, "imports": 0, "platform": Counter(), "last": ""})
    for e in entries:
        seen = set()
        for s in e.get("steps", []):
            h = s.get("host")
            if not h:
                continue
            row = hosts[h]
            row["venues"].add(e.get("venue"))
            row["last"] = max(row["last"], e["t"])
            if s.get("platform"):
                row["platform"][s["platform"]] += 1
            if s.get("result") not in ("ok", None) and (s.get("step"), s.get("result")) not in QUIET_RESULTS:
                row["reasons"][f"{s['step']}:{s['result']}"] += 1
            seen.add(h)
        own = e.get("host")
        if own:
            seen.add(own)
            row = hosts[own]
            row["venues"].add(e.get("venue"))
            row["last"] = max(row["last"], e["t"])
        for h in seen:
            hosts[h]["imports"] += 1
            if e.get("outcome") in PROBLEM_OUTCOMES:
                hosts[h]["problem_imports"] += 1
    bad = [(h, r) for h, r in hosts.items() if r["reasons"] or r["problem_imports"]]
    bad.sort(key=lambda hr: (-hr[1]["problem_imports"], -sum(hr[1]["reasons"].values())))
    out += ["", "Problem sites (restaurants' own sites and menu pages that failed to read or left a venue without a full menu)"]
    for h, r in bad[:20]:
        platform = r["platform"].most_common(1)[0][0] if r["platform"] else "?"
        why = ", ".join(f"{k} x{n}" for k, n in r["reasons"].most_common(3)) or "no fetch error, but no full menu"
        out.append(f"  {h}  [{platform}]  {r['problem_imports']}/{r['imports']} imports ended badly  ({why})  last {r['last'][:10]}")
    if not bad:
        out.append("  (none)")

    platforms = Counter()
    for h, r in bad:
        if r["platform"]:
            platforms[r["platform"].most_common(1)[0][0]] += 1
    if platforms:
        out += ["", "Platforms behind the problem sites: " + ", ".join(f"{k} {n}" for k, n in platforms.most_common())]

    blocked = blocked_sites(entries)
    out += ["", f"Sites that answered with a bot check ({len(blocked)}; `menu_log.py blocked` prints them as JSON lines)"]
    for r in blocked:
        out.append(f"  {r['host']}  {r['kind']}  {', '.join(v or '?' for v in r['venues'])}  {r['imports']} import(s)  "
                   f"last {r['last']}  ended {r['outcome']}  {r['url'] or ''}")
    if not blocked:
        out.append("  (none)")

    third = third_party_after_block(entries)
    out += ["", f"Own site blocked, prices from elsewhere ({len(third)}; `menu_log.py blocked-source` prints them as JSON lines; "
                "fit = the markup factor that best explains the prices, a pattern to watch, not a finding)"]
    for r in third:
        out.append(f"  {r['venue']}  {r['host']}  {r['t']}  {r['outcome']}  via {r['source'] or '-'}  fit {r['fit'] or 'none'}")
    if not third:
        out.append("  (none)")

    unresolved, fixed, off_map = classify_unresolved(entries, on_map)
    out += ["", f"Venues on the map still without a real menu ({len(unresolved)})"]
    for e in unresolved:
        issue = f"issue #{e['issue']}" if e.get("issue") else "no issue"
        out.append(f"  {e['venue']}  {e.get('host') or 'no website'}  {e['outcome']}  {e['t'][:10]}  {issue}")
    if not unresolved:
        out.append("  (none)")
    if fixed or off_map:
        out.append(f"  Left out: {len(fixed)} fixed by hand (saved prices differ from the importer's), "
                   f"{len(off_map)} not on the map (found but never approved).")
        if fixed:
            out.append("  Fixed by hand: " + ", ".join(e["venue"] for e in fixed))
        if off_map:
            out.append("  Not on the map: " + ", ".join(e["venue"] for e in off_map))

    replies = [e for e in entries if e.get("reply") and e.get("outcome") == "menu_read"]
    if replies:
        out += ["", f"Menus someone had to paste in ({len(replies)}); each is a case the importer could not do alone"]
        for e in replies[-recent:]:
            out.append(f"  {e['venue']}  {e.get('host') or 'no website'}  {e['t'][:10]}")

    out += ["", f"Recent imports (newest first, {recent} shown)"]
    for e in entries[::-1][:recent]:
        src = f"{e['workflow']} run {e['run']}" if e.get("run") else e["workflow"]
        out.append(f"  {e['t'][:16].replace('T', ' ')}  {e['venue']}  {e['outcome']}  via {e.get('source') or '-'}  [{src}]")
    return "\n".join(out)


def main():
    command = sys.argv[1] if len(sys.argv) > 1 else "report"
    if command == "publish":
        publish()
    elif command == "report":
        recent = int(sys.argv[sys.argv.index("--recent") + 1]) if "--recent" in sys.argv else 15
        entries = load_entries()
        if "--days" in sys.argv:
            entries = within_days(entries, int(sys.argv[sys.argv.index("--days") + 1]))
        print(report(entries, recent))
    elif command == "placeholders":
        summary = placeholder_summary(load_entries(), load_map_venues())
        for g in summary["groups"]:
            print(json.dumps({"field": g["field"], "cause": g["cause"], "venues": g["venues"]}, ensure_ascii=False))
    elif command == "blocked":
        for row in blocked_sites(load_entries()):
            print(json.dumps(row, ensure_ascii=False))
    elif command == "blocked-source":
        for row in third_party_after_block(load_entries()):
            print(json.dumps(row, ensure_ascii=False))
    elif command == "export":
        for e in load_entries():
            print(json.dumps(e, ensure_ascii=False))
    else:
        sys.exit("usage: menu_log.py [report [--recent N] | blocked | blocked-source | placeholders | export | publish]")


if __name__ == "__main__":
    main()
