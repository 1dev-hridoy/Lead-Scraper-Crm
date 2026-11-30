"""Tests for the wacrm-style build — no network, no Google, no WAHA.

- Postgres dialect: the wrapper translates SQLite SQL (? placeholders,
  datetime('now'), INSERT ... RETURNING id) for psycopg.
- Inbox: messages, threads, delivery/read acks, direct replies.
- Contacts: tags, pipeline stage, outcome.
- Pipeline: stage counts move with the lead.
- Broadcasts: create, queue, stop, counts.
- Automations: keyword rule replies once; new-lead rule fires.
- Analytics: counts from messages + leads.
- WAHA webhook: message + message.ack events land in the inbox.

Run:  python -m pytest tests/ -v
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from leadcrm import db, inbox, store, templates, waha, whatsapp  # noqa: E402
from leadcrm import webhook  # noqa: E402


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    monkeypatch.setenv("LEADCRM_BACKEND", "sqlite")
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "test.db")
    store.init_db()
    yield


def _lead(name="City Pharmacy", phone="01919123456"):
    lid, _ = store.upsert_lead(
        {"business_name": name, "phone_raw": phone, "city": "Dhaka",
         "niche": "pharmacy"})
    return lid


# ---- Postgres dialect (fake psycopg cursor) ----

class _FakeCur:
    def __init__(self):
        self.sql = None
        self.params = None

    def execute(self, sql, params=()):
        self.sql = sql
        self.params = params
        return self

    def fetchone(self):
        return {"id": 7}

    def fetchall(self):
        return []

    def close(self):
        pass

    @property
    def rowcount(self):
        return 1


class _FakeRaw:
    def __init__(self):
        self.cur = _FakeCur()

    def cursor(self):
        return self.cur

    def commit(self):
        pass

    def rollback(self):
        pass


def test_pg_insert_returning_id():
    pg = db.PGConn(_FakeRaw())
    cur = pg.execute("INSERT INTO leads (business_name) VALUES (?)", ("x",))
    assert pg._raw.cur.sql.endswith("RETURNING id")
    assert pg._raw.cur.params == ("x",)
    assert cur.lastrowid == 7


def test_pg_placeholders_and_now():
    pg = db.PGConn(_FakeRaw())
    pg.execute("UPDATE leads SET status = ?, updated_at = datetime('now')"
               " WHERE id = ?", ("new", 1))
    assert pg._raw.cur.sql == (
        "UPDATE leads SET status = %s, updated_at = now() WHERE id = %s")


def test_pg_no_returning_for_settings():
    pg = db.PGConn(_FakeRaw())
    pg.execute("INSERT INTO settings (key, value) VALUES (?,?)"
               " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
               ("a", "b"))
    assert "RETURNING" not in pg._raw.cur.sql


def test_pg_schema_has_no_sqlite_isms():
    assert "AUTOINCREMENT" not in db.SCHEMA_PG
    assert "datetime(" not in db.SCHEMA_PG
    assert db.SCHEMA_PG.count("CREATE TABLE IF NOT EXISTS broadcasts") == 1


def test_init_db_on_old_sqlite_schema(tmp_path, monkeypatch):
    # REGRESSION (2026-11-30): the PC's real pre-wacrm SQLite file has
    # no tags / pipeline_stage / outcome on leads and no wa_message_id /
    # broadcast_id on outbox, so a CREATE INDEX on them inside
    # init_schema killed the app start ("no such column:
    # pipeline_stage"). Indexes are created only after the migration
    # adds the columns, so that old file must boot. (Column lists below
    # are the PC file's actual PRAGMA table_info, 2026-11-30.)
    import sqlite3
    db_path = tmp_path / "old.db"
    c = sqlite3.connect(str(db_path))
    c.execute(
        "CREATE TABLE leads (id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " business_name TEXT, phone_raw TEXT, phone_normalized TEXT"
        " UNIQUE, email TEXT, website TEXT, category TEXT, address TEXT,"
        " city TEXT, niche TEXT, product_interest TEXT, rating REAL,"
        " review_count INTEGER DEFAULT 0, source TEXT,"
        " status TEXT, contact_attempts INTEGER DEFAULT 0,"
        " last_contacted_at TEXT, first_seen TEXT, last_seen TEXT,"
        " has_whatsapp INTEGER, notes TEXT,"
        " created_at TEXT, updated_at TEXT)")
    c.execute(
        "CREATE TABLE outbox (id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " lead_id INTEGER, template TEXT, params_json TEXT DEFAULT '[]',"
        " status TEXT, attempts INTEGER DEFAULT 0, next_try_at TEXT,"
        " error TEXT, created_at TEXT, sent_at TEXT)")
    c.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    c.execute("CREATE TABLE lead_events (id INTEGER PRIMARY KEY"
              " AUTOINCREMENT, lead_id INTEGER, event_type TEXT,"
              " channel TEXT, body TEXT, created_at TEXT)")
    c.execute(
        "CREATE TABLE jobs (id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " query TEXT, city TEXT, niche TEXT, product TEXT, source TEXT,"
        " max_results INTEGER, status TEXT, found INTEGER, saved INTEGER,"
        " number_type TEXT, log TEXT, error TEXT, started_at TEXT,"
        " finished_at TEXT, area TEXT, min_rating REAL,"
        " min_reviews INTEGER, has_phone_only INTEGER, skipped INTEGER)")
    c.execute(
        "CREATE TABLE templates (id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " name TEXT, body TEXT, active INTEGER, created_at TEXT,"
        " niche TEXT)")
    c.execute(
        "CREATE TABLE niches (id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " name TEXT, query TEXT, city TEXT, area TEXT, niche TEXT,"
        " product TEXT, source TEXT, max_results INTEGER,"
        " min_rating REAL, min_reviews INTEGER, has_phone_only INTEGER,"
        " number_type TEXT, created_at TEXT)")
    c.commit()
    c.close()
    monkeypatch.setenv("LEADCRM_BACKEND", "sqlite")
    monkeypatch.setattr(store, "DB_PATH", db_path)
    store.init_db()  # must not raise
    with store._conn() as conn:
        cols = {r[1] for r in
                conn.execute("PRAGMA table_info(leads)").fetchall()}
        assert "pipeline_stage" in cols
        idx = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index'"
            " AND name='leads_stage_idx'").fetchone()
        assert idx is not None


def test_recover_stale_marks_running_job_stopped(tmp_path, monkeypatch):
    # A job whose row still says 'running' has no live thread anymore
    # (the app was restarted mid-scrape). Startup recovery must mark
    # it stopped with a plain note — never leave a ghost 'running' job
    # in the Jobs list.
    from leadcrm import jobs
    monkeypatch.setenv("LEADCRM_BACKEND", "sqlite")
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    store.init_db()
    job_id = store.create_job("pharmacy", "Dhaka", "pharmacy", "",
                              "demo", 10)
    job2 = store.create_job("mobile repairing shop", "Dhaka",
                            "mobile-repair", "", "demo", 10)
    store.update_job(job_id, status="running")
    store.update_job(job2, status="running")
    assert jobs.recover_stale() == 2
    for jid in (job_id, job2):
        job = store.get_job(jid)
        assert job["status"] == "stopped"
        assert "restart" in (job.get("error") or "").lower()
        assert "restart" in (job.get("log") or "").lower()
    assert jobs.recover_stale() == 0  # nothing left to recover


def test_health_endpoint_reports_counts(tmp_path, monkeypatch):
    # GET /health (Docker healthcheck) — plain counts, no data.
    import app as app_module
    monkeypatch.setenv("LEADCRM_BACKEND", "sqlite")
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    store.init_db()
    store.upsert_lead({"business_name": "Test Pharmacy",
                       "phone": "+8801919123456", "city": "Dhaka"})
    body = app_module.api_health()
    assert body["status"] == "ok"
    assert body["backend"] == "sqlite"
    assert body["leads"] == 1
    assert body["queued"] == 0


def test_pg_cursor_is_iterable():
    # store.py iterates cursors directly in many places — the wrapper
    # must support it, or every Postgres page 500s.
    class _IterCur(_FakeCur):
        def fetchall(self):
            return [{"n": 1}, {"n": 2}]

    pg = db.PGConn(_FakeRaw())
    pg._raw.cur = _IterCur()
    rows = [dict(r) for r in pg.execute("SELECT 1")]
    assert rows == [{"n": 1}, {"n": 2}]


# ---- inbox ----

def test_inbox_thread_and_messages():
    lid = _lead()
    mid = store.save_message(lid, "out", "Hello City Pharmacy!",
                             wa_message_id="wamid.1", status="sent")
    assert mid
    store.save_message(lid, "in", "Yes, tell me more", status="read")
    threads = store.list_threads()
    assert len(threads) == 1
    assert threads[0]["business_name"] == "City Pharmacy"
    assert threads[0]["last_body"] == "Yes, tell me more"
    assert threads[0]["last_direction"] == "in"
    msgs = store.list_messages(lid)
    assert [m["body"] for m in msgs] == ["Hello City Pharmacy!",
                                         "Yes, tell me more"]


def test_inbox_ack_updates_message():
    lid = _lead()
    store.save_message(lid, "out", "Hi", wa_message_id="wamid.9",
                       status="sent")
    assert store.mark_message_status("wamid.9", "delivered") is True
    assert store.list_messages(lid)[0]["status"] == "delivered"
    assert store.mark_message_status("wamid.nope", "read") is False


def test_record_inbound_marks_replied_and_creates_lead():
    lid = inbox.record_inbound("+8801919123456", "Hello, interested",
                               "waha", wa_message_id="wamid.in1")
    assert lid is not None
    lead, _ = store.get_lead(lid)
    assert lead["status"] == "replied"
    assert lead["source"] == "whatsapp-inbound"
    msgs = store.list_messages(lid)
    assert len(msgs) == 1 and msgs[0]["direction"] == "in"
    # A reply from an unknown number creates the contact.
    lid2 = inbox.record_inbound("8801712345678", "price?", "waha")
    lead2, _ = store.get_lead(lid2)
    assert lead2["business_name"] == "+8801712345678"


def test_record_inbound_opt_out():
    lid = _lead()
    inbox.record_inbound("+8801919123456", "STOP", "waha")
    lead, _ = store.get_lead(lid)
    assert lead["status"] == "opted_out"


def test_waha_webhook_message_and_ack():
    class Req:
        def __init__(self, payload):
            self.payload = payload

        async def json(self):
            return self.payload

    asyncio.run(webhook.receive_waha(Req({
        "event": "message", "session": "default",
        "payload": {"id": "wamid.web1", "from": "8801919123456@c.us",
                    "fromMe": False, "body": "Hi there"}})))
    lead = store.find_lead_by_phone("+8801919123456")
    assert lead is not None
    assert store.list_messages(lead["id"])[0]["body"] == "Hi there"

    store.save_message(lead["id"], "out", "Hello",
                       wa_message_id="wamid.web2", status="sent")
    asyncio.run(webhook.receive_waha(Req({
        "event": "message.ack", "session": "default",
        "payload": {"id": "wamid.web2", "ack": 3}})))
    assert store.list_messages(lead["id"])[1]["status"] == "read"


# ---- contacts / pipeline ----

def test_contact_tags_stage_outcome():
    lid = _lead()
    store.update_lead(lid, tags="hot, pharmacy", pipeline_stage="qualified",
                      outcome="converted")
    lead, _ = store.get_lead(lid)
    assert lead["tags"] == "hot, pharmacy"
    assert lead["pipeline_stage"] == "qualified"
    assert lead["outcome"] == "converted"
    assert store.get_analytics()["by_stage"]["qualified"] == 1


def test_pipeline_stage_default_new():
    lid = _lead()
    lead, _ = store.get_lead(lid)
    assert lead["pipeline_stage"] == "new"
    store.update_lead(lid, pipeline_stage="wont_take")
    assert store.get_analytics()["by_stage"]["wont_take"] == 1


# ---- broadcasts ----

def test_broadcast_queue_stop_counts():
    lid = _lead()
    _lead("Second Shop", "01919123457")
    bid = store.create_broadcast("test-bc", "intro-a", "pharmacy", 2)
    q = store.enqueue_broadcast(bid, [lid], "intro-a")
    assert q == 1
    rows = store.list_broadcasts()
    assert rows[0]["name"] == "test-bc"
    assert rows[0]["queued"] == 1
    store.stop_broadcast(bid)
    assert store.get_broadcast(bid)["status"] == "stopped"
    assert store.list_outbox()[0]["status"] == "cancelled"


# ---- automations ----

def test_keyword_rule_replies_once():
    lid = _lead()
    templates.add_template("price-reply", "Our price list: …")
    templates.add_template("price-reply-2", "Second price answer")
    store.add_automation("price-q", "keyword", keyword="price",
                         template="price-reply")
    store.add_automation("price-q2", "keyword", keyword="price",
                         template="price-reply-2")
    inbox.record_inbound("+8801919123456", "What is the price?", "waha")
    queued = [r for r in store.list_outbox(limit=10)
              if r["template"] in ("price-reply", "price-reply-2")]
    assert len(queued) == 1  # only the first matching reply rule fires
    assert queued[0]["template"] == "price-reply"


def test_new_lead_rule_sets_tag():
    rid = store.add_automation("tag-new", "new_lead", action="add_tag",
                               action_value="fresh")
    assert rid
    lid = _lead()
    inbox.on_new_lead(lid)
    lead, _ = store.get_lead(lid)
    assert lead["tags"] == "fresh"
    # Running it again does not duplicate the tag.
    inbox.on_new_lead(lid)
    lead, _ = store.get_lead(lid)
    assert lead["tags"] == "fresh"


def test_automation_crud():
    rid = store.add_automation("r1", "inbound_message",
                               template="hello", action="reply_template")
    assert rid
    assert len(store.list_automations()) == 1
    store.set_automation_active(rid, False)
    assert store.list_automations(active_only=True) == []
    store.delete_automation(rid)
    assert store.list_automations() == []
    assert store.add_automation("", "inbound_message") is None
    assert store.add_automation("x", "nope") is None


# ---- analytics ----

def test_analytics_counts():
    lid = _lead()
    store.save_message(lid, "out", "Hi", status="sent")
    store.save_message(lid, "out", "Hi again", status="read")
    store.save_message(lid, "in", "ok", status="read")
    store.update_lead(lid, outcome="converted")
    a = store.get_analytics()
    assert a["recipients"] == 1
    assert a["sent"] == 2
    assert a["delivered"] == 1
    assert a["read"] == 1
    assert a["replied"] == 1
    assert a["converted"] == 1
    days = store.get_messages_by_day(14)
    assert len(days) == 14
    assert days[-1][1] == 2 and days[-1][2] == 1


# ---- waha helpers ----

def test_waha_set_webhooks_preserves_config(monkeypatch):
    import requests

    calls = {}

    class Resp:
        def __init__(self, code, data):
            self.status_code = code
            self._data = data
            self.text = "ok"

        def json(self):
            return self._data

    def fake_get(url, **kw):
        calls["get"] = url
        return Resp(200, {"name": "default",
                          "config": {"engine": "WEBJS"}})

    def fake_put(url, **kw):
        calls["put"] = (url, kw.get("json"))
        return Resp(200, {})

    monkeypatch.setattr(requests, "get", fake_get)
    monkeypatch.setattr(requests, "put", fake_put)
    ok, err = waha.set_webhooks("http://127.0.0.1:3000", "key", "default",
                                "http://192.168.0.117:8090/webhook/waha")
    assert ok, err
    assert calls["put"][1]["config"]["engine"] == "WEBJS"  # preserved
    assert calls["put"][1]["config"]["webhooks"][0]["url"] == \
        "http://192.168.0.117:8090/webhook/waha"
    assert "message.ack" in calls["put"][1]["config"]["webhooks"][0]["events"]


def test_waha_send_text_returns_message_id(monkeypatch):
    import requests

    class Resp:
        status_code = 201

        def json(self):
            return {"id": "wamid.abc123"}

    monkeypatch.setattr(requests, "post", lambda *a, **k: Resp())
    ok, err, mid = waha.send_text("http://127.0.0.1:3000", "key",
                                  "default", "8801919123456@c.us", "Hi")
    assert ok and err is None and mid == "wamid.abc123"


def test_waha_send_text_dict_message_id(monkeypatch):
    # REGRESSION (2026-11-30 spam): WAHA's WEBJS engine returns the id
    # as an OBJECT, not a string. Passing that dict into a Postgres
    # parameter raised "can't adapt type 'dict'" inside _mark, so the
    # outbox row stayed queued and the worker re-sent it every ~6s.
    import requests

    class Resp:
        status_code = 201

        def json(self):
            return {"id": {"fromMe": True, "id": "ABC123",
                           "_serialized": "true_8801919123456@c.us_ABC123"}}

    monkeypatch.setattr(requests, "post", lambda *a, **k: Resp())
    ok, err, mid = waha.send_text("http://127.0.0.1:3000", "key",
                                  "default", "8801919123456@c.us", "Hi")
    assert ok and mid == "true_8801919123456@c.us_ABC123"


def test_waha_send_text_dict_id_without_serialized(monkeypatch):
    import requests

    class Resp:
        status_code = 201

        def json(self):
            return {"id": {"id": "ABC123"}}

    monkeypatch.setattr(requests, "post", lambda *a, **k: Resp())
    ok, err, mid = waha.send_text("http://127.0.0.1:3000", "key",
                                  "default", "8801919123456@c.us", "Hi")
    assert ok and mid == "ABC123"


def test_waha_send_text_non_json_body(monkeypatch):
    import requests

    class Resp:
        status_code = 201

        def json(self):
            raise ValueError("no JSON")

    monkeypatch.setattr(requests, "post", lambda *a, **k: Resp())
    ok, err, mid = waha.send_text("http://127.0.0.1:3000", "key",
                                  "default", "8801919123456@c.us", "Hi")
    assert ok and mid is None
