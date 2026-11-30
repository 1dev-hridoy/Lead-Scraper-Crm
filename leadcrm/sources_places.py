"""Google Places API source — the official Google route
"""
import requests

from .phones import normalize_bd_phone

PLACES_URL = "https://places.googleapis.com/v1/places:searchText"
FIELD_MASK = ("places.displayName,places.nationalPhoneNumber,"
              "places.internationalPhoneNumber,places.formattedAddress,"
              "places.websiteUri,places.rating,places.userRatingCount,"
              "places.types")


def places_to_leads(places, city, category):
    """Places API place objects -> lead dicts (same shape as Maps)."""
    leads = []
    for p in places or []:
        name = ((p.get("displayName") or {}).get("text") or "").strip()
        if not name:
            continue
        phone_raw = (p.get("nationalPhoneNumber")
                     or p.get("internationalPhoneNumber") or "")
        types = p.get("types") or []
        leads.append({
            "business_name": name, "phone_raw": phone_raw,
            "phone": normalize_bd_phone(phone_raw) if phone_raw else None,
            "website": p.get("websiteUri") or "",
            "address": p.get("formattedAddress") or "",
            "category": types[0] if types else category,
            "rating": p.get("rating"),
            "review_count": p.get("userRatingCount") or 0,
            "city": city, "source": "places",
        })
    return leads


def scrape_places(query, city, max_results, stop_event, on_lead, log,
                  area="", api_key=None):
    """Driver: same callback shape as scrape_maps. Returns (found, saved)."""
    if not api_key:
        log("Places: no Google Places API key set — skipping "
            "(save one on the Jobs page to use this source)")
        return 0, 0
    q = f"{query} in {area}, {city}" if area else f"{query} in {city}"
    headers = {"X-Goog-Api-Key": api_key, "X-Goog-FieldMask": FIELD_MASK,
               "Content-Type": "application/json"}
    found = saved = 0
    page_token = None
    try:
        while not stop_event.is_set() and found < int(max_results or 100):
            body = {"textQuery": q,
                    "maxResultCount": min(20, int(max_results or 100) - found)}
            if page_token:
                body["pageToken"] = page_token
            r = requests.post(PLACES_URL, headers=headers, json=body,
                              timeout=30)
            if r.status_code in (400, 401, 403):
                log(f"Places: Google refused the request "
                    f"({r.status_code}) — check the API key — skipping")
                return found, saved
            r.raise_for_status()
            data = r.json()
            leads = places_to_leads(data.get("places"), city, query)
            for d in leads:
                if stop_event.is_set() or found >= int(max_results or 100):
                    break
                found += 1
                is_new = on_lead(d)
                if is_new:
                    saved += 1
                log(f"#{found} {d['business_name']} — "
                    f"{'saved' if is_new else 'already known'}")
            page_token = data.get("nextPageToken")
            if not page_token or not leads:
                break
    except Exception as e:
        
        
        
          # noqa: BLE001 — one dead source must not kill the job
        log(f"Places: request failed ({e}) — skipping")
    return found, saved
