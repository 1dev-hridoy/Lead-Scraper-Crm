"""Tests for manual contacts + lead edit/delete (the manageable-Leads work).

Run:  python -m pytest tests/ -v
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from leadcrm import store  # noqa: E402


def _seed(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "test.db")
    store.init_db()
    lid, is_new = store.upsert_lead({
        "business_name": "Test Pharmacy", "phone_raw": "+8801912345678",
        "city": "Dhaka", "source": "manual"})
    assert is_new
    return lid


def test_manual_add_then_send_queue(monkeypatch, tmp_path):
    lid = _seed(monkeypatch, tmp_path)
    oid = store.enqueue_whatsapp(lid, "intro", ["Test Pharmacy"])
    assert oid is not None
    assert store.list_outbox()[0]["status"] == "queued"


def test_manual_add_duplicate_phone(monkeypatch, tmp_path):
    lid = _seed(monkeypatch, tmp_path)
    lid2, is_new = store.upsert_lead({
        "business_name": "Other Name", "phone_raw": "01912345678",
        "city": "Dhaka", "source": "manual"})
    assert is_new is False
    assert lid2 == lid


def test_edit_lead_ok_and_bad_phone(monkeypatch, tmp_path):
    lid = _seed(monkeypatch, tmp_path)
    ok, err = store.edit_lead(lid, city="Chattogram", niche="pharmacy")
    assert ok is True and err is None
    lead, _ = store.get_lead(lid)
    assert lead["city"] == "Chattogram"
    ok, err = store.edit_lead(lid, phone_raw="not-a-phone")
    assert ok is False and "invalid" in err
    lead, _ = store.get_lead(lid)
    assert lead["phone_normalized"] == "+8801912345678"


def test_edit_lead_duplicate_phone(monkeypatch, tmp_path):
    lid = _seed(monkeypatch, tmp_path)
    lid2, _ = store.upsert_lead({
        "business_name": "Second", "phone_raw": "+8801811111111",
        "city": "Dhaka", "source": "manual"})
    ok, err = store.edit_lead(lid2, phone_raw="+8801912345678")
    assert ok is False and "already" in err


def test_delete_lead_removes_history_and_outbox(monkeypatch, tmp_path):
    lid = _seed(monkeypatch, tmp_path)
    store.enqueue_whatsapp(lid, "intro", ["Test Pharmacy"])
    assert store.delete_lead(lid) is True
    assert store.get_lead(lid)[0] is None
    assert store.list_outbox() == []
    assert store.delete_lead(lid) is False
