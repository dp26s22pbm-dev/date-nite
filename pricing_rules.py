"""Pricing rules shared by the importer (add_venue_from_issue.py), the city and cell searches (add_city.py) and, in
spirit, the map page (index.html, tacoAtATime). Keep PER_TACO_MAX and PER_TACO_APP_RULE_MAX in step with the same numbers in index.html."""
import re
from decimal import Decimal, ROUND_HALF_UP

# A Mexican or taco place whose casual main is at or under this price is selling tacos one at a time, so the map counts
# two of them as the Casual order. Taco places that list the appetizer above the casual main are covered as well, but
# only up to PER_TACO_APP_RULE_MAX: above that the casual main is a plate of several tacos (Oh-Mar Fresh Seafood sells 3
# tacos for $16.78 to $20.78 and prices its appetizer higher), so doubling it overstates the total.
PER_TACO_MAX = 7.0
PER_TACO_APP_RULE_MAX = 10.0
_TACO_PLACE = re.compile(r"taco|taquer|mexican", re.I)

# A menu whose steak and seafood tier tops out below this is a counter-service menu (burgers, bowls, wraps), not a date spot.
COUNTER_MENU_PREMIUM_MAX = 14.0

# Stand-in drink and dessert for a per-taco menu (casual main at or under PER_TACO_MAX) that prints neither. A full-service
# $8 drink and $8 dessert cost more than the taco order itself and roughly doubled the total for Gorditas Liselena (issue 633).
CHEAP_STAND_IN_DRINK = 3.50
CHEAP_STAND_IN_DESSERT = 4.50

# The stand-in drink as a share of the casual main. It was 0.5 until Nov 30; the 24 menus in the menu log that priced at
# least two drinks next to their own casual mains had a median ratio of 0.71 (mean 0.84), so 0.5 ran each total about $5 low.
DRINK_STAND_IN_RATIO = 0.7

PRICE_FIELDS = ("app", "casualMain", "premiumMain", "drink", "dessert")

def whole_dollar(price):
    """A price rounded to the nearest whole dollar, halves up ($14.50 is $15), as a float like the saved prices. Every
    saved price goes through this, so a line on the map is always the unit price shown times the count ($15 drink, two
    drinks $30). Mirrors `whole` in index.html. A price under 50 cents is kept as it is rather than saved as $0."""
    value = Decimal(str(price))
    rounded = value.quantize(Decimal(1), rounding=ROUND_HALF_UP)
    return float(rounded if rounded > 0 else value)

def whole_dollar_prices(prices):
    """A copy of a {field: price} dict with each of the five price fields rounded by whole_dollar."""
    return {k: (whole_dollar(v) if k in PRICE_FIELDS and v is not None else v) for k, v in prices.items()}

def stand_in_prices(casual):
    """Numbers saved for a category the menu did not price, from the price of one casual main: premium main, appetizer,
    drink, dessert. The one place these are set; the importer, the menu-reply review and menu_prices.py all use it."""
    cheap = casual <= PER_TACO_MAX
    return {
        "premiumMain": whole_dollar(casual * 1.6),
        "app": whole_dollar(casual * 0.55),
        "drink": whole_dollar(CHEAP_STAND_IN_DRINK) if cheap else max(8.00, whole_dollar(casual * DRINK_STAND_IN_RATIO)),
        "dessert": whole_dollar(CHEAP_STAND_IN_DESSERT) if cheap else 8.00,
    }

def premium_overlaps_casual(pricing):
    """True when the premium list is mostly the same dishes as the casual list and its median sits within 25% of the
    casual median. A menu that tops out at the casual price (Gorditas Liselena, issue 633: every item $3.25 to $4.75)
    has no premium tier, and the "top 25% of entrees" fallback in the prompts fills it with casual items. Prices are
    compared as a multiset, so a premium price counts as shared only while the casual list still has one to match."""
    casual = list((pricing or {}).get("casualMains") or [])
    premium = list((pricing or {}).get("premiumMains") or [])
    if not casual or not premium:
        return False
    if _median(premium) >= _median(casual) * 1.25:
        return False
    pool, shared = list(casual), 0
    for price in premium:
        if price in pool:
            pool.remove(price)
            shared += 1
    return shared * 2 >= len(premium)

def is_taco_place(name, category):
    return bool(_TACO_PLACE.search(f"{name} {category}"))

def per_taco_prices(app, casual):
    return casual <= PER_TACO_MAX or (app > casual and casual <= PER_TACO_APP_RULE_MAX)

def taco_at_a_time(venue):
    """True when the venue's Casual price is for one taco, so two tacos make the order (mirrors tacoAtATime in index.html)."""
    return bool(venue.get("isTaco")) and per_taco_prices(venue.get("app") or 0, venue.get("casualMain") or 0)

def casual_count(venue):
    """How many casual mains the standard order for two holds."""
    return 2 if taco_at_a_time(venue) else 1

def looks_like_counter_menu(venue):
    """True when the saved prices look like a counter-service menu: even the premium tier is cheap. A taco place is left
    alone, since its prices are per taco."""
    return not taco_at_a_time(venue) and venue["premiumMain"] < COUNTER_MENU_PREMIUM_MAX

