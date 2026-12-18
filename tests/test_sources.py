"""Tests for the extra scrape sources — no network, no Google, no WAHA.

- OpenStreetMap: tag filter, element parsing, geocode-fail skip
- Web search: DuckDuckGo result parsing, site phone/title extraction
- Google Places API: response parsing, no-key skip, bad-key handling
- Job runner: 'all' runs Maps + OSM + Web; one failing source does not
  kill the job

Run:  python -m pytest tests/ -v
"""
import sys
import threading
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from leadcrm import jobs as job_runner  # noqa: E402
from leadcrm import sources_osm, sources_places, sources_web, store  # noqa: E402


# ---- OpenStreetMap ----

def test_osm_tag_filter_known():
    filt, cat = sources_osm.tag_filter("pharmacy")
    assert filt == '["amenity"="pharmacy"]' and cat == "pharmacy"
    filt, _ = sources_osm.tag_filter("mobile repair shop")
    assert filt == '["shop"="mobile_phone"]'


def test_osm_tag_filter_unknown_uses_name():
    filt, _ = sources_osm.tag_filter("tea stall")
    assert filt == '["name"~"tea",i]'


def test_osm_elements_to_leads():
    els = [
        {"type": "node", "tags": {
            "name": "City Pharmacy", "phone": "+880 1919-123456; 01919123457",
            "website": "https://citypharma.example",
            "addr:street": "Green Road", "addr:city": "Dhaka"}},
        {"type": "way", "tags": {
            "name": "Medi Care", "contact:phone": "01711111111",
            "contact:website": "https://medicare.example"}},
        {"type": "node", "tags": {"phone": "01822222222"}},  # no name: skipped
    ]
    leads = sources_osm.elements_to_leads(els, "Dhaka", "pharmacy")
    assert len(leads) == 2
    assert leads[0]["phone"] == "+8801919123456"  # first of the two numbers
    assert leads[0]["website"] == "https://citypharma.example"
    assert leads[0]["address"] == "Green Road, Dhaka"
    assert leads[0]["source"] == "osm"
    assert leads[1]["phone"] == "+8801711111111"
    assert leads[1]["website"] == "https://medicare.example"


def test_osm_geocode_fail_skips(monkeypatch):
    monkeypatch.setattr(sources_osm, "geocode", lambda place: None)
    seen = []
    f, s = sources_osm.scrape_osm("pharmacy", "Dhaka", 10,
                                  threading.Event(), seen.append,
                                  lambda line: seen.append(line))
    assert (f, s) == (0, 0)
    assert not any(isinstance(x, dict) for x in seen)


def test_osm_driver_uses_elements(monkeypatch):
    monkeypatch.setattr(sources_osm, "geocode", lambda place: (23.8103, 90.4125))
    monkeypatch.setattr(sources_osm, "fetch_overpass", lambda q: [
        {"tags": {"name": "Square Meds", "phone": "01919123456"}}])
    got = []
    f, s = sources_osm.scrape_osm("pharmacy", "Dhaka", 10,
                                  threading.Event(), lambda d: got.append(d) or True,
                                  lambda line: None)
    assert (f, s) == (1, 1)
    assert got[0]["business_name"] == "Square Meds"


# ---- Web search ----

DDG_HTML = """
<html><body>
<a class="result__a" href="https://citypharma.example/">City Pharmacy</a>
<a class="result__a" href="https://www.facebook.com/somepharma">Some Pharma FB</a>
<a class="result__a" href="https://duckduckgo.com/l/?uddg=https%3A%2F%2Fmedicare.example%2F">Medi Care</a>
</body></html>
"""

SITE_HTML = """
<html><head><title>City Pharmacy | Home</title></head><body>
<p>Call us: 01919-123456 or +880 1711 222333</p>
<p>Mail: hello@citypharma.example</p></body></html>
"""


def test_web_ddg_links_parsed_and_filtered(monkeypatch):
    class Resp:
        text = DDG_HTML
        def raise_for_status(self):
            pass
    monkeypatch.setattr(requests, "get", lambda *a, **k: Resp())
    links = sources_web.search_web("pharmacy in Dhaka", 10)
    urls = [u for u, _ in links]
    assert "https://citypharma.example/" in urls
    assert "https://medicare.example/" in urls  # redirect unwrapped
    assert not any("facebook.com" in u for u in urls)


def test_web_clean_ddg_url():
    assert sources_web.clean_ddg_url(
        "https://duckduckgo.com/l/?uddg=https%3A%2F%2Fmedicare.example%2F") == \
        "https://medicare.example/"
    assert sources_web.clean_ddg_url("https://plain.example/") == \
        "https://plain.example/"


def test_web_clean_title():
    assert sources_web.clean_title("City Pharmacy | Home") == "City Pharmacy"
    assert sources_web.clean_title("Medi Care - Best Pharmacy") == "Medi Care"


def test_web_extract_site(monkeypatch):
    class Resp:
        text = SITE_HTML
        def raise_for_status(self):
            pass
    monkeypatch.setattr(requests, "get", lambda *a, **k: Resp())
    site = sources_web.extract_site("https://citypharma.example/")
    assert site["name"] == "City Pharmacy"
    assert site["phone"] == "+8801919123456"
    assert site["email"] == "hello@citypharma.example"


def test_web_extract_site_no_phone(monkeypatch):
    class Resp:
        text = "<html><head><title>No Phone Shop</title></head><body>hi</body></html>"
        def raise_for_status(self):
            pass
    monkeypatch.setattr(requests, "get", lambda *a, **k: Resp())
    assert sources_web.extract_site("https://nophone.example/") is None


