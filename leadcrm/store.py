"""Store for the Lead CRM — SQLite by default, Postgres when configured.
"""
import json
import threading

from . import db as _db
from urllib.parse import urlparse

from .countries import country_code, normalize_phone
from .phones import normalize_bd_phone
from .scoring import score_lead

DB_PATH = _db.DB_PATH
_LOCK = threading.RLock()


def _conn():

    return _db.connect(db_path=DB_PATH)


def init_db():
    with _LOCK:
        with _conn() as c:
            _db.init_schema(c)
            _db.migrate(c)



def _domain(website):
    host = urlparse(website if "://" in (website or "") else "https://" + (website or "")).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def _signals_text(d, existing=""):
    vals = []
    for raw in (existing, d.get("signals")):
        if isinstance(raw, (list, tuple)):
            vals += [str(x) for x in raw]
        elif raw:
            try:
                parsed = json.loads(raw)
                vals += parsed if isinstance(parsed, list) else [str(raw)]
            except Exception:
                vals += [x.strip() for x in str(raw).split(",") if x.strip()]
    return json.dumps(sorted(dict.fromkeys(vals)))


def upsert_lead(d):
    code = country_code(d.get("country"))
    phone = normalize_phone(d.get("phone_raw") or d.get("phone"), code)
    d = dict(d)
    d["country"] = code
    d["phone_normalized"] = phone
    with _LOCK:
        with _conn() as c:
            row = None
            if phone:
                row = c.execute(
                    "SELECT * FROM leads WHERE phone_normalized = ?", (phone,)
                ).fetchone()
            if not row and d.get("website"):
                dom = _domain(d["website"])
                if dom:
                    for cand in c.execute(
                            "SELECT * FROM leads WHERE website != ''").fetchall():
                        if _domain(cand["website"]) == dom and (
                                not phone or not cand["phone_normalized"]
                                or (cand["business_name"] or "").lower()
                                == (d.get("business_name") or "").lower()):
                            row = cand
                            break
            if not row and not phone:
                row = c.execute(
                    "SELECT * FROM leads WHERE phone_normalized IS NULL"
                    " AND lower(business_name) = lower(?)"
                    " AND lower(COALESCE(address,'')) = lower(?)",
                    (d.get("business_name", ""), d.get("address", "")),
                ).fetchone()
            if row:
                merged = dict(row)
                for k, v in d.items():
                    if v not in (None, "", 0):
                        merged[k] = v
                merged["signals"] = _signals_text(d, row["signals"] if "signals" in row.keys() else "")
                score, tier, reason = score_lead(merged)
                c.execute(
                    "UPDATE leads SET rating = COALESCE(?, rating),"
                    " review_count = COALESCE(?, review_count),"
                    " has_whatsapp = COALESCE(?, has_whatsapp),"
                    " email = CASE WHEN email='' THEN ? ELSE email END,"
                    " website = CASE WHEN website='' THEN ? ELSE website END,"
                    " country = ?, product_type = CASE WHEN product_type=''"
                    " THEN ? ELSE product_type END,"
                    " latitude = COALESCE(?, latitude),"
                    " longitude = COALESCE(?, longitude),"
                    " hours = CASE WHEN hours='' THEN ? ELSE hours END,"
                    " social_links = CASE WHEN social_links=''"
                    " THEN ? ELSE social_links END,"
                    " signals = ?, score = ?, score_tier = ?,"
                    " score_reason = ?, last_seen = datetime('now'),"
                    " updated_at = datetime('now') WHERE id = ?",
                    (d.get("rating"), d.get("review_count"),
                     d.get("has_whatsapp"), d.get("email") or "",
                     d.get("website") or "", code,
                     d.get("product_type") or "", d.get("latitude"),
                     d.get("longitude"), d.get("hours") or "",
                     d.get("social_links") or "", merged["signals"],
                     score, tier, reason, row["id"]))
                return row["id"], False
            d["signals"] = _signals_text(d)
            score, tier, reason = score_lead(d)
            cur = c.execute(
                "INSERT INTO leads (business_name, phone_raw,"
                " phone_normalized, email, website, category, address,"
                " city, niche, product_interest, rating, review_count,"
                " source, has_whatsapp, country, product_type, latitude,"
                " longitude, hours, email_source, email_mx_ok, owner_name,"
                " owner_source, social_links, signals, score, score_tier,"
                " score_reason) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,"
                "?,?,?,?,?,?,?,?,?,?,?)",
                (d.get("business_name", ""),
                 d.get("phone_raw") or d.get("phone"), phone,
                 d.get("email") or "", d.get("website") or "",
                 d.get("category") or "", d.get("address") or "",
                 d.get("city") or "", d.get("niche") or "",
                 d.get("product_interest") or "", d.get("rating"),
                 d.get("review_count") or 0,
                 d.get("source") or "maps-scrape", d.get("has_whatsapp"),
                 code, d.get("product_type") or "", d.get("latitude"),
                 d.get("longitude"), d.get("hours") or "",
                 d.get("email_source") or "", d.get("email_mx_ok"),
                 d.get("owner_name") or "", d.get("owner_source") or "",
                 d.get("social_links") or "", d["signals"], score, tier,
                 reason))
            lead_id = cur.lastrowid
            add_event(lead_id, "scraped", d.get("source") or "maps", "",
                      conn=c)
            return lead_id, True