def menu_prices_implausibly_low(pricing, name="", category=""):
    """True when menu prices read from a restaurant's own site are so low that even the premium tier would trip the
    counter-service check (looks_like_counter_menu). That usually means the page is unedited website-template filler
    (Gray's Mill Estate's Wix page lists a $1.50 cocktail and an $8 steak) or a kids/lunch section was read, so the
    importer tries its other sources before settling for it. Taco places are exempt: their prices are per taco.
    pricing is the importer's category lists (apps, casualMains, premiumMains, drinks, desserts)."""
    casual = sorted(pricing.get("casualMains") or [])
    if not casual or is_taco_place(name, category):
        return False
    prem = sorted(pricing.get("premiumMains") or [])
    # The importer fills a missing premium tier with 1.6 times the casual main; judge the number it would save
    premium = _median(prem) if prem else _median(casual) * 1.6
    return premium < COUNTER_MENU_PREMIUM_MAX

def apps_look_misfiled(pricing):
    """True when the appetizers read from a menu cost more than its casual mains (medians, with the same 10% leeway
    as the importer's "costs more than the casual main" warning). Starters do not outprice the main course, so the
    list is almost always entrees filed in the wrong category: a shrimp cocktail, salad and soup at $20 each on a menu
    whose mains run $17 (Tequila Azteca, issue 615). Menus that sell tacos one at a time are left alone, because a
    shared appetizer does cost more than one taco there (the same cutoff as per_taco_prices)."""
    apps = sorted(pricing.get("apps") or [])
    casual = sorted(pricing.get("casualMains") or [])
    if not apps or not casual:
        return False
    return _median(casual) > PER_TACO_APP_RULE_MAX and _median(apps) > _median(casual) * 1.1

def _median(values):
    mid = len(values) // 2
    return values[mid] if len(values) % 2 else (values[mid - 1] + values[mid]) / 2

# Prices read from a delivery-style menu (Yelp's menu page for Senor Jalalpeno, Nov 28) can all carry one flat markup: every
# one of that venue's 54 prices divided by 1.4 gave a menu-style price (8.99, 14.99, 18.99) while the prices as read did not.
# This only measures it, for the menu log; nothing is rescaled or rejected on it.
MARKUP_FACTORS = (1.4,)
# Seoul Bites (Nov 30): own site walled, Yelp prices where about half divided evenly by 1.3 and half did not, so no factor
# reached MARKUP_SHARE. markup_fit reports the best factor in this range at any share, for the log and the report only.
MARKUP_FIT_FACTORS = tuple(round(1.2 + 0.05 * i, 2) for i in range(7))  # 1.2 .. 1.5
MARKUP_FIT_MIN_SHARE = 0.3
MARKUP_MIN_PRICES = 10
MARKUP_SHARE = 0.8
_MENU_ENDINGS = {0, 49, 50, 95, 99}

def _menu_style(x):
    return round(x * 100) % 100 in _MENU_ENDINGS

def markup_suspect(pricing, factors=MARKUP_FACTORS):
    """(factor, share) when at least MARKUP_SHARE of the prices in the category lists look like menu prices only after
    dividing by one of factors, and fewer than half do as read; else None. Pure measurement for the menu log."""
    vals = [x for k in (pricing or {}) for x in (pricing[k] or []) if isinstance(x, (int, float)) and x > 0]
    if len(vals) < MARKUP_MIN_PRICES:
        return None
    if sum(_menu_style(x) for x in vals) / len(vals) >= 0.5:
        return None
    for f in factors:
        share = sum(abs(x / f * 100 - round(x / f * 100)) < 0.7 and _menu_style(x / f) for x in vals) / len(vals)
        if share >= MARKUP_SHARE:
            return f, round(share, 2)
    return None


def markup_fit(pricing, factors=MARKUP_FIT_FACTORS):
    """(factor, share) for the factor in `factors` that turns the most prices into menu-style prices, even when no factor
    reaches MARKUP_SHARE; None with fewer than MARKUP_MIN_PRICES prices or a best share under MARKUP_FIT_MIN_SHARE.
    Pure measurement for the menu log and report; nothing is rescaled or rejected on it."""
    vals = [x for k in (pricing or {}) for x in (pricing[k] or []) if isinstance(x, (int, float)) and x > 0]
    if len(vals) < MARKUP_MIN_PRICES:
        return None
    best = None
    for f in factors:
        share = sum(abs(x / f * 100 - round(x / f * 100)) < 0.7 and _menu_style(x / f) for x in vals) / len(vals)
        if best is None or share > best[1]:
            best = (f, round(share, 2))
    return best if best and best[1] >= MARKUP_FIT_MIN_SHARE else None


# Signs that a menu is priced in another currency (a chain's shared menu page for its Canadian stores, say). Only explicit
# markers count: a bare "$" is read as US dollars, as it always was.
FOREIGN_CURRENCY = (("CAD", re.compile(r"\bCAD\b|\bCDN\s?\$|\bC\$\s?\d|\bCA\$|canadian dollars?", re.I)),
                    ("MXN", re.compile(r"\bMXN\b|pesos mexicanos", re.I)),
                    ("EUR", re.compile(r"€\s?\d|\d\s?€")),
                    ("GBP", re.compile(r"£\s?\d")))


def foreign_currency(text):
    """The currency code when menu text marks its prices in a currency other than US dollars at least twice, else None.
    Twice, so one "we also take CAD" line or a single euro sign in a wine note does not count."""
    for code, pattern in FOREIGN_CURRENCY:
        if len(pattern.findall(text or "")) >= 2:
            return code
    return None
