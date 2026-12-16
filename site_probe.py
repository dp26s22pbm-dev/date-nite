"""Site Probe: print what a GitHub runner gets from a restaurant's site, plain request and headless browser, with the
importer's own link, picture and price counting. Uses no API keys and changes nothing. For diagnosing a site the menu
log shows as failing when this session's network cannot reach it.

    python site_probe.py URL [URL ...]
    python site_probe.py --walk SITE "Town, ST"   # the importer's site walk, Gemini reads stubbed out
"""
import re
import sys
import urllib.parse
import urllib.request

import os

# The importer builds its Gemini client on import; the probe never calls it
os.environ.setdefault("GEMINI_API_KEY", "unused-by-probe")
import add_venue_from_issue as imp  # noqa: E402

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"


def counts(text):
    return {name: len(r.findall(text)) for name, r in (("dollar", imp.PRICE_RE), ("bare", imp.BARE_PRICE_RE),
                                                       ("tab", imp.TAB_PRICE_RE), ("line", imp.LINE_PRICE_RE))}


def show_links(html, base):
    hosts = {imp._host(base)}
    print("  menu links:", imp.menu_links_from_page(html, base, hosts)[:15])
    print("  menu pictures:", imp.menu_images_from_page(html, base))
    hrefs = re.findall(r"""(?i)\b(?:href|src|data-src)\s*=\s*["']([^"']+)["']""", html)
    files = [h for h in hrefs if re.search(r"(?i)\.(pdf|jpe?g|png|webp)\b", h)]
    print("  pdf/image refs:", list(dict.fromkeys(files))[:25])
    anchors = re.findall(r"""(?is)<a\b[^>]*href\s*=\s*["']([^"']+)["'][^>]*>(.*?)</a>""", html)
    orders = [(h, re.sub(r"<[^>]+>|\s+", " ", t).strip()[:40]) for h, t in anchors
              if re.search(r"(?i)order|square\.site|toast|clover|menu", h + " " + t)]
    print("  order/menu anchors:", list(dict.fromkeys(orders))[:25])
    print("  iframes:", re.findall(r"""(?i)<iframe[^>]+src\s*=\s*["']([^"']+)""", html)[:10])


def plain(url):
    print(f"\n##### PLAIN {url}")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with imp._opener.open(req, timeout=20) as resp:
            body = resp.read(3000000).decode("utf-8", "ignore")
            print("  status", resp.status, "final", resp.geturl())
            print("  headers", {k: v for k, v in resp.headers.items() if k.lower() in
                                ("server", "content-type", "content-length", "location", "x-powered-by", "set-cookie", "refresh")})
    except urllib.error.HTTPError as e:
        body = e.read(50000).decode("utf-8", "ignore")
        print("  HTTP error", e.code, dict(e.headers))
    except Exception as e:
        print("  failed:", repr(e))
        return
    text = imp.html_to_text(body)
    print(f"  html {len(body)} chars, text {len(text)} chars, counts {counts(text)}")
    print("  RAW HTML HEAD:", body[:1500].replace("\n", " "))
    print("  TEXT:", text[:1500])
    show_links(body, url)


