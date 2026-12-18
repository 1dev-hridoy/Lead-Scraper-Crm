"""Database backend: SQLite (default) or Postgres..
"""
import json
import os
import re
import threading
from pathlib import Path



ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.json"
DB_PATH = ROOT / "data" / "leads.db"

_ID_TABLES = {"leads", "lead_events", "jobs", "outbox", "templates",
              "niches", "messages", "broadcasts", "automations"}
_INSERT_RE = re.compile(r"\s*INSERT\s+INTO\s+(\w+)", re.IGNORECASE)




def database_url():
    """The Postgres URL, or '' when the app should use SQLite."""
    url = (os.environ.get("LEADCRM_DATABASE_URL") or "").strip()
    if url:
        return url
    try:
        cfg = json.loads(CONFIG_PATH.read_text())
        url = (cfg.get("database_url") or "").strip()
        if url:
            return url
    except Exception:
        pass
    return ""




def backend():
    
    if os.environ.get("LEADCRM_BACKEND") == "sqlite":
        return "sqlite"
    url = database_url()
    if url.startswith(("postgres://", "postgresql://")):
        return "postgres"
    return "sqlite"


def load_config():
    """config.json as a dict ({} when it does not exist)."""
    try:
        return json.loads(CONFIG_PATH.read_text())
    except Exception:
        return {}


def save_config(cfg):
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2) + "\n")




class _PGCursor:
    """Wraps a psycopg cursor so it looks like a sqlite3 cursor."""

    def __init__(self, cur, lastrowid=None):
        self._cur = cur
        self._lastrowid = lastrowid

    @property
    def lastrowid(self):
        return self._lastrowid

    @property
    def rowcount(self):
        return self._cur.rowcount

    def fetchone(self):
        return _convert_row(self._cur.fetchone())

    def fetchall(self):
        return [_convert_row(r) for r in self._cur.fetchall()]

    def __iter__(self):

        return iter(self.fetchall())

    def close(self):
        self._cur.close()


def _convert_row(row):
    """Postgres returns datetimes; the app expects ISO strings (like SQLite)."""
    if row is None:
        return None
    out = {}
    for k, v in row.items():
        if hasattr(v, "isoformat"):
            out[k] = v.isoformat()
        else:
            out[k] = v
    return out


class PGConn:
    """Wraps a psycopg connection so it looks like a sqlite3 connection."""

    def __init__(self, raw):
        self._raw = raw

    def execute(self, sql, params=()):
        sql2 = sql.replace("?", "%s").replace("datetime('now')", "now()")
        cur = self._raw.cursor()
        lastrowid = None
        m = _INSERT_RE.match(sql2)
        if m and m.group(1).lower() in _ID_TABLES:
            sql2 = sql2.rstrip().rstrip(";") + " RETURNING id"
            cur.execute(sql2, params or ())
            row = cur.fetchone()
            if row:
                lastrowid = row["id"]
        else:
            cur.execute(sql2, params or ())
        return _PGCursor(cur, lastrowid)

    def executescript(self, script):
        cur = self._raw.cursor()
        for stmt in script.split(";"):
            stmt = stmt.strip()
            if stmt:
                cur.execute(stmt.replace("?", "%s")
                            .replace("datetime('now')", "now()"))
        cur.close()

    def commit(self):
        self._raw.commit()

    def rollback(self):
        self._raw.rollback()

    def close(self):
        self._raw.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self._raw.commit()
        else:
            self._raw.rollback()
        return False


def connect(db_path=None):
    """One connection. SQLite: the file. Postgres: psycopg + wrapper.

    db_path overrides the SQLite file (the tests point it at a temp
    file); Postgres always uses the configured URL.
    """
    if backend() == "postgres":
        import psycopg
        from psycopg.rows import dict_row
        raw = psycopg.connect(database_url(), row_factory=dict_row)
        return PGConn(raw)
    import sqlite3
    path = Path(db_path) if db_path is not None else DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(path), check_same_thread=False, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA foreign_keys=ON")
    return c


def integrity_error():
    """The IntegrityError class for the active backend (for except clauses)."""
    if backend() == "postgres":
        import psycopg
        return psycopg.IntegrityError
    import sqlite3
    return sqlite3.IntegrityError


# --- schema ---------------------------------------------------------------