def add_event(lead_id, event_type, channel="", body="", conn=None):
    # NOTE: the parameter is named `conn`, not `_conn` — the module-level
    # `_conn()` opens a new connection, and a parameter named `_conn`
    # would shadow it (a real bug: every call without conn crashed).
    own = conn is None
    c = conn if not own else _conn()
    try:
        c.execute(
            "INSERT INTO lead_events (lead_id, event_type, channel, body)"
            " VALUES (?,?,?,?)",
            (lead_id, event_type, channel, body or ""),
        )
        if own:
            c.commit()
    finally:
        if own:
            c.close()


def get_stats():
    with _LOCK:
        with _conn() as c:
            total = c.execute("SELECT COUNT(*) n FROM leads").fetchone()["n"]
            by_status = {
                r["status"]: r["n"]
                for r in c.execute("SELECT status, COUNT(*) n FROM leads GROUP BY status")
            }
            queued = c.execute(
                "SELECT COUNT(*) n FROM outbox WHERE status = 'queued'"
            ).fetchone()["n"]
            if _db.backend() == "postgres":
                sent_today = c.execute(
                    "SELECT COUNT(*) n FROM outbox WHERE status = 'sent'"
                    " AND sent_at::date = CURRENT_DATE"
                ).fetchone()["n"]
            else:
                sent_today = c.execute(
                    "SELECT COUNT(*) n FROM outbox WHERE status = 'sent'"
                    " AND date(sent_at) = date('now')"
                ).fetchone()["n"]
    return {"total": total, "by_status": by_status, "queued": queued, "sent_today": sent_today}



def get_leads(search="", status="", niche="", limit=200, country="",
              tier="", min_score=0, stage="", product_type="",
              sort="score"):
    with _LOCK:
        with _conn() as c:
            q = "SELECT * FROM leads WHERE 1=1"
            args = []
            if search:
                q += (" AND (business_name LIKE ? OR phone_raw LIKE ?"
                      " OR address LIKE ? OR email LIKE ?)")
                args += [f"%{search}%"] * 4
            for col, val in (("status", status), ("niche", niche),
                             ("country", country), ("score_tier", tier),
                             ("pipeline_stage", stage),
                             ("product_type", product_type)):
                if val:
                    q += f" AND {col} = ?"
                    args.append(val)
            if min_score:
                q += " AND score >= ?"
                args.append(int(min_score))
            order = "score DESC, id DESC" if sort == "score" else "id DESC"
            q += f" ORDER BY {order} LIMIT ?"
            args.append(limit)
            return [dict(r) for r in c.execute(q, args)]


