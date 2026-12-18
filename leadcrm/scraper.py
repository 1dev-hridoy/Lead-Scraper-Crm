"""Google Maps scraper — written from scratch for this app (Playwright).


NOTE: scraping Google Maps is against Google's Terms of Service
(3.2.3(a) — no scraping/exporting Maps content). This is the same
trade-off as any Maps scraper; the official alternative is the Places
API. Only public business listings are collected — never personal
profiles. Keep volumes modest and human-paced (the delays below).
"""
import random
import re
import time
from urllib.parse import quote_plus

from .countries import country, normalize_phone
from .phones import normalize_bd_phone

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")





#    gets the first card's rating.
SEL = {
    "name": ["h1.DUwDvf", "h1"],
    "website": ['a[data-item-id="authority"] div.Io6YTe', 'a[data-item-id="authority"]'],
    "address": ['button[data-item-id="address"] div.Io6YTe',
                'button[data-item-id="address"]'],
    "category": ['div[role="main"] button.DkEaL', "button.DkEaL"],
    "rating": ['div[role="main"] span.MW4etd', "span.MW4etd"],
    "reviews": ['div[role="main"] span.UY7F9', "span.UY7F9"],
    "hours": ['button[data-item-id="hours"] div.Io6YTe',
              'button[data-item-id="hours"]'],
}


def lat_lon_from_href(href):
    m = re.search(r"!3d(-?[\d.]+)!4d(-?[\d.]+)", href or "")
    if not m:
        m = re.search(r"@(-?[\d.]+),(-?[\d.]+)", href or "")
    return (float(m.group(1)), float(m.group(2))) if m else (None, None)


def _pane_locator(page):
    """The detail pane: nearest div[role=main] ancestor of the place title.

    A plain `div[role="main"] span...` query is NOT enough — an outer
    div[role=main] wraps the whole left panel (feed + detail), so the
    first match is the feed's first card, not this place. Anchoring on
    the title's own ancestor gets the detail pane itself.
    """
    try:
        return page.locator("h1.DUwDvf").locator(
            "xpath=ancestor::div[@role='main'][1]")
    except Exception:
        return None


def _pane_text(page, selector):
    pane = _pane_locator(page)
    if pane is None:
        return None
    try:
        loc = pane.locator(selector).first
        if loc.count():
            t = (loc.inner_text(timeout=1000) or "").strip()
            if t:
                return t
    except Exception:
        pass
    return None


def _phone(page):
    """The number, from the phone button's data-item-id or a tel: link."""
    try:
        btn = page.query_selector('button[data-item-id^="phone"]')
        if btn:
            item = btn.get_attribute("data-item-id") or ""
            if "tel:" in item:
                return item.split("tel:", 1)[1]
    except Exception:
        pass
    try:
        link = page.query_selector('a[href^="tel:"]')
        if link:
            href = link.get_attribute("href") or ""
            if href.startswith("tel:"):
                return href[4:]
    except Exception:
        pass
    return _text(page, ['button[data-item-id^="phone"] div.Io6YTe',
                        'button[data-item-id^="phone"]'])


def _text(page, selectors):
    for sel in selectors:
        try:
            el = page.query_selector(sel)
            if el:
                t = (el.inner_text() or "").strip()
                if t:
                    return t
        except Exception:
            continue
    return ""


def _num(text):
    m = re.search(r"[\d.]+", (text or "").replace(",", ""))
    return float(m.group(0)) if m else None


def extract_detail(page, code="BD", href=""):
    """Read the open detail pane into a lead dict (empty strings when missing)."""
    name = _text(page, SEL["name"])
    phone = _phone(page)
    website = _text(page, SEL["website"])
    address = _text(page, SEL["address"])
    category = _pane_text(page, "button.DkEaL") or _text(page, SEL["category"])
    rating = _num(_pane_text(page, "span.MW4etd") or _text(page, SEL["rating"]))
    reviews_txt = (_pane_text(page, "span.UY7F9")
                   or _text(page, SEL["reviews"])).strip("()")
    reviews = int(_num(reviews_txt) or 0)
    return {
        "business_name": name,
        "phone_raw": phone,
        "phone": normalize_phone(phone, code),
        "website": website,
        "address": address,
        "category": category,
        "rating": rating,
        "review_count": reviews,
        "hours": _text(page, SEL["hours"]),
        "latitude": lat_lon_from_href(href or getattr(page, "url", ""))[0],
        "longitude": lat_lon_from_href(href or getattr(page, "url", ""))[1],
        "country": code,
    }


def _go_back(page):
    """Return from the detail pane to the results list (best effort)."""
    for sel in ['button[aria-label="Back"]', 'button:has-text("Back")']:
        try:
            page.click(sel, timeout=2000)
            page.wait_for_timeout(800)
            return
        except Exception:
            continue


