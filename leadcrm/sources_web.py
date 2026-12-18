"""Web-search source DuckDuckGo, no key, no login
"""
import random
import re
import time
from html.parser import HTMLParser
from urllib.parse import parse_qs, unquote, urlparse

import requests



from .countries import normalize_phone

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"}
DDG_URL = "https://html.duckduckgo.com/html/"
SKIP_DOMAINS = ("facebook.com", "instagram.com", "linkedin.com",
                "youtube.com", "twitter.com", "x.com", "tiktok.com",
                "google.com", "wikipedia.org", "duckduckgo.com",
                "justdial.com", "sulekha.com")




PHONE_CANDIDATE_RE = re.compile(r"\+?[\d][\d\s\-]{8,16}\d")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
TAG_RE = re.compile(r"<[^>]+>")


class _ResultLinks(HTMLParser):
    """Collect (url, title) from DuckDuckGo html result links."""

    def __init__(self):
        super().__init__()
        self.links = []
        self._href = None
        self._text = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            d = dict(attrs)
            if "result__a" in (d.get("class") or "") and d.get("href"):
                self._href = d["href"]
                self._text = []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            title = "".join(self._text).strip()
            if title:
                self.links.append((self._href, title))
            self._href = None
            self._text = []




def clean_ddg_url(href):
    """Unwrap DuckDuckGo's redirect links to the real destination."""
    if "uddg=" in href:
        q = parse_qs(urlparse(href).query)
        if q.get("uddg"):
            return unquote(q["uddg"][0])
    return href


def _domain(url):
    try:
        host = urlparse(url).netloc.lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


def search_web(query_text, limit):
    """DuckDuckGo html search -> [(url, title)] of business sites."""
    r = requests.get(DDG_URL, params={"q": query_text},
                     headers=UA, timeout=30)
    r.raise_for_status()
    parser = _ResultLinks()
    parser.feed(r.text)
    out = []
    for href, title in parser.links:
        url = clean_ddg_url(href)
        if not url.startswith("http"):
            continue
        domain = _domain(url)
        if any(domain == d or domain.endswith("." + d)
               for d in SKIP_DOMAINS):
            continue
        out.append((url, title))
        if len(out) >= limit:
            break
    return out


def clean_title(raw):
    """'<title>City Pharmacy | Home</title>' -> 'City Pharmacy'."""
    text = TAG_RE.sub("", raw or "").strip()
    for sep in (" | ", " - ", " – ", " — ", " :: "):
        if sep in text:
            text = text.split(sep)[0].strip()
    return text


def extract_site(url, code="BD"):
    """Fetch one business website -> {name, phone, email} or None.

    None means the page had no BD phone number (useless for WhatsApp
    outreach) or could not be read at all.
    """
    r = requests.get(url, headers=UA, timeout=12)
    r.raise_for_status()
    html = r.text
    if len(html) < 100:
        return None
    phone = phone_raw = None
    for cand in PHONE_CANDIDATE_RE.findall(html):
        n = normalize_phone(cand, code)
        if n:
            phone, phone_raw = n, cand.strip()
            break
    if not phone:
        return None
    m = TITLE_RE.search(html)
    name = clean_title(m.group(1)) if m else ""
    if not name or name.lower() in ("home", "welcome", "index"):
        name = _domain(url)
    emails = [e for e in EMAIL_RE.findall(html)
              if not e.lower().endswith(("@example.com", "@example.org"))]
    return {"name": name, "phone_raw": phone_raw, "phone": phone,
            "email": emails[0] if emails else ""}


def scrape_web(query, city, max_results, stop_event, on_lead, log, area="", code="BD"):
    """Driver: same callback shape as scrape_maps. Returns (found, saved)."""
    q = f"{query} in {area}, {city}" if area else f"{query} in {city}"
    try:
        links = search_web(q, max(10, int(max_results or 100) * 3))
    except Exception as e:
        log(f"Web: search is not answering right now ({e}) — skipping")
        return 0, 0
    found = saved = 0
    seen_phones = set()
    no_phone_skips = 0
    for url, _title in links:
        if stop_event.is_set() or found >= int(max_results or 100):
            break
        try:
            try:
                site = extract_site(url, code)
            except TypeError:
                site = extract_site(url)
        except Exception:
            continue
        if not site:
            no_phone_skips += 1
            if no_phone_skips <= 3:
                log(f"skip: {_domain(url)} (no phone number on the site)")
            continue
        if site["phone"] in seen_phones:
            continue
        seen_phones.add(site["phone"])
        d = {"business_name": site["name"], "phone_raw": site["phone_raw"],
             "phone": site["phone"], "email": site["email"],
             "website": url, "address": "", "category": query,
             "rating": None, "review_count": 0, "city": city,
             "source": "web-search"}
        found += 1
        is_new = on_lead(d)
        if is_new:
            saved += 1
        log(f"#{found} {d['business_name']} — "
            f"{'saved' if is_new else 'already known'}")
        time.sleep(random.uniform(1.0, 2.0))
    return found, saved