SCHEMA_SQLITE = """
CREATE TABLE IF NOT EXISTS leads (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    business_name    TEXT NOT NULL,
    phone_raw        TEXT,
    phone_normalized TEXT UNIQUE,
    email            TEXT,
    website          TEXT,
    category         TEXT,
    address          TEXT,
    city             TEXT,
    niche            TEXT,
    product_interest TEXT,
    rating           REAL,
    review_count     INTEGER DEFAULT 0,
    source           TEXT NOT NULL DEFAULT 'maps-scrape',
    status           TEXT NOT NULL DEFAULT 'new'
                     CHECK (status IN ('new','contacted','replied','qualified','dead','opted_out')),
    contact_attempts INTEGER NOT NULL DEFAULT 0,
    last_contacted_at TEXT,
    first_seen       TEXT NOT NULL DEFAULT (datetime('now')),
    last_seen        TEXT NOT NULL DEFAULT (datetime('now')),
    has_whatsapp     INTEGER,
    notes            TEXT DEFAULT '',
    tags             TEXT DEFAULT '',
    pipeline_stage   TEXT NOT NULL DEFAULT 'new'
                     CHECK (pipeline_stage IN ('new','contacted','replied','qualified','converted','closed','wont_take')),
    outcome          TEXT NOT NULL DEFAULT ''
                     CHECK (outcome IN ('','converted','closed','wont_take')),
    created_at       TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at       TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS leads_status_idx ON leads (status);
CREATE INDEX IF NOT EXISTS leads_niche_idx  ON leads (niche, status);
CREATE INDEX IF NOT EXISTS leads_stage_idx  ON leads (pipeline_stage);

CREATE TABLE IF NOT EXISTS lead_events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id    INTEGER NOT NULL REFERENCES leads (id) ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    channel    TEXT,
    body       TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS lead_events_lead_idx ON lead_events (lead_id, created_at);

CREATE TABLE IF NOT EXISTS jobs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    query        TEXT NOT NULL,
    city         TEXT,
    niche        TEXT,
    product      TEXT,
    source       TEXT NOT NULL DEFAULT 'maps',
    max_results  INTEGER NOT NULL DEFAULT 100,
    status       TEXT NOT NULL DEFAULT 'running'
                 CHECK (status IN ('running','stopped','done','error')),
    found        INTEGER NOT NULL DEFAULT 0,
    saved        INTEGER NOT NULL DEFAULT 0,
    number_type  TEXT NOT NULL DEFAULT 'all',
    log          TEXT DEFAULT '',
    error        TEXT,
    started_at   TEXT NOT NULL DEFAULT (datetime('now')),
    finished_at  TEXT
);


CREATE TABLE IF NOT EXISTS broadcasts (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    name         TEXT NOT NULL,
    template     TEXT NOT NULL,
    niche        TEXT NOT NULL DEFAULT '',
    audience     INTEGER NOT NULL DEFAULT 0,
    status       TEXT NOT NULL DEFAULT 'running'
                 CHECK (status IN ('running','done','stopped')),
    created_at   TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS outbox (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id     INTEGER NOT NULL REFERENCES leads (id) ON DELETE CASCADE,
    template    TEXT NOT NULL,
    params_json TEXT DEFAULT '[]',
    status      TEXT NOT NULL DEFAULT 'queued'
                CHECK (status IN ('queued','sent','failed','cancelled')),
    attempts    INTEGER NOT NULL DEFAULT 0,
    next_try_at TEXT,
    error       TEXT,
    wa_message_id TEXT,
    broadcast_id INTEGER REFERENCES broadcasts (id) ON DELETE SET NULL,
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    sent_at     TEXT
);
CREATE INDEX IF NOT EXISTS outbox_status_idx ON outbox (status, created_at);
CREATE INDEX IF NOT EXISTS outbox_wa_idx ON outbox (wa_message_id);

CREATE TABLE IF NOT EXISTS templates (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL UNIQUE,
    body       TEXT NOT NULL,
    niche      TEXT NOT NULL DEFAULT '',
    active     INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS niches (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    name           TEXT NOT NULL UNIQUE,
    query          TEXT NOT NULL,
    city           TEXT DEFAULT '',
    area           TEXT DEFAULT '',
    niche          TEXT DEFAULT '',
    product        TEXT DEFAULT '',
    source         TEXT NOT NULL DEFAULT 'maps',
    max_results    INTEGER NOT NULL DEFAULT 100,
    min_rating     REAL,
    min_reviews    INTEGER NOT NULL DEFAULT 0,
    has_phone_only INTEGER NOT NULL DEFAULT 1,
    number_type    TEXT NOT NULL DEFAULT 'all',
    created_at     TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS messages (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id       INTEGER NOT NULL REFERENCES leads (id) ON DELETE CASCADE,
    direction     TEXT NOT NULL CHECK (direction IN ('in','out')),
    body          TEXT NOT NULL DEFAULT '',
    wa_message_id TEXT,
    status        TEXT NOT NULL DEFAULT 'sent'
                  CHECK (status IN ('queued','sent','delivered','read','failed')),
    channel       TEXT NOT NULL DEFAULT 'waha',
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS messages_lead_idx ON messages (lead_id, created_at);
CREATE INDEX IF NOT EXISTS messages_wa_idx ON messages (wa_message_id);


CREATE TABLE IF NOT EXISTS automations (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    name         TEXT NOT NULL,
    trigger      TEXT NOT NULL
                 CHECK (trigger IN ('inbound_message','new_lead','keyword')),
    keyword      TEXT NOT NULL DEFAULT '',
    template     TEXT NOT NULL DEFAULT '',
    action       TEXT NOT NULL DEFAULT 'reply_template'
                 CHECK (action IN ('reply_template','set_status','add_tag')),
    action_value TEXT NOT NULL DEFAULT '',
    active       INTEGER NOT NULL DEFAULT 1,
    created_at   TEXT NOT NULL DEFAULT (datetime('now'))
);
"""