def get_leads_by_day(days=14):
    """[(date, count)] for the last N days, zero-filled."""
    from datetime import date, timedelta
    days = int(days)
    with _LOCK:
        with _conn() as c:
            if _db.backend() == "postgres":
                q = ("SELECT created_at::date AS d, COUNT(*) n FROM leads"
                     " WHERE created_at >= CURRENT_DATE - (%s)::interval"
                     " GROUP BY d")
            else:
                q = ("SELECT date(created_at) d, COUNT(*) n FROM leads"
                     " WHERE created_at >= date('now', ?) GROUP BY d")
            rows = {
                r["d"]: r["n"]
                for r in c.execute(q, (f"-{days} days",))
            }
    out = []
    today = date.today()
    for i in range(days - 1, -1, -1):
        d = (today - timedelta(days=i)).isoformat()
        out.append((d, rows.get(d, 0)))
    return out


def get_recent_events(limit=20):
    with _LOCK:
        with _conn() as c:
            return [
                dict(r)
                for r in c.execute(
                    "SELECT e.*, l.business_name FROM lead_events e"
                    " JOIN leads l ON l.id = e.lead_id"
                    " ORDER BY e.id DESC LIMIT ?",
                    (int(limit),),
                )
            ]


def get_lead(lead_id):
    with _LOCK:
        with _conn() as c:
            row = c.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
            if not row:
                return None, []
            events = [
                dict(r)
                for r in c.execute(
                    "SELECT * FROM lead_events WHERE lead_id = ? ORDER BY id DESC LIMIT 50",
                    (lead_id,),
                )
            ]
            return dict(row), events


PIPELINE_STAGES = ["new", "contacted", "replied", "qualified",
                   "converted", "closed", "wont_take"]
OUTCOMES = ["", "converted", "closed", "wont_take"]


def update_lead(lead_id, status=None, notes=None, pipeline_stage=None,
                outcome=None, tags=None):
    with _LOCK:
        with _conn() as c:
            if status:
                c.execute(
                    "UPDATE leads SET status = ?, updated_at = datetime('now') WHERE id = ?",
                    (status, lead_id),
                )
                add_event(lead_id, status, "crm", "", conn=c)
            if notes is not None:
                c.execute(
                    "UPDATE leads SET notes = ?, updated_at = datetime('now') WHERE id = ?",
                    (notes, lead_id),
                )
            if pipeline_stage in PIPELINE_STAGES:
                c.execute(
                    "UPDATE leads SET pipeline_stage = ?, updated_at = datetime('now')"
                    " WHERE id = ?",
                    (pipeline_stage, lead_id),
                )
            if outcome in OUTCOMES:
                c.execute(
                    "UPDATE leads SET outcome = ?, updated_at = datetime('now')"
                    " WHERE id = ?",
                    (outcome, lead_id),
                )
            if tags is not None:
                c.execute(
                    "UPDATE leads SET tags = ?, updated_at = datetime('now')"
                    " WHERE id = ?",
                    (tags, lead_id),
                )


def edit_lead(lead_id, **fields):
    """Update a lead's editable fields. Returns (ok, error_or_None).

    Phone is re-normalized; a bad phone or a phone already on another
    lead is rejected instead of saved.
    """
    allowed = {"business_name", "email", "website", "city", "niche",
               "product_interest", "category", "address"}
    sets, vals = [], []
    for key in sorted(fields):
        if key in allowed and fields[key] is not None:
            sets.append(f"{key} = ?")
            vals.append(fields[key])
    if "phone_raw" in fields and fields["phone_raw"] is not None:
        raw = (fields["phone_raw"] or "").strip()
        phone = normalize_bd_phone(raw) if raw else None
        if raw and not phone:
            return False, "that phone number looks invalid"
        sets.append("phone_raw = ?")
        vals.append(raw)
        sets.append("phone_normalized = ?")
        vals.append(phone)
    if not sets:
        return True, None
    sets.append("updated_at = datetime('now')")
    with _LOCK:
        with _conn() as c:
            try:
                cur = c.execute(
                    f"UPDATE leads SET {', '.join(sets)} WHERE id = ?",
                    (*vals, lead_id),
                )
            except _db.integrity_error():
                return False, "that phone is already on another contact"
            return cur.rowcount > 0, None


def delete_lead(lead_id):
    """Delete a lead, its history and its outbox rows. Returns True when deleted."""
    with _LOCK:
        with _conn() as c:
            c.execute("DELETE FROM outbox WHERE lead_id = ?", (lead_id,))
            c.execute("DELETE FROM lead_events WHERE lead_id = ?", (lead_id,))
            c.execute("DELETE FROM messages WHERE lead_id = ?", (lead_id,))
            cur = c.execute("DELETE FROM leads WHERE id = ?", (lead_id,))
            return cur.rowcount > 0


