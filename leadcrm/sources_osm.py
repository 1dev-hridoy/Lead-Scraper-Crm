"""OpenStreetMap source free, no key, no login.
"""
import re

import requests

from .countries import normalize_phone

UA = {"User-Agent": "lead-scraper-crm/1.0 (business listings; contact: owner)"}
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]
RADIUS_M = 8000

# Niche word -> Overpass tag filter (the `nwr[...]` part, no area part).
NICHE_TAGS = {
    "pharmacy": '["amenity"="pharmacy"]',
    "hospital": '["amenity"~"^(hospital|clinic|doctors)$"]',
    "clinic": '["amenity"~"^(hospital|clinic|doctors)$"]',
    "doctor": '["amenity"~"^(hospital|clinic|doctors)$"]',
    "restaurant": '["amenity"~"^(restaurant|fast_food|cafe)$"]',
    "food": '["amenity"~"^(restaurant|fast_food|cafe)$"]',
    "mobile": '["shop"="mobile_phone"]',
    "phone": '["shop"="mobile_phone"]',
    "electronics": '["shop"="electronics"]',
    "grocery": '["shop"~"^(supermarket|convenience|grocery)$"]',
    "supermarket": '["shop"~"^(supermarket|convenience|grocery)$"]',
    "garage": '["shop"="car_repair"]',
    "car": '["shop"="car_repair"]',
    "salon": '["shop"~"^(hairdresser|beauty)$"]',
    "beauty": '["shop"~"^(hairdresser|beauty)$"]',
    "book": '["shop"="books"]',
    "furniture": '["shop"="furniture"]',
    "jewellery": '["shop"="jewelry"]',
    "jewelry": '["shop"="jewelry"]',
    "optical": '["shop"="optician"]',
    "tailor": '["shop"="tailor"]',
    "bakery": '["shop"="bakery"]',
}


def tag_filter(query):
    """Pick the Overpass tag filter for a search term.

    Returns (filter, category). Unknown niches fall back to matching
    the business name itself.
    """
    q = (query or "").lower()
    for word, filt in NICHE_TAGS.items():
        if word in q:
            return filt, word
    first = query.strip().split()[0] if query and query.strip() else "."
    return f'["name"~"{re.escape(first)}",i]', query.strip()


def geocode(place):
    """'Gulshan, Dhaka' -> (lat, lon) via Nominatim. None on failure."""
    try:
        r = requests.get(NOMINATIM_URL,
                         params={"q": place, "format": "json", "limit": 1},
                         headers=UA, timeout=20)
        r.raise_for_status()
        rows = r.json()
        if rows:
            return float(rows[0]["lat"]), float(rows[0]["lon"])
    except Exception:  # noqa: BLE001 — geocode failure just skips the source
        return None
    return None


def fetch_overpass(query_text):
    """Run one Overpass query, trying each mirror in turn."""
    last_err = None
    for base in OVERPASS_URLS:
        try:
            r = requests.get(base, params={"data": query_text},
                             headers=UA, timeout=45)
            r.raise_for_status()
            return r.json().get("elements", [])
        except Exception as e:  # noqa: BLE001 — try the next mirror
            last_err = e
    raise RuntimeError(
        f"Overpass unreachable (tried {len(OVERPASS_URLS)} servers): {last_err}")


def elements_to_leads(elements, city, category, code="BD"):
    """Overpass elements -> lead dicts (same shape as the Maps scraper)."""
    leads = []
    for el in elements or []:
        tags = el.get("tags") or {}
        name = (tags.get("name") or "").strip()
        if not name:
            continue
        phone_raw = tags.get("phone") or tags.get("contact:phone") or ""
        phone = None
        if phone_raw:
            phone = normalize_phone(phone_raw.split(";")[0].strip(), code)
        website = tags.get("website") or tags.get("contact:website") or ""
        addr_parts = [tags.get("addr:housenumber"), tags.get("addr:street"),
                      tags.get("addr:suburb"), tags.get("addr:city")]
        leads.append({
            "business_name": name, "phone_raw": phone_raw, "phone": phone,
            "website": website,
            "address": ", ".join(p for p in addr_parts if p),
            "category": category, "rating": None, "review_count": 0,
            "city": city, "source": "osm", "country": code,
            "latitude": el.get("lat") or (el.get("center") or {}).get("lat"),
            "longitude": el.get("lon") or (el.get("center") or {}).get("lon"),
            "hours": tags.get("opening_hours") or "",
            "email": tags.get("email") or tags.get("contact:email") or "",
            "social_links": tags.get("contact:facebook") or "",
        })
    return leads


def scrape_osm(query, city, max_results, stop_event, on_lead, log, area="", code="BD"):
    """Driver: same callback shape as scrape_maps. Returns (found, saved)."""
    place = f"{area}, {city}" if area else city
    centre = geocode(place)
    if not centre:
        log(f"OSM: could not find '{place}' on the map — skipping")
        return 0, 0
    lat, lon = centre
    filt, category = tag_filter(query)
    limit = max(1, min(int(max_results or 100), 200))
    q = (f"[out:json][timeout:40];"
         f"nwr{filt}(around:{RADIUS_M},{lat},{lon});out center {limit};")
    try:
        elements = fetch_overpass(q)
    except Exception as e:  # noqa: BLE001 — one dead source must not kill the job
        log(f"OSM: Overpass is not answering right now ({e}) — skipping")
        return 0, 0
    leads = elements_to_leads(elements, city, category, code)
    found = saved = 0
    for d in leads:
        if stop_event.is_set() or found >= limit:
            break
        found += 1
        is_new = on_lead(d)
        if is_new:
            saved += 1
        log(f"#{found} {d['business_name']} — "
            f"{'saved' if is_new else 'already known'}")
    return found, saved
