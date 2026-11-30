"""Tests for outbox management — cancel / retry / rendered message text.

Run:  python -m pytest tests/ -v
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from leadcrm import store, templates  # noqa: E402


def _seed(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "test.db")
    store.init_db()
    lead_id, _ = store.upsert_lead({
        "business_name": "Test Pharmacy", "phone_raw": "+8801912345678",
        "city": "Dhaka", "source": "demo"})
    templates.add_template("intro", "Hello {name} from {city}!")
    oid = store.enqueue_whatsapp(lead_id, "intro", ["Test Pharmacy"])
    return lead_id, oid


def test_cancel_queued(monkeypatch, tmp_path):
    _, oid = _seed(monkeypatch, tmp_path)
    assert store.cancel_outbox(oid) is True
    assert store.list_outbox()[0]["status"] == "cancelled"
    assert store.cancel_outbox(oid) is False  # not queued any more


def test_retry_failed(monkeypatch, tmp_path):
    _, oid = _seed(monkeypatch, tmp_path)
    with store._LOCK:
        with store._conn() as c:
            c.execute("UPDATE outbox SET status='failed', error='boom'"
                      " WHERE id=?", (oid,))
    assert store.retry_outbox(oid) is True
    row = store.list_outbox()[0]
    assert row["status"] == "queued"
    assert row["error"] is None
    assert store.retry_outbox(oid) is False  # queued, not failed


def test_retry_sent_is_noop(monkeypatch, tmp_path):
    _, oid = _seed(monkeypatch, tmp_path)
    with store._LOCK:
        with store._conn() as c:
            c.execute("UPDATE outbox SET status='sent' WHERE id=?", (oid,))
    assert store.retry_outbox(oid) is False


def test_rendered_message_text(monkeypatch, tmp_path):
    _, oid = _seed(monkeypatch, tmp_path)
    row = store.list_outbox()[0]
    tpl = templates.get_template_by_name(row["template"])
    assert templates.render_template(tpl["body"], row) == \
        "Hello Test Pharmacy from Dhaka!"