# postgres schema same tables, native types.
SCHEMA_PG = """
CREATE TABLE IF NOT EXISTS leads (
    id               INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    business_name    TEXT NOT NULL,
    phone_raw        TEXT,
    phone_normalized TEXT UNIQUE,
    email            TEXT,
    website          TEXT,
    category         TEXT,
    address          TEXT,
    city             TEXT,
    niche            TEXT,
    product_interest TEXT,
    rating           DOUBLE PRECISION,
    review_count     INTEGER DEFAULT 0,
    source           TEXT NOT NULL DEFAULT 'maps-scrape',
    status           TEXT NOT NULL DEFAULT 'new'
                     CHECK (status IN ('new','contacted','replied','qualified','dead','opted_out')),
    contact_attempts INTEGER NOT NULL DEFAULT 0,
    last_contacted_at TIMESTAMPTZ,
    first_seen       TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen        TIMESTAMPTZ NOT NULL DEFAULT now(),
    has_whatsapp     INTEGER,
    notes            TEXT DEFAULT '',
    tags             TEXT DEFAULT '',
    pipeline_stage   TEXT NOT NULL DEFAULT 'new'
                     CHECK (pipeline_stage IN ('new','contacted','replied','qualified','converted','closed','wont_take')),
    outcome          TEXT NOT NULL DEFAULT ''
                     CHECK (outcome IN ('','converted','closed','wont_take')),
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS leads_status_idx ON leads (status);
CREATE INDEX IF NOT EXISTS leads_niche_idx  ON leads (niche, status);
CREATE INDEX IF NOT EXISTS leads_stage_idx  ON leads (pipeline_stage);

CREATE TABLE IF NOT EXISTS lead_events (
    id         INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    lead_id    INTEGER NOT NULL REFERENCES leads (id) ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    channel    TEXT,
    body       TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS lead_events_lead_idx ON lead_events (lead_id, created_at);

CREATE TABLE IF NOT EXISTS jobs (
    id           INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    query        TEXT NOT NULL,
    city         TEXT,
    niche        TEXT,
    product      TEXT,
    source       TEXT NOT NULL DEFAULT 'maps',
    max_results  INTEGER NOT NULL DEFAULT 100,
    status       TEXT NOT NULL DEFAULT 'running'
                 CHECK (status IN ('running','stopped','done','error')),
    found        INTEGER NOT NULL DEFAULT 0,
    saved        INTEGER NOT NULL DEFAULT 0,
    number_type  TEXT NOT NULL DEFAULT 'all',
    log          TEXT DEFAULT '',
    error        TEXT,
    started_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at  TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS broadcasts (
    id           INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    name         TEXT NOT NULL,
    template     TEXT NOT NULL,
    niche        TEXT NOT NULL DEFAULT '',
    audience     INTEGER NOT NULL DEFAULT 0,
    status       TEXT NOT NULL DEFAULT 'running'
                 CHECK (status IN ('running','done','stopped')),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS outbox (
    id          INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    lead_id     INTEGER NOT NULL REFERENCES leads (id) ON DELETE CASCADE,
    template    TEXT NOT NULL,
    params_json TEXT DEFAULT '[]',
    status      TEXT NOT NULL DEFAULT 'queued'
                CHECK (status IN ('queued','sent','failed','cancelled')),
    attempts    INTEGER NOT NULL DEFAULT 0,
    next_try_at TIMESTAMPTZ,
    error       TEXT,
    wa_message_id TEXT,
    broadcast_id INTEGER REFERENCES broadcasts (id) ON DELETE SET NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    sent_at     TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS outbox_status_idx ON outbox (status, created_at);
CREATE INDEX IF NOT EXISTS outbox_wa_idx ON outbox (wa_message_id);

CREATE TABLE IF NOT EXISTS templates (
    id         INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    name       TEXT NOT NULL UNIQUE,
    body       TEXT NOT NULL,
    niche      TEXT NOT NULL DEFAULT '',
    active     INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS niches (
    id             INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    name           TEXT NOT NULL UNIQUE,
    query          TEXT NOT NULL,
    city           TEXT DEFAULT '',
    area           TEXT DEFAULT '',
    niche          TEXT DEFAULT '',
    product        TEXT DEFAULT '',
    source         TEXT NOT NULL DEFAULT 'maps',
    max_results    INTEGER NOT NULL DEFAULT 100,
    min_rating     DOUBLE PRECISION,
    min_reviews    INTEGER NOT NULL DEFAULT 0,
    has_phone_only INTEGER NOT NULL DEFAULT 1,
    number_type    TEXT NOT NULL DEFAULT 'all',
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS messages (
    id            INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    lead_id       INTEGER NOT NULL REFERENCES leads (id) ON DELETE CASCADE,
    direction     TEXT NOT NULL CHECK (direction IN ('in','out')),
    body          TEXT NOT NULL DEFAULT '',
    wa_message_id TEXT,
    status        TEXT NOT NULL DEFAULT 'sent'
                  CHECK (status IN ('queued','sent','delivered','read','failed')),
    channel       TEXT NOT NULL DEFAULT 'waha',
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS messages_lead_idx ON messages (lead_id, created_at);
CREATE INDEX IF NOT EXISTS messages_wa_idx ON messages (wa_message_id);

CREATE TABLE IF NOT EXISTS automations (
    id           INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    name         TEXT NOT NULL,
    trigger      TEXT NOT NULL
                 CHECK (trigger IN ('inbound_message','new_lead','keyword')),
    keyword      TEXT NOT NULL DEFAULT '',
    template     TEXT NOT NULL DEFAULT '',
    action       TEXT NOT NULL DEFAULT 'reply_template'
                 CHECK (action IN ('reply_template','set_status','add_tag')),
    action_value TEXT NOT NULL DEFAULT '',
    active       INTEGER NOT NULL DEFAULT 1,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


MIGRATION_COLUMNS = [
    ("jobs", "area", "TEXT DEFAULT ''"),
    ("jobs", "min_rating", "DOUBLE PRECISION"),
    ("jobs", "min_reviews", "INTEGER DEFAULT 0"),
    ("jobs", "has_phone_only", "INTEGER DEFAULT 0"),
    ("jobs", "skipped", "INTEGER DEFAULT 0"),
    ("jobs", "number_type", "TEXT NOT NULL DEFAULT 'all'"),
    ("leads", "has_whatsapp", "INTEGER"),
    ("leads", "tags", "TEXT DEFAULT ''"),
    ("leads", "pipeline_stage",
     "TEXT NOT NULL DEFAULT 'new'"),
    ("leads", "outcome", "TEXT NOT NULL DEFAULT ''"),
    ("outbox", "wa_message_id", "TEXT"),
    ("outbox", "broadcast_id", "INTEGER"),
    ("templates", "niche", "TEXT NOT NULL DEFAULT ''"),
    ("leads", "country", "TEXT DEFAULT 'BD'"),
    ("leads", "product_type", "TEXT DEFAULT ''"),
    ("leads", "latitude", "DOUBLE PRECISION"),
    ("leads", "longitude", "DOUBLE PRECISION"),
    ("leads", "hours", "TEXT DEFAULT ''"),
    ("leads", "email_source", "TEXT DEFAULT ''"),
    ("leads", "email_mx_ok", "INTEGER"),
    ("leads", "owner_name", "TEXT DEFAULT ''"),
    ("leads", "owner_source", "TEXT DEFAULT ''"),
    ("leads", "social_links", "TEXT DEFAULT ''"),
    ("leads", "signals", "TEXT DEFAULT ''"),
    ("leads", "score", "INTEGER DEFAULT 0"),
    ("leads", "score_tier", "TEXT DEFAULT 'cold'"),
    ("leads", "score_reason", "TEXT DEFAULT ''"),
    ("jobs", "country", "TEXT DEFAULT 'BD'"),
    ("jobs", "product_type", "TEXT DEFAULT ''"),
    ("jobs", "areas", "TEXT DEFAULT ''"),
    ("outbox", "held", "INTEGER NOT NULL DEFAULT 0"),
]


NEW_TABLES_SQLITE = """
CREATE TABLE IF NOT EXISTS messages (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id       INTEGER NOT NULL REFERENCES leads (id) ON DELETE CASCADE,
    direction     TEXT NOT NULL CHECK (direction IN ('in','out')),
    body          TEXT NOT NULL DEFAULT '',
    wa_message_id TEXT,
    status        TEXT NOT NULL DEFAULT 'sent'
                  CHECK (status IN ('queued','sent','delivered','read','failed')),
    channel       TEXT NOT NULL DEFAULT 'waha',
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS messages_lead_idx ON messages (lead_id, created_at);
CREATE INDEX IF NOT EXISTS messages_wa_idx ON messages (wa_message_id);
CREATE TABLE IF NOT EXISTS broadcasts (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    name         TEXT NOT NULL,
    template     TEXT NOT NULL,
    niche        TEXT NOT NULL DEFAULT '',
    audience     INTEGER NOT NULL DEFAULT 0,
    status       TEXT NOT NULL DEFAULT 'running'
                 CHECK (status IN ('running','done','stopped')),
    created_at   TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS automations (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    name         TEXT NOT NULL,
    trigger      TEXT NOT NULL
                 CHECK (trigger IN ('inbound_message','new_lead','keyword')),
    keyword      TEXT NOT NULL DEFAULT '',
    template     TEXT NOT NULL DEFAULT '',
    action       TEXT NOT NULL DEFAULT 'reply_template'
                 CHECK (action IN ('reply_template','set_status','add_tag')),
    action_value TEXT NOT NULL DEFAULT '',
    active       INTEGER NOT NULL DEFAULT 1,
    created_at   TEXT NOT NULL DEFAULT (datetime('now'))
);
"""

NEW_TABLES_PG = NEW_TABLES_SQLITE.replace(
    "INTEGER PRIMARY KEY AUTOINCREMENT",
    "INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY").replace(
    "TEXT NOT NULL DEFAULT (datetime('now'))",
    "TIMESTAMPTZ NOT NULL DEFAULT now()")



INDEX_STATEMENTS = [
    "CREATE INDEX IF NOT EXISTS leads_status_idx ON leads (status)",
    "CREATE INDEX IF NOT EXISTS leads_niche_idx ON leads (niche, status)",
    "CREATE INDEX IF NOT EXISTS leads_stage_idx ON leads (pipeline_stage)",
    "CREATE INDEX IF NOT EXISTS lead_events_lead_idx"
    " ON lead_events (lead_id, created_at)",
    "CREATE INDEX IF NOT EXISTS outbox_status_idx"
    " ON outbox (status, created_at)",
    "CREATE INDEX IF NOT EXISTS outbox_wa_idx ON outbox (wa_message_id)",
    "CREATE INDEX IF NOT EXISTS messages_lead_idx"
    " ON messages (lead_id, created_at)",
    "CREATE INDEX IF NOT EXISTS messages_wa_idx"
    " ON messages (wa_message_id)",
    "CREATE INDEX IF NOT EXISTS leads_score_idx ON leads (score DESC)",
    "CREATE INDEX IF NOT EXISTS leads_country_idx ON leads (country, score_tier)",
    "CREATE INDEX IF NOT EXISTS leads_website_idx ON leads (website)",
]


def _strip_indexes(script):
    return "\n".join(
        line for line in script.splitlines()
        if not line.strip().upper().startswith("CREATE INDEX"))


def init_schema(conn):
    """Create every table for the active backend (no indexes — see above)."""
    schema = SCHEMA_PG if backend() == "postgres" else SCHEMA_SQLITE
    conn.executescript(_strip_indexes(schema))


def migrate(conn):
    """Bring an existing database up to date: new columns + new tables,
    then the indexes (only now that every column exists)."""
    if backend() == "postgres":
        _migrate_pg(conn)
    else:
        _migrate_sqlite(conn)
    for stmt in INDEX_STATEMENTS:
        try:
            conn.execute(stmt)
        except Exception as e:  

            
            print(f"[db] skipping index (old database?): {stmt} — {e}")


def _migrate_sqlite(conn):
    for table, col, ddl in MIGRATION_COLUMNS:
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if col not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
    conn.executescript(_strip_indexes(NEW_TABLES_SQLITE))


def _migrate_pg(conn):
    for table, col, ddl in MIGRATION_COLUMNS:
        row = conn.execute(
            "SELECT 1 FROM information_schema.columns"
            " WHERE table_name = ? AND column_name = ?",
            (table, col)).fetchone()
        if not row:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
    conn.executescript(_strip_indexes(NEW_TABLES_PG))