def opt_out_lead(lead_id, reason=""):
    with _LOCK:
        with _conn() as c:
            c.execute(
                "UPDATE leads SET status = 'opted_out', updated_at = datetime('now')"
                " WHERE id = ?",
                (lead_id,),
            )
            c.execute(
                "UPDATE outbox SET status = 'cancelled' WHERE lead_id = ? AND status = 'queued'",
                (lead_id,),
            )
            add_event(lead_id, "opt_out", "whatsapp", reason, conn=c)


# ---- jobs ----

def create_job(query, city, niche, product, source, max_results,
               area="", min_rating=None, min_reviews=0, has_phone_only=False,
               number_type="all", country="BD", product_type="",
               areas=""):
    with _LOCK:
        with _conn() as c:
            cur = c.execute(
                "INSERT INTO jobs (query, city, niche, product, source,"
                " max_results, area, min_rating, min_reviews, has_phone_only,"
                " number_type, country, product_type, areas)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (query, city, niche, product, source, max_results, area,
                 min_rating, min_reviews, 1 if has_phone_only else 0,
                 number_type or "all", country_code(country),
                 product_type or "", areas or ""),
            )
            return cur.lastrowid


def update_job(job_id, **kw):
    sets = ", ".join(f"{k} = ?" for k in kw)
    with _LOCK:
        with _conn() as c:
            c.execute(f"UPDATE jobs SET {sets} WHERE id = ?", (*kw.values(), job_id))


def append_job_log(job_id, line):
    with _LOCK:
        with _conn() as c:
            c.execute(
                "UPDATE jobs SET log = log || ? WHERE id = ?",
                (line + "\n", job_id),
            )


def get_job(job_id):
    with _LOCK:
        with _conn() as c:
            row = c.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            return dict(row) if row else None


def list_jobs(limit=20):
    with _LOCK:
        with _conn() as c:
            return [
                dict(r)
                for r in c.execute(
                    "SELECT * FROM jobs ORDER BY id DESC LIMIT ?", (limit,)
                )
            ]


def get_running_job():
    with _LOCK:
        with _conn() as c:
            row = c.execute(
                "SELECT * FROM jobs WHERE status = 'running' ORDER BY id DESC LIMIT 1"
            ).fetchone()
            return dict(row) if row else None


# ---- outbox ----

def enqueue_whatsapp(lead_id, template, params):
    with _LOCK:
        with _conn() as c:
            lead = c.execute(
                "SELECT status, phone_normalized FROM leads WHERE id = ?", (lead_id,)
            ).fetchone()
            if not lead or lead["status"] == "opted_out" or not lead["phone_normalized"]:
                return None
            held = 1 if get_setting("wa_require_approval") == "1" else 0
            cur = c.execute(
                "INSERT INTO outbox (lead_id, template, params_json, held)"
                " VALUES (?,?,?,?)",
                (lead_id, template, json.dumps(params), held),
            )
            return cur.lastrowid


def list_outbox(limit=100):
    with _LOCK:
        with _conn() as c:
            return [
                dict(r)
                for r in c.execute(
                    "SELECT o.*, l.business_name, l.phone_normalized,"
                    " l.city FROM outbox o"
                    " JOIN leads l ON l.id = o.lead_id ORDER BY o.id DESC LIMIT ?",
                    (limit,),
                )
            ]


def cancel_outbox(outbox_id):
    """Queued -> cancelled (never sent). Returns True when it changed."""
    with _LOCK:
        with _conn() as c:
            cur = c.execute(
                "UPDATE outbox SET status='cancelled' WHERE id=? AND status='queued'",
                (outbox_id,),
            )
            return cur.rowcount > 0


def retry_outbox(outbox_id):
    """Failed/cancelled -> queued again. Returns True when it changed."""
    with _LOCK:
        with _conn() as c:
            cur = c.execute(
                "UPDATE outbox SET status='queued', error=NULL, next_try_at=NULL"
                " WHERE id=? AND status IN ('failed','cancelled')",
                (outbox_id,),
            )
            return cur.rowcount > 0


