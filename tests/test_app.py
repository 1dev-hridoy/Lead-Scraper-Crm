"""Tests for the Lead CRM — no network, no Google, no WhatsApp calls.

- phone normalization (pure function)
- detail-pane extraction against a fake Maps HTML page (file://, Playwright)
- job runner with the demo source: start, let it save, stop (proves the
  start/stop loop, the CRM store and the dedupe)
- WhatsApp template payload shape (no request is sent)

Run:  python -m pytest tests/ -v        (or: python tests/test_app.py)
"""
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from leadcrm import jobs as job_runner  # noqa: E402
from leadcrm import store  # noqa: E402
from leadcrm.filters import passes_filters  # noqa: E402
from leadcrm.health import get_health  # noqa: E402
from leadcrm.phones import normalize_bd_phone  # noqa: E402
from leadcrm.scraper import extract_detail  # noqa: E402
from leadcrm.whatsapp import build_template_payload, render_baileys_text  # noqa: E402


def test_phones():
    assert normalize_bd_phone("01919-123456") == "+8801919123456"
    assert normalize_bd_phone("+880 1919 123456") == "+8801919123456"
    assert normalize_bd_phone("8801919123456") == "+8801919123456"
    assert normalize_bd_phone("01234567890") is None
    assert normalize_bd_phone("") is None


def test_extract_detail_on_fake_page():
    from playwright.sync_api import sync_playwright
    html = str(Path(__file__).parent / "fake_maps.html")
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True, args=["--no-sandbox"])
        pg = b.new_page()
        pg.goto("file://" + html)
        d = extract_detail(pg)
        b.close()
    assert d["business_name"] == "City Pharmacy"
    assert d["phone"] == "+8801919123456"
    assert d["website"] == "citypharma.example"
    assert d["address"] == "12 Green Road, Dhaka"
    assert d["category"] == "Pharmacy"
    assert d["rating"] == 4.5
    assert d["review_count"] == 120


def test_job_start_stop_with_demo_source(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "test.db")
    store.init_db()
    job_id = store.create_job("pharmacy", "Dhaka", "pharmacy", "Pharmacy OS",
                              "demo", 100)
    ok, _ = job_runner.start_job(job_id)
    assert ok
    import time
    time.sleep(4)
    ok, _ = job_runner.stop_job()
    assert ok
    # The runner thread needs a moment to notice the stop and finish.
    for _ in range(20):
        time.sleep(0.5)
        if job_runner.active_job_id() is None:
            break
    job = store.get_job(job_id)
    assert job["status"] == "stopped", job
    assert job["saved"] >= 2, job
    assert store.get_stats()["total"] == job["saved"]
    # Re-running the same demo job dedupes: no new rows the second time.
    job2 = store.create_job("pharmacy", "Dhaka", "pharmacy", "Pharmacy OS",
                            "demo", 100)
    job_runner.start_job(job2)
    time.sleep(4)
    job_runner.stop_job()
    for _ in range(20):
        time.sleep(0.5)
        if job_runner.active_job_id() is None:
            break
    assert store.get_job(job2)["saved"] == 0


def test_whatsapp_payload_shape():
    body = build_template_payload("123", "8801919123456", "hello_world",
                                  ["City Pharmacy"])
    assert body["messaging_product"] == "whatsapp"
    assert body["to"] == "8801919123456"
    assert body["template"]["name"] == "hello_world"
    assert body["template"]["components"][0]["parameters"][0]["text"] == "City Pharmacy"
    assert build_template_payload("123", "8801919123456", "hello_world", [])["template"].get(
        "components") is None


def test_filters():
    good = {"business_name": "A", "phone_normalized": "+8801919123456",
            "rating": 4.5, "review_count": 120}
    assert passes_filters(good, 4.0, 10, True)[0]
    assert passes_filters(good, 4.8, 10, True)[0] is False
    assert passes_filters(good, None, 200, False)[0] is False
    assert passes_filters({**good, "phone_normalized": None, "phone": None},
                          None, 0, True)[0] is False
    # Unknown rating never fails a min-rating filter.
    assert passes_filters({**good, "rating": None}, 4.5, 0, False)[0]


def test_health_shape():
    h = get_health()
    assert set(h) == {"cpu_percent", "ram", "disk", "app_rss_mb"}
    assert h["ram"] is not None and h["ram"]["total_mb"] > 0
    assert 0 <= h["ram"]["percent"] <= 100
    assert h["disk"]["percent"] >= 0
    assert h["app_rss_mb"] > 0


def test_baileys_text_render():
    cfg = {"wa_baileys_text": "Hello {name}! Demo?"}
    assert render_baileys_text("hello_world", ["Care Pharmacy"], cfg) == \
        "Hello Care Pharmacy! Demo?"
    assert render_baileys_text("hello_world", [], {}) == "Hello {name}!"


def test_job_filters_with_demo_source(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "test.db")
    store.init_db()
    # Mock leads have ratings 4.0–4.9; min 4.5 + phone-only keeps only some.
    job_id = store.create_job("pharmacy", "Dhaka", "pharmacy", "Pharmacy OS",
                              "demo", 100, area="Gulshan", min_rating=4.5,
                              min_reviews=0, has_phone_only=True)
    job = store.get_job(job_id)
    assert job["area"] == "Gulshan" and job["min_rating"] == 4.5
    # Mock ratings cycle 4.0, 4.1, 4.2… — the first ~5 leads are below 4.5,
    # so the run needs ~9s before a passing lead appears.
    ok, _ = job_runner.start_job(job_id)
    assert ok
    import time
    time.sleep(9)
    job_runner.stop_job()
    for _ in range(20):
        time.sleep(0.5)
        if job_runner.active_job_id() is None:
            break
    job = store.get_job(job_id)
    assert job["status"] == "stopped", job
    assert job["saved"] > 0 and job["skipped"] > 0, job
    assert all((l["rating"] or 0) >= 4.5 for l in store.get_leads(limit=100))


if __name__ == "__main__":
    import pytest
    sys.exit(pytest.main([__file__, "-v"]))