def scrape_maps(query, city, max_results, stop_event, on_lead, log, area="", code="BD"):
    """Yield-free driver: calls on_lead(dict) for each new business found.

    Returns (found, saved) counts. Raises on a fatal browser/page failure
    so the job runner can mark the job 'error' with the message.
    `area` narrows the search ("pharmacy in Gulshan, Dhaka").
    """
    from playwright.sync_api import sync_playwright

    parts = [query]
    if area:
        parts.append(area)
    if city:
        parts.append(city)
    parts.append(country(code)["name"])
    search = " in ".join(parts)
    url = "https://www.google.com/maps/search/" + quote_plus(search) + "?hl=en"
    found = saved = 0
    seen_cards = set()
    no_new_rounds = 0

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
        try:
            ctx = browser.new_context(
                user_agent=UA, locale="en-US",
                viewport={"width": 1280, "height": 900})




            ctx.add_cookies([{"name": "CONSENT", "value": "YES+1",
                              "domain": ".google.com", "path": "/"}])
            page = ctx.new_page()
            log(f"Opening {url}")
            page.goto(url, timeout=60000)
            page.wait_for_timeout(3500)




            # the IP's language (Finnish here), so try several languages.
            consent_texts = ["Accept all", "Hyväksy kaikki",
                             "Alle akzeptieren", "Tout accepter",
                             "Aceptar todo", "Accetta tutto",
                             "Reject all", "Hylkää kaikki"]
            for _ in range(3):
                if "consent.google.com" not in page.url:
                    break
                clicked = False
                for text in consent_texts:
                    try:
                        page.click(f'button:has-text("{text}")', timeout=1500)
                        log(f"Dismissed consent page ({text})")
                        clicked = True
                        break
                    except Exception:
                        continue
                if not clicked:


                    
                    # Last button on the consent form is "Accept all".
                    try:
                        page.click("form button:last-child", timeout=1500)
                        log("Dismissed consent page (form button)")
                        clicked = True
                    except Exception:
                        pass
                page.wait_for_timeout(3000)
                if not clicked:
                    break
            if "consent.google.com" in page.url:
                raise RuntimeError(
                    "Stuck on Google's consent page — could not dismiss it")
            page.wait_for_selector('div[role="feed"]', timeout=30000)
            log("Results feed loaded")




            # pre-fetched list would skip almost everything.
            while not stop_event.is_set() and saved < max_results:
                cards = page.query_selector_all("a.hfpxzc")
                target = None
                for c in cards:
                    href = c.get_attribute("href") or ""
                    if href and href not in seen_cards:
                        target = (c, href)
                        break
                if target is None:
                    no_new_rounds += 1
                    if no_new_rounds >= 3:
                        log("No more results — end of list")
                        break
                    page.evaluate(
                        "document.querySelector('div[role=\"feed\"]')"
                        ".scrollTo(0, document.querySelector('div[role=\"feed\"]')"
                        ".scrollHeight)")
                    page.wait_for_timeout(2500)
                    continue
                no_new_rounds = 0
                card, href = target
                seen_cards.add(href)
                try:
                    card.click(timeout=5000)
                    page.wait_for_timeout(1800)
                    d = extract_detail(page, code, href)
                except Exception as e:
                    log(f"card failed ({e.__class__.__name__}) — skipped")
                    _go_back(page)
                    continue
                if not d["business_name"]:
                    _go_back(page)
                    continue
                found += 1
                d.update({"city": city, "source": "maps-scrape"})
                is_new = on_lead(d)
                if is_new:
                    saved += 1
                log(f"#{found} {d['business_name']} — "
                    f"{'saved' if is_new else 'already known'}")
                _go_back(page)
             
                time.sleep(random.uniform(1.0, 2.5))
        finally:
            browser.close()
    return found, saved


def mock_scrape(query, city, max_results, stop_event, on_lead, log, area="", code="BD"):
    """Demo source: fake leads, same callback shape, for testing the loop
    (start/stop, CRM, WhatsApp queue) without touching Google."""
    names = [
        ("City Pharmacy", "Pharmacy", "12 Green Road"), ("Medi Care", "Pharmacy", "5 Mirpur Road"),
        ("Dhaka Pharma", "Pharmacy", "9 Dhanmondi"), ("Health Plus", "Pharmacy", "21 Uttara"),
        ("Life Line Pharmacy", "Pharmacy", "3 Banani"), ("Square Meds", "Pharmacy", "44 Gulshan"),
        ("Care Point", "Pharmacy", "7 Mohammadpur"), ("Nova Pharmacy", "Pharmacy", "18 Mirpur 10"),
    ]
    found = saved = 0
    i = 0
    while not stop_event.is_set() and saved < max_results:
        name, cat, addr = names[i % len(names)]
        i += 1
        d = {
            "business_name": f"{name} #{(i - 1) // len(names) + 1}" if i > len(names) else name,
            "phone_raw": f"01919{100000 + i}",
            "phone": normalize_bd_phone(f"01919{100000 + i}"),
            "website": "", "address": f"{addr}, {city}", "category": cat,
            "rating": 4.0 + (i % 10) / 10, "review_count": 10 + i,
            "city": city, "source": "demo",
        }
        found += 1
        if on_lead(d):
            saved += 1
        log(f"#{found} {d['business_name']} — saved")
        time.sleep(1.2)
    return found, saved