def count_outbox(status=None):
    with _LOCK:
        with _conn() as c:
            if status:
                row = c.execute("SELECT COUNT(*) n FROM outbox WHERE status = ?",
                                (status,)).fetchone()
            else:
                row = c.execute("SELECT COUNT(*) n FROM outbox").fetchone()
            return row["n"]


# ---- niches (saved search presets) ----

def save_niche(d):
    """Save (or replace) a niche preset. d has the scrape-form fields.
    Returns the niche id, or None when there is no name/query to save."""
    name = (d.get("name") or d.get("niche") or d.get("query") or "").strip()
    query = (d.get("query") or "").strip()
    if not name or not query:
        return None
    with _LOCK:
        with _conn() as c:
            cur = c.execute(
                "INSERT INTO niches (name, query, city, area, niche, product,"
                " source, max_results, min_rating, min_reviews,"
                " has_phone_only, number_type)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(name) DO UPDATE SET query = excluded.query,"
                " city = excluded.city, area = excluded.area,"
                " niche = excluded.niche, product = excluded.product,"
                " source = excluded.source,"
                " max_results = excluded.max_results,"
                " min_rating = excluded.min_rating,"
                " min_reviews = excluded.min_reviews,"
                " has_phone_only = excluded.has_phone_only,"
                " number_type = excluded.number_type",
                (name, query, d.get("city") or "", d.get("area") or "",
                 d.get("niche") or "", d.get("product") or "",
                 d.get("source") or "maps", int(d.get("max_results") or 100),
                 d.get("min_rating"),
                 int(d.get("min_reviews") or 0),
                 1 if d.get("has_phone_only", True) else 0,
                 d.get("number_type") or "all"),
            )
            row = c.execute("SELECT id FROM niches WHERE name = ?",
                            (name,)).fetchone()
            return row["id"]


def list_niches():
    with _LOCK:
        with _conn() as c:
            return [dict(r) for r in c.execute(
                "SELECT * FROM niches ORDER BY name")]


def get_niche(niche_id):
    with _LOCK:
        with _conn() as c:
            row = c.execute("SELECT * FROM niches WHERE id = ?",
                            (niche_id,)).fetchone()
            return dict(row) if row else None


def delete_niche(niche_id):
    with _LOCK:
        with _conn() as c:
            c.execute("DELETE FROM niches WHERE id = ?", (niche_id,))


# ---- settings ----

DEFAULTS = {
    "wa_provider": "waha",
    "wa_gateway_url": "http://127.0.0.1:8091",
    "wa_waha_url": "http://127.0.0.1:3000",
    "wa_waha_api_key": "",
    "wa_waha_session": "default",
    "wa_gap": "random",
    "wa_baileys_text": "Hello {name}! This is Hridoy from Utility BD. We make"
                       " software for shops and pharmacies in Bangladesh"
                       " (Pharmacy OS, Studio OS, FixPoint)."
                       " Would you like a quick demo?",
    "wa_phone_number_id": "",
    "wa_token": "",
    "wa_template": "hello_world",
    "wa_daily_cap": "50",
    "wa_delay_seconds": "45",
    "wa_verify_token": "leadcrm-verify",
    "wa_require_approval": "0",
    "google_places_api_key": "",
}


def get_setting(key):
    with _LOCK:
        with _conn() as c:
            row = c.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            if row:
                return row["value"]
            return DEFAULTS.get(key, "")


def set_setting(key, value):
    with _LOCK:
        with _conn() as c:
            c.execute(
                "INSERT INTO settings (key, value) VALUES (?,?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, str(value)),
            )


def get_all_settings():
    return {k: get_setting(k) for k in DEFAULTS}


# ---- messages (inbox threads) ----

def save_message(lead_id, direction, body, wa_message_id=None,
                 status="sent", channel="waha"):
    """Save one chat message (in or out). Returns the message id."""
    with _LOCK:
        with _conn() as c:
            cur = c.execute(
                "INSERT INTO messages (lead_id, direction, body,"
                " wa_message_id, status, channel) VALUES (?,?,?,?,?,?)",
                (lead_id, direction, body or "", wa_message_id,
                 status, channel),
            )
            return cur.lastrowid