def browser(url):
    print(f"\n##### BROWSER {url}")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        b = pw.chromium.launch(args=["--no-sandbox"])
        try:
            page = b.new_page(user_agent=UA)
            def _seen(r):
                try:
                    if r.request.resource_type in ("xhr", "fetch") and "api.chowbus.com" in r.url:
                        body = r.text() if "json" in (r.headers.get("content-type") or "") else ""
                        print(f"  XHR {r.status} {r.url[:160]} len={len(body)} ramen={'amen' in body} price={'price' in body.lower()}")
                except Exception as e:
                    print("  XHR err", repr(e)[:100])
            page.on("response", _seen)
            resp = page.goto(url, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(5000)
            imp._scroll_page(page)
            if "chowbus.com" in url:
                h = page.content()
                nd = re.search(r'(?s)<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', h)
                print("  NEXT_DATA", len(nd.group(1)) if nd else None, "amen", h.count("amen"), "Karaage/Kara", h.count("Kara"), "price_cents-ish", len(re.findall(r'"price"', h)))
                if nd:
                    d = nd.group(1)
                    for kw in ("Tonkotsu", "Hakata", "Kara-Age", "Spinach Goma"):
                        i = d.find(kw)
                        print("  NEXT", kw, i, d[max(0, i-150):i+250].replace("\n", " ") if i >= 0 else "")
                try:
                    imp._plain_menu_tab_texts(page, url)
                except Exception as e:
                    print("  chowbus tab err", repr(e)[:200])
                for sel in ("Small Plate", "Ramen"):
                    try:
                        loc = page.get_by_text(re.compile(r"^\\s*" + sel + r"\\b"))
                        print("  matches", sel, loc.count(), [ (loc.nth(i).evaluate("e=>e.tagName+'.'+e.className+' vis='+(e.checkVisibility?e.checkVisibility():'?')")) for i in range(min(loc.count(),4))])
                        for i in range(min(loc.count(), 4)):
                            try:
                                loc.nth(i).click(timeout=2000); break
                            except Exception:
                                pass
                        page.wait_for_timeout(2500)
                        print("  clicked", sel, "-> text now", len(page.inner_text("body")), "prices", len(imp.PRICE_RE.findall(page.inner_text("body"))))
                    except Exception as e:
                        print("  click", sel, "failed", repr(e)[:150])
            if "chowbus.com" in url:
                info = page.evaluate("""() => {
                  const out = [];
                  const txt = e => (e.innerText||'').replace(/\\s+/g,' ').slice(0,60);
                  out.push('viewport ' + innerWidth + 'x' + innerHeight + ' scrollH ' + document.documentElement.scrollHeight);
                  document.querySelectorAll('*').forEach(e => { if (e.scrollHeight > e.clientHeight + 50 && ['auto','scroll'].includes(getComputedStyle(e).overflowY)) out.push('SCROLLER ' + e.tagName + '.' + (e.className||'').toString().slice(0,60) + ' ' + e.clientHeight + '/' + e.scrollHeight + ' :: ' + txt(e)); });
                  document.querySelectorAll('[class*=Desktop_],[class*=Mobile_]').forEach((e,i) => { if (i < 25) out.push('CLS ' + (e.className||'').toString().slice(0,90) + ' :: ' + txt(e)); });
                  const imgs = document.querySelectorAll('img'); out.push('imgs ' + imgs.length);
                  return out;
                }""")
                for line in info[:60]:
                    print("  DOM2", line)
            print("  status", resp.status if resp else None, "final", page.url)
            html = page.content()
            text = page.inner_text("body")
            print(f"  html {len(html)} chars, text {len(text)} chars, counts {counts(text)}")
            print("  bare/line matches:", imp.BARE_PRICE_RE.findall(text)[:40], imp.LINE_PRICE_RE.findall(text)[:40])
            print("  TEXT:", text[:6000].replace("\n", " | "))
            show_links(html, page.url)
            info = page.evaluate("""() => {
              const out = [];
              document.querySelectorAll('[inert]').forEach(e => out.push('INERT ' + e.tagName + ' ' + (e.className||'').toString().slice(0,80) + ' :: ' + (e.innerText||'').slice(0,80).replace(/\\n/g,' | ')));
              document.querySelectorAll('[aria-hidden=true],dialog,[role=dialog],[aria-modal=true]').forEach(e => out.push('HIDDEN/DIALOG ' + e.tagName + ' ' + (e.className||'').toString().slice(0,80) + ' :: ' + (e.innerText||'').slice(0,80).replace(/\\n/g,' | ')));
              document.querySelectorAll('[class*=menuNamePrimary]').forEach(e => { let a = e, chain=[]; for (let i=0;i<5&&a;i++){ chain.push(a.tagName+'.'+(a.className||'').toString().split(' ')[0]+(a.hasAttribute('inert')?'[inert]':'')+'@'+Math.round(a.getBoundingClientRect().width)); a=a.parentElement;} out.push('NAME ' + e.innerText + ' :: ' + chain.join(' < ')); });
              return out;
            }""")
            for line in info[:40]:
                print("  DOM", line)
            for i, frame in enumerate(page.frames[1:]):
                try:
                    ft = frame.inner_text("body")
                except Exception:
                    ft = ""
                print(f"  frame {i} {frame.url[:150]} text {len(ft)} counts {counts(ft)}: {ft[:400]!r}")
        except Exception as e:
            print("  failed:", repr(e))
        finally:
            b.close()




def walk(site, where):
    """Run the importer's own site walk (pricing_from_website_menu) with every Gemini read replaced by a stand-in that
    prints the page and its price count, so the path the walk takes can be seen with no API key."""
    import menu_log

    def fake_text(text, require_main=True, where="pasted_text", url=None, partials=None, min_prices=6):
        n = imp.price_count(text or "")
        if n < min_prices:
            menu_log.step(where, "too_few_prices", url=url, n=n, chars=len(text or ""))
            return None
        print(f"  WOULD READ with Gemini: {url} ({where}, {n} prices, {len(text)} chars)")
        if where == "page_browser":
            print("  TEXT SENT:", text[text.find("=== Online Menu"):][:5000].replace("\n", " | "))
        return {"apps": [], "casualMains": [1.0], "premiumMains": [], "drinks": [], "desserts": []}

    imp.pricing_from_menu_text = fake_text
    imp.fetch_pdf_pricing = lambda url, mime="application/pdf": print(f"  WOULD READ picture/PDF: {url}")
    imp.pricing_from_page_screenshot = lambda url, *a, **k: print(f"  WOULD READ screenshot: {url}")
    imp.merge_sibling_pages = lambda pricing, *a, **k: (pricing, None)
    imp.merge_drinks_page = lambda pricing, *a, **k: pricing
    print(f"\n##### WALK {site} ({where})")
    menu_log.start(venue="site probe", website=site)
    pricing, url = imp.pricing_from_website_menu(site, where)
    print("  result:", url, pricing)
    for s in menu_log.current_steps() or []:
        print("  step", s)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--walk"]:
        walk(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "")
    else:
        for u in sys.argv[1:]:
            plain(u)
            browser(u)
