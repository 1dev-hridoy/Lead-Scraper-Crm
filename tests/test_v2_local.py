"""Tests for the local v2 additions — no network, no Google, no WAHA.

- gap selection: fixed values, Random 30s–5min, legacy numbers
- message templates: render, round-robin rotation, CRUD
- WAHA client: payload shape, number check, send, session status
  (requests mocked — no WAHA needed)
- number-type filter: mobile / WhatsApp-only in the job runner
  (demo source; WAHA check mocked)
- saved niches: CRUD + replace-on-same-name
- dark theme: the app boots with dark=True

Run:  python -m pytest tests/ -v
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from leadcrm import gaps, number_types, store, templates, waha, whatsapp  # noqa: E402
from leadcrm import jobs as job_runner  # noqa: E402


# ---- gaps ----

def test_gaps_fixed():
    assert gaps.next_gap("30s") == 30
    assert gaps.next_gap("1m") == 60
    assert gaps.next_gap("2m") == 120
    assert gaps.next_gap("3m") == 180
    assert gaps.next_gap("4m") == 240
    assert gaps.next_gap("5m") == 300


def test_gaps_random_in_range():
    import random
    rng = random.Random(7)
    seen = {gaps.next_gap("random", rng=rng) for _ in range(50)}
    assert all(30 <= g <= 300 for g in seen)
    assert len(seen) > 1  # actually random, not one fixed value


def test_gaps_legacy_and_unknown():
    assert gaps.next_gap("45") == 45  # old wa_delay_seconds value
    assert gaps.next_gap("nonsense") == 60  # unknown -> safe fallback
    assert gaps.is_valid("random") and gaps.is_valid("2m")
    assert not gaps.is_valid("10m")
    assert gaps.gap_label("random") == "Random (30s – 5min)"
    assert gaps.gap_label("2m") == "2 minutes"


# ---- templates ----

def test_template_render():
    lead = {"business_name": "City Pharmacy", "area": "Gulshan",
            "city": "Dhaka"}
    body = "Hello {name}! We serve {area}, {city}. — {business}"
    assert templates.render_template(body, lead) == \
        "Hello City Pharmacy! We serve Gulshan, Dhaka. — City Pharmacy"
    assert templates.render_template("Hi {name}", {}) == "Hi "


def test_template_rotation(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "test.db")
    store.init_db()
    assert templates.pick_template() is None
    templates.add_template("t1", "Hello {name} — one")
    templates.add_template("t2", "Hello {name} — two")
    assert templates.pick_template(0)["name"] == "t1"
    assert templates.pick_template(1)["name"] == "t2"
    assert templates.pick_template(2)["name"] == "t1"
    assert templates.pick_template(3)["name"] == "t2"
    # Paused templates drop out of the rotation.
    t1 = templates.get_template_by_name("t1")
    templates.set_template_active(t1["id"], False)
    assert templates.pick_template(0)["name"] == "t2"
    assert templates.pick_template(5)["name"] == "t2"
    templates.delete_template(t1["id"])
    assert templates.get_template_by_name("t1") is None
    assert templates.add_template("", "no name") is None
    assert templates.add_template("x", "") is None


def test_enqueue_with_rotation(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "test.db")
    store.init_db()
    templates.add_template("intro-a", "Hi {name}, A")
    templates.add_template("intro-b", "Hi {name}, B")
    ids = []
    for name in ("Shop A", "Shop B", "Shop C"):
        lead_id, _ = store.upsert_lead(
            {"business_name": name, "phone_raw": "01919123456",
             "phone": "+8801919123456"})
        ids.append(lead_id)
    # Same phone dedupes to one lead — enqueue it three times instead.
    q1 = whatsapp.enqueue_with_rotation(ids[0])
    q2 = whatsapp.enqueue_with_rotation(ids[0])
    q3 = whatsapp.enqueue_with_rotation(ids[0])
    assert q1 and q2 and q3
    rows = {r["id"]: r for r in store.list_outbox(limit=10)}
    assert rows[q1]["template"] == "intro-a"
    assert rows[q2]["template"] == "intro-b"
    assert rows[q3]["template"] == "intro-a"


def test_template_niche_rotation(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "test.db")
    store.init_db()
    templates.add_template("p1", "Pharmacy one", niche="pharmacy")
    templates.add_template("p2", "Pharmacy two", niche="Pharmacy")  # case-insensitive
    templates.add_template("r1", "Repair one", niche="mobile-repair")
    templates.add_template("g1", "General one")
    # Rotation stays inside the niche.
    assert templates.pick_template(0, niche="pharmacy")["name"] == "p1"
    assert templates.pick_template(1, niche="pharmacy")["name"] == "p2"
    assert templates.pick_template(2, niche="pharmacy")["name"] == "p1"
    assert templates.pick_template(0, niche="mobile-repair")["name"] == "r1"
    # A niche with no template falls back to the general ones.
    assert templates.pick_template(0, niche="studio")["name"] == "g1"
    # No niche = general only.
    assert templates.pick_template(0)["name"] == "g1"


def test_enqueue_with_rotation_niche(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "test.db")
    store.init_db()
    templates.add_template("p1", "Hi {name}, pharmacy", niche="pharmacy")
    templates.add_template("r1", "Hi {name}, repair", niche="mobile-repair")
    pharm_id, _ = store.upsert_lead(
        {"business_name": "City Pharmacy", "phone_raw": "01919123456",
         "phone": "+8801919123456", "niche": "pharmacy"})
    rep_id, _ = store.upsert_lead(
        {"business_name": "Phone Fix", "phone_raw": "01717123456",
         "phone": "+8801717123456", "niche": "mobile-repair"})
    q1 = whatsapp.enqueue_with_rotation(pharm_id)
    q2 = whatsapp.enqueue_with_rotation(rep_id)
    rows = {r["id"]: r for r in store.list_outbox(limit=10)}
    assert rows[q1]["template"] == "p1"
    assert rows[q2]["template"] == "r1"


def test_seed_templates(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "test.db")
    store.init_db()
    from leadcrm import seed_templates
    added, skipped = seed_templates.seed_templates()
    assert added == 10 and skipped == 0
    assert len(templates.list_templates(niche="pharmacy")) == 5
    assert len(templates.list_templates(niche="mobile-repair")) == 5
    # Second run adds nothing (matched by name).
    added, skipped = seed_templates.seed_templates()
    assert added == 0 and skipped == 10


# ---- WAHA client (mocked HTTP) ----

class _Resp:
    def __init__(self, status=200, data=None, text="", content=b""):
        self.status_code = status
        self._data = data
        self.text = text
        self.content = content

    def json(self):
        if self._data is None:
            raise ValueError("no json")
        return self._data


def test_waha_payload_and_chat_id():
    assert waha.chat_id_from_phone("+8801919123456") == "8801919123456@c.us"
    assert waha.chat_id_from_phone(None) is None
    body = waha.build_send_text_payload("default", "8801919123456@c.us", "Hi")
    assert body == {"session": "default", "chatId": "8801919123456@c.us",
                    "text": "Hi"}


def test_waha_check_number(monkeypatch):
    import requests
    calls = {}

    def fake_get(url, headers=None, params=None, timeout=None):
        calls["url"] = url
        calls["params"] = params
        return _Resp(200, {"numberExists": params["phone"] == "8801919123456"})
    monkeypatch.setattr(requests, "get", fake_get)
    assert waha.check_number_status("http://x:3000", "k", "default",
                                    "+8801919123456") is True
    assert waha.check_number_status("http://x:3000", "k", "default",
                                    "+8801711111111") is False
    assert calls["url"].endswith("/api/checkNumberStatus")
    assert calls["params"]["session"] == "default"

    def fake_fail(*a, **k):
        raise ConnectionError("down")
    monkeypatch.setattr(requests, "get", fake_fail)
    assert waha.check_number_status("http://x:3000", "k", "default",
                                    "+8801919123456") is None


def test_waha_send_and_sessions(monkeypatch):
    import requests
    seen = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        seen["url"] = url
        seen["headers"] = headers
        seen["json"] = json
        return _Resp(200, {"id": "abc"})
    monkeypatch.setattr(requests, "post", fake_post)
    ok, err, mid = waha.send_text("http://x:3000", "secret", "default",
                                  "8801919123456@c.us", "Hello")
    assert ok and err is None and mid == "abc"
    assert seen["url"].endswith("/api/sendText")
    assert seen["headers"] == {"X-Api-Key": "secret"}
    assert seen["json"]["text"] == "Hello"

    def fake_get(url, headers=None, params=None, timeout=None):
        return _Resp(200, [{"name": "default", "status": "WORKING"},
                           {"name": "other", "status": "SCAN_QR_CODE"}])
    monkeypatch.setattr(requests, "get", fake_get)
    assert waha.session_status("http://x:3000", "k", "default") == ("WORKING", None)
    assert waha.session_status("http://x:3000", "k", "other")[0] == "SCAN_QR_CODE"
    assert waha.session_status("http://x:3000", "k", "missing")[0] is None
    ready, _ = waha.is_ready("http://x:3000", "k", "default")
    assert ready


def test_waha_is_ready_unreachable(monkeypatch):
    import requests

    def fake_get(*a, **k):
        raise ConnectionError("down")
    monkeypatch.setattr(requests, "get", fake_get)
    ready, reason = waha.is_ready("http://x:3000", "k", "default")
    assert not ready and "not reachable" in reason


def test_waha_qr_png(monkeypatch):
    import requests
    png = b"\x89PNG\r\n\x1a\n" + b"fake-png-bytes"

    def fake_get(url, headers=None, params=None, timeout=None):
        assert url.endswith("/api/default/auth/qr")
        return _Resp(200, None, content=png)
    monkeypatch.setattr(requests, "get", fake_get)
    assert waha.get_qr_png("http://x:3000", "k", "default") == png

    # A JSON error (session not scanning) is not a QR.
    def fake_json(url, headers=None, params=None, timeout=None):
        return _Resp(200, {"error": "not scanning"},
                     content=b'{"error": "not scanning"}')
    monkeypatch.setattr(requests, "get", fake_json)
    assert waha.get_qr_png("http://x:3000", "k", "default") is None

    def fake_fail(*a, **k):
        raise ConnectionError("down")
    monkeypatch.setattr(requests, "get", fake_fail)
    assert waha.get_qr_png("http://x:3000", "k", "default") is None


def test_waha_session_lifecycle(monkeypatch):
    import requests
    calls = []

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append(url)
        return _Resp(201, {"name": "default", "status": "STOPPED"})
    monkeypatch.setattr(requests, "post", fake_post)
    ok, err = waha.create_session("http://x:3000", "k", "default")
    assert ok and err is None
    assert calls[-1].endswith("/api/sessions")
    ok, err = waha.start_session("http://x:3000", "k", "default")
    assert ok and err is None
    assert calls[-1].endswith("/api/sessions/default/start")
    ok, err = waha.logout_session("http://x:3000", "k", "default")
    assert ok and err is None
    assert calls[-1].endswith("/api/sessions/default/logout")


# ---- number types ----

def test_number_types():
    assert number_types.is_valid("all")
    assert number_types.is_valid("mobile")
    assert number_types.is_valid("whatsapp")
    assert not number_types.is_valid("landline")
    assert number_types.is_mobile("+8801919123456")
    assert not number_types.is_mobile(None)


# ---- store: templates table + job number_type + lead has_whatsapp ----

def test_store_v2_fields(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "test.db")
    store.init_db()
    lead_id, is_new = store.upsert_lead(
        {"business_name": "WA Shop", "phone_raw": "01919123456",
         "phone": "+8801919123456", "has_whatsapp": 1})
    assert is_new
    lead, _ = store.get_lead(lead_id)
    assert lead["has_whatsapp"] == 1
    job_id = store.create_job("pharmacy", "Dhaka", "pharmacy", "Pharmacy OS",
                              "demo", 10, number_type="whatsapp")
    assert store.get_job(job_id)["number_type"] == "whatsapp"
    assert store.get_setting("wa_provider") == "waha"
    assert store.get_setting("wa_gap") == "random"
    assert store.get_setting("wa_waha_url") == "http://127.0.0.1:3000"


# ---- job runner: whatsapp filter with mocked WAHA check ----

def test_job_whatsapp_filter_blocks_non_whatsapp(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "test.db")
    store.init_db()
    monkeypatch.setattr(waha, "check_number_status",
                        lambda *a, **k: False)
    job_id = store.create_job("pharmacy", "Dhaka", "pharmacy", "Pharmacy OS",
                              "demo", 100, number_type="whatsapp")
    ok, _ = job_runner.start_job(job_id)
    assert ok
    import time
    time.sleep(4)
    job_runner.stop_job()
    for _ in range(20):
        time.sleep(0.5)
        if job_runner.active_job_id() is None:
            break
    job = store.get_job(job_id)
    assert job["status"] == "stopped", job
    assert job["saved"] == 0 and job["skipped"] > 0, job


def test_job_whatsapp_filter_unreachable_saves_unchecked(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "test.db")
    store.init_db()
    monkeypatch.setattr(waha, "check_number_status",
                        lambda *a, **k: None)
    job_id = store.create_job("pharmacy", "Dhaka", "pharmacy", "Pharmacy OS",
                              "demo", 100, number_type="whatsapp")
    ok, _ = job_runner.start_job(job_id)
    assert ok
    import time
    time.sleep(4)
    job_runner.stop_job()
    for _ in range(20):
        time.sleep(0.5)
        if job_runner.active_job_id() is None:
            break
    job = store.get_job(job_id)
    assert job["saved"] > 0, job
    assert "WAHA is not reachable" in (job.get("log") or "")


# ---- worker pump through WAHA (mocked) ----

def test_worker_pump_via_waha(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "test.db")
    store.init_db()
    templates.add_template("intro-a", "Hi {name}, A")
    lead_id, _ = store.upsert_lead(
        {"business_name": "Pump Shop", "phone_raw": "01919123456",
         "phone": "+8801919123456"})
    qid = whatsapp.enqueue_with_rotation(lead_id)
    assert qid

    monkeypatch.setattr(waha, "get_sessions",
                        lambda *a, **k: [{"name": "default",
                                          "status": "WORKING"}])
    sent = {}

    def fake_send(*a, **k):
        sent["args"] = a
        return True, None, "wamid.test"
    monkeypatch.setattr(waha, "send_text", fake_send)
    sleeps = []
    monkeypatch.setattr(whatsapp.time, "sleep", lambda s: sleeps.append(s))
    whatsapp._pump_once()
    assert sent["args"][3] == "8801919123456@c.us"
    assert sent["args"][4] == "Hi Pump Shop, A"
    rows = store.list_outbox(limit=5)
    assert rows[0]["status"] == "sent"
    assert len(sleeps) == 1 and 30 <= sleeps[0] <= 300  # random gap


if __name__ == "__main__":
    import pytest
    sys.exit(pytest.main([__file__, "-v"]))


# ---- saved niches ----

def test_niche_crud(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "test.db")
    store.init_db()
    assert store.list_niches() == []
    assert store.save_niche({"query": ""}) is None
    nid = store.save_niche({
        "name": "pharmacy-dhaka", "query": "pharmacy", "city": "Dhaka",
        "area": "Gulshan", "niche": "pharmacy", "product": "Pharmacy OS",
        "source": "maps", "max_results": 50, "min_rating": 4.0,
        "min_reviews": 5, "has_phone_only": True, "number_type": "whatsapp"})
    assert nid
    niches = store.list_niches()
    assert len(niches) == 1
    n = store.get_niche(nid)
    assert n["query"] == "pharmacy" and n["city"] == "Dhaka"
    assert n["area"] == "Gulshan" and n["number_type"] == "whatsapp"
    assert n["min_rating"] == 4.0 and n["has_phone_only"] == 1
    # Saving the same name again replaces the preset, no duplicate row.
    store.save_niche({"name": "pharmacy-dhaka", "query": "pharmacy",
                      "city": "Dhaka", "max_results": 200})
    assert len(store.list_niches()) == 1
    assert store.get_niche(nid)["max_results"] == 200
    store.delete_niche(nid)
    assert store.list_niches() == []


def test_main_runs_dark(tmp_path, monkeypatch):
    """The whole app boots in dark mode (ui.run dark=True)."""
    import app as crm_app
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "test.db")
    captured = {}
    monkeypatch.setattr(crm_app.ui, "run",
                        lambda *a, **k: captured.update(k))
    crm_app.main()
    assert captured.get("dark") is True