def list_all_messages(limit=5000):
    """Every message, newest last, with the lead's name + phone — the
    Inbox export. Backend-agnostic (plain JOIN, no date functions)."""
    with _LOCK:
        with _conn() as c:
            return [
                dict(r)
                for r in c.execute(
                    "SELECT m.*, l.business_name, l.phone_raw"
                    " FROM messages m LEFT JOIN leads l"
                    " ON l.id = m.lead_id"
                    " ORDER BY m.id ASC LIMIT ?",
                    (int(limit),),
                )
            ]


def list_messages(lead_id, limit=100):
    with _LOCK:
        with _conn() as c:
            return [
                dict(r)
                for r in c.execute(
                    "SELECT * FROM messages WHERE lead_id = ?"
                    " ORDER BY id ASC LIMIT ?",
                    (lead_id, int(limit)),
                )
            ]


def list_threads(outcome="", search="", limit=100):
    """Inbox threads: one row per lead that has messages, newest first.

    Each row carries the lead, its last message and when it arrived.
    """
    with _LOCK:
        with _conn() as c:
            q = (
                "SELECT l.*, m.body AS last_body, m.direction AS last_direction,"
                " m.created_at AS last_at, m.id AS last_msg_id,"
                " (SELECT COUNT(*) FROM messages m2 WHERE m2.lead_id = l.id"
                "  AND m2.direction = 'in') AS inbound_count"
                " FROM leads l"
                " JOIN messages m ON m.id = ("
                "   SELECT MAX(id) FROM messages WHERE lead_id = l.id)"
                " WHERE 1=1"
            )
            args = []
            if outcome:
                q += " AND l.outcome = ?"
                args.append(outcome)
            if search:
                q += (" AND (l.business_name LIKE ? OR l.phone_raw LIKE ?"
                      " OR m.body LIKE ?)")
                args += [f"%{search}%"] * 3
            q += " ORDER BY m.id DESC LIMIT ?"
            args.append(int(limit))
            return [dict(r) for r in c.execute(q, args)]


def mark_message_status(wa_message_id, status):
    """Delivery/read update from a webhook ack. Returns True when a
    message (and its outbox row, if any) was updated."""
    if not wa_message_id:
        return False
    with _LOCK:
        with _conn() as c:
            cur = c.execute(
                "UPDATE messages SET status = ? WHERE wa_message_id = ?"
                " AND direction = 'out'",
                (status, wa_message_id),
            )
            changed = cur.rowcount > 0
            c.execute(
                "UPDATE outbox SET status = 'sent' WHERE wa_message_id = ?"
                " AND status = 'queued'",
                (wa_message_id,),
            )
            return changed


def find_lead_by_phone(phone_normalized):
    with _LOCK:
        with _conn() as c:
            row = c.execute(
                "SELECT * FROM leads WHERE phone_normalized = ?",
                (phone_normalized,)).fetchone()
            return dict(row) if row else None


# ---- broadcasts ----

def create_broadcast(name, template, niche="", audience=0):
    with _LOCK:
        with _conn() as c:
            cur = c.execute(
                "INSERT INTO broadcasts (name, template, niche, audience)"
                " VALUES (?,?,?,?)",
                (name, template, niche or "", int(audience or 0)),
            )
            return cur.lastrowid


def list_broadcasts(limit=20):
    with _LOCK:
        with _conn() as c:
            return [
                dict(r)
                for r in c.execute(
                    "SELECT b.*, "
                    "(SELECT COUNT(*) FROM outbox o WHERE o.broadcast_id = b.id"
                    "  AND o.status = 'sent') AS sent,"
                    "(SELECT COUNT(*) FROM outbox o WHERE o.broadcast_id = b.id"
                    "  AND o.status = 'failed') AS failed,"
                    "(SELECT COUNT(*) FROM outbox o WHERE o.broadcast_id = b.id"
                    "  AND o.status = 'queued') AS queued,"
                    "(SELECT COUNT(*) FROM messages m"
                    "  JOIN outbox o ON o.wa_message_id = m.wa_message_id"
                    "  WHERE o.broadcast_id = b.id AND m.status = 'delivered') AS delivered,"
                    "(SELECT COUNT(*) FROM messages m"
                    "  JOIN outbox o ON o.wa_message_id = m.wa_message_id"
                    "  WHERE o.broadcast_id = b.id AND m.status = 'read') AS read_count"
                    " FROM broadcasts b ORDER BY b.id DESC LIMIT ?",
                    (int(limit),),
                )
            ]