def test_web_driver_skips_no_phone_sites(monkeypatch):
    monkeypatch.setattr(sources_web, "search_web", lambda q, n: [
        ("https://a.example/", "A"), ("https://b.example/", "B")])
    monkeypatch.setattr(sources_web, "extract_site", lambda url: (
        {"name": "A Shop", "phone_raw": "01919123456",
         "phone": "+8801919123456", "email": ""}
        if "a.example" in url else None))
    got = []
    f, s = sources_web.scrape_web("pharmacy", "Dhaka", 10,
                                  threading.Event(), lambda d: got.append(d) or True,
                                  lambda line: None)
    assert (f, s) == (1, 1)
    assert got[0]["source"] == "web-search"


# ---- Google Places API ----

PLACES_JSON = {"places": [
    {"displayName": {"text": "City Pharmacy"},
     "nationalPhoneNumber": "01919-123456",
     "formattedAddress": "12 Green Road, Dhaka",
     "websiteUri": "https://citypharma.example",
     "rating": 4.2, "userRatingCount": 49, "types": ["pharmacy", "store"]},
    {"displayName": {"text": "No Phone Shop"}, "types": []},
]}


def test_places_to_leads():
    leads = sources_places.places_to_leads(PLACES_JSON["places"], "Dhaka",
                                           "pharmacy")
    assert len(leads) == 2
    assert leads[0]["phone"] == "+8801919123456"
    assert leads[0]["rating"] == 4.2 and leads[0]["review_count"] == 49
    assert leads[0]["category"] == "pharmacy"
    assert leads[0]["source"] == "places"
    assert leads[1]["phone"] is None  # kept: phone filter decides later


def test_places_no_key_skips():
    logs = []
    f, s = sources_places.scrape_places("pharmacy", "Dhaka", 10,
                                        threading.Event(), lambda d: True,
                                        logs.append, api_key=None)
    assert (f, s) == (0, 0)
    assert any("no Google Places API key" in line for line in logs)


def test_places_bad_key_skips(monkeypatch):
    class Resp:
        status_code = 403
        def raise_for_status(self):
            pass
    monkeypatch.setattr(requests, "post", lambda *a, **k: Resp())
    logs = []
    f, s = sources_places.scrape_places("pharmacy", "Dhaka", 10,
                                        threading.Event(), lambda d: True,
                                        logs.append, api_key="bad-key")
    assert (f, s) == (0, 0)
    assert any("403" in line for line in logs)


def test_places_driver_uses_response(monkeypatch):
    class Resp:
        status_code = 200
        def raise_for_status(self):
            pass
        def json(self):
            return PLACES_JSON
    monkeypatch.setattr(requests, "post", lambda *a, **k: Resp())
    got = []
    f, s = sources_places.scrape_places("pharmacy", "Dhaka", 10,
                                        threading.Event(),
                                        lambda d: got.append(d) or True,
                                        lambda line: None,
                                        api_key="test-key")
    assert f == 2 and s == 2
    assert got[0]["business_name"] == "City Pharmacy"


# ---- Job runner: 'all' mode ----

def _wait_done(timeout=15):
    for _ in range(int(timeout * 2)):
        time.sleep(0.5)
        if job_runner.active_job_id() is None:
            return
    raise AssertionError("job did not finish in time")


def _fake_driver(found_saved):
    def run(query, city, max_results, stop, on_lead, log, area="", **kw):
        return found_saved
    return run


def test_job_all_runs_maps_osm_web(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "test.db")
    store.init_db()
    monkeypatch.setattr(job_runner, "scrape_maps", _fake_driver((2, 1)))
    monkeypatch.setattr(job_runner, "scrape_osm", _fake_driver((1, 1)))
    monkeypatch.setattr(job_runner, "scrape_web", _fake_driver((3, 2)))
    monkeypatch.setattr(job_runner, "scrape_directory", _fake_driver((0, 0)))
    monkeypatch.setattr(job_runner, "scrape_jobs", _fake_driver((0, 0)))
    job_id = store.create_job("pharmacy", "Dhaka", "pharmacy",
                              "Pharmacy OS", "all", 100)
    ok, _ = job_runner.start_job(job_id)
    assert ok
    _wait_done()
    job = store.get_job(job_id)
    assert job["status"] == "done", job
    assert job["found"] == 6 and job["saved"] == 4, job


def test_job_all_survives_one_failing_source(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "test.db")
    store.init_db()

    def boom(*a, **k):
        raise RuntimeError("browser crashed")
    monkeypatch.setattr(job_runner, "scrape_maps", boom)
    monkeypatch.setattr(job_runner, "scrape_osm", _fake_driver((1, 1)))
    monkeypatch.setattr(job_runner, "scrape_web", _fake_driver((1, 0)))
    monkeypatch.setattr(job_runner, "scrape_directory", _fake_driver((0, 0)))
    monkeypatch.setattr(job_runner, "scrape_jobs", _fake_driver((0, 0)))
    job_id = store.create_job("pharmacy", "Dhaka", "pharmacy",
                              "Pharmacy OS", "all", 100)
    ok, _ = job_runner.start_job(job_id)
    assert ok
    _wait_done()
    job = store.get_job(job_id)
    assert job["status"] == "done", job
    assert job["found"] == 2 and job["saved"] == 1, job
    assert "maps" in (job.get("log") or "") and "failed" in (job.get("log") or "")