def get_broadcast(broadcast_id):
    with _LOCK:
        with _conn() as c:
            row = c.execute("SELECT * FROM broadcasts WHERE id = ?",
                            (broadcast_id,)).fetchone()
            return dict(row) if row else None


def enqueue_broadcast(broadcast_id, lead_ids, template):
    """Queue one outbox row per lead for a broadcast. Returns how many
    were queued (opted-out / phoneless leads are skipped)."""
    queued = 0
    for lead_id in lead_ids:
        lead, _ = get_lead(lead_id)
        if not lead:
            continue
        qid = enqueue_whatsapp(lead_id, template, [lead["business_name"]])
        if qid:
            with _LOCK:
                with _conn() as c:
                    c.execute(
                        "UPDATE outbox SET broadcast_id = ? WHERE id = ?",
                        (broadcast_id, qid),
                    )
            queued += 1
    return queued


def stop_broadcast(broadcast_id):
    """Cancel the broadcast's queued rows; mark it stopped."""
    with _LOCK:
        with _conn() as c:
            c.execute(
                "UPDATE outbox SET status = 'cancelled'"
                " WHERE broadcast_id = ? AND status = 'queued'",
                (broadcast_id,),
            )
            c.execute(
                "UPDATE broadcasts SET status = 'stopped' WHERE id = ?",
                (broadcast_id,),
            )


def finish_broadcast_if_done(broadcast_id):
    """Mark a running broadcast done once nothing is queued anymore."""
    with _LOCK:
        with _conn() as c:
            row = c.execute(
                "SELECT COUNT(*) n FROM outbox"
                " WHERE broadcast_id = ? AND status = 'queued'",
                (broadcast_id,)).fetchone()
            if row and row["n"] == 0:
                c.execute(
                    "UPDATE broadcasts SET status = 'done' WHERE id = ?"
                    " AND status = 'running'",
                    (broadcast_id,),
                )


# ---- automations ----

AUTOMATION_TRIGGERS = ["inbound_message", "new_lead", "keyword"]
AUTOMATION_ACTIONS = ["reply_template", "set_status", "add_tag"]


def list_automations(active_only=False):
    with _LOCK:
        with _conn() as c:
            q = "SELECT * FROM automations"
            if active_only:
                q += " WHERE active = 1"
            q += " ORDER BY id"
            return [dict(r) for r in c.execute(q)]


def add_automation(name, trigger, keyword="", template="",
                   action="reply_template", action_value=""):
    name = (name or "").strip()
    if not name or trigger not in AUTOMATION_TRIGGERS:
        return None
    if action not in AUTOMATION_ACTIONS:
        return None
    with _LOCK:
        with _conn() as c:
            cur = c.execute(
                "INSERT INTO automations (name, trigger, keyword, template,"
                " action, action_value) VALUES (?,?,?,?,?,?)",
                (name, trigger, (keyword or "").strip(),
                 (template or "").strip(), action, (action_value or "").strip()),
            )
            return cur.lastrowid


def delete_automation(automation_id):
    with _LOCK:
        with _conn() as c:
            c.execute("DELETE FROM automations WHERE id = ?", (automation_id,))


def set_automation_active(automation_id, active):
    with _LOCK:
        with _conn() as c:
            c.execute("UPDATE automations SET active = ? WHERE id = ?",
                      (1 if active else 0, automation_id))


# ---- analytics ----

def get_analytics():
    """The numbers the Analytics page shows."""
    with _LOCK:
        with _conn() as c:
            recipients = c.execute(
                "SELECT COUNT(*) n FROM leads WHERE phone_normalized IS NOT NULL"
            ).fetchone()["n"]
            sent = c.execute(
                "SELECT COUNT(*) n FROM messages WHERE direction = 'out'"
            ).fetchone()["n"]
            delivered = c.execute(
                "SELECT COUNT(*) n FROM messages WHERE direction = 'out'"
                " AND status IN ('delivered','read')"
            ).fetchone()["n"]
            read = c.execute(
                "SELECT COUNT(*) n FROM messages WHERE direction = 'out'"
                " AND status = 'read'"
            ).fetchone()["n"]
            replied = c.execute(
                "SELECT COUNT(*) n FROM messages WHERE direction = 'in'"
            ).fetchone()["n"]
            converted = c.execute(
                "SELECT COUNT(*) n FROM leads WHERE outcome = 'converted'"
            ).fetchone()["n"]
            by_outcome = {
                r["outcome"]: r["n"]
                for r in c.execute(
                    "SELECT outcome, COUNT(*) n FROM leads GROUP BY outcome")
            }
            by_stage = {
                r["pipeline_stage"]: r["n"]
                for r in c.execute(
                    "SELECT pipeline_stage, COUNT(*) n FROM leads"
                    " GROUP BY pipeline_stage")
            }
    return {"recipients": recipients, "sent": sent, "delivered": delivered,
            "read": read, "replied": replied, "converted": converted,
            "by_outcome": by_outcome, "by_stage": by_stage}


def get_messages_by_day(days=14):
    """[(date, sent, replied)] for the last N days, zero-filled."""
    from datetime import date, timedelta
    days = int(days)
    with _LOCK:
        with _conn() as c:
            if _db.backend() == "postgres":
                q = ("SELECT created_at::date AS d, direction, COUNT(*) n"
                     " FROM messages"
                     " WHERE created_at >= CURRENT_DATE - (%s)::interval"
                     " GROUP BY d, direction")
            else:
                q = ("SELECT date(created_at) d, direction, COUNT(*) n"
                     " FROM messages"
                     " WHERE created_at >= date('now', ?) GROUP BY d, direction")
            rows = {(r["d"], r["direction"]): r["n"]
                    for r in c.execute(q, (f"-{days} days",))}
    out = []
    today = date.today()
    for i in range(days - 1, -1, -1):
        d = (today - timedelta(days=i)).isoformat()
        out.append((d, rows.get((d, "out"), 0), rows.get((d, "in"), 0)))
    return out


def approve_outbox(outbox_id):
    with _LOCK:
        with _conn() as c:
            cur = c.execute(
                "UPDATE outbox SET held = 0 WHERE id = ?"
                " AND status = 'queued' AND held = 1", (outbox_id,))
            return cur.rowcount > 0


def approve_all_held():
    with _LOCK:
        with _conn() as c:
            cur = c.execute(
                "UPDATE outbox SET held = 0"
                " WHERE status = 'queued' AND held = 1")
            return cur.rowcount


def enrich_lead(lead_id):
    from .enrich import enrich_website
    lead, _ = get_lead(lead_id)
    if not lead or not lead.get("website"):
        return None
    found = enrich_website(lead["website"])
    merged = dict(lead)
    for k, v in found.items():
        if v not in (None, "", []):
            merged[k] = v
    merged["signals"] = _signals_text({"signals": found.get("signals")},
                                      lead.get("signals") or "")
    score, tier, reason = score_lead(merged)
    with _LOCK:
        with _conn() as c:
            c.execute(
                "UPDATE leads SET email = CASE WHEN email=''"
                " THEN ? ELSE email END, email_source = ?,"
                " email_mx_ok = ?, owner_name = CASE WHEN owner_name=''"
                " THEN ? ELSE owner_name END, owner_source = ?,"
                " social_links = CASE WHEN social_links=''"
                " THEN ? ELSE social_links END, signals = ?, score = ?,"
                " score_tier = ?, score_reason = ?,"
                " updated_at = datetime('now') WHERE id = ?",
                (found["email"], found["email_source"],
                 found["email_mx_ok"], found["owner_name"],
                 found["owner_source"], found["social_links"],
                 merged["signals"], score, tier, reason, lead_id))
    add_event(lead_id, "enriched", "web", found["email"] or "")
    return found
