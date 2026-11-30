"""Copy the SQLite data (data/leads.db) into the Postgres database.
"""
import sqlite3

TABLES = ["leads", "lead_events", "jobs", "outbox", "templates",
          "niches", "settings", "messages", "broadcasts", "automations"]


def copy_sqlite_to_postgres(sqlite_path, pg_conn):
    counts = {}
    src = sqlite3.connect(str(sqlite_path))
    src.row_factory = sqlite3.Row
    cur = pg_conn.cursor()
    for table in TABLES:
        try:
            rows = [dict(r) for r in src.execute(f"SELECT * FROM {table}")]
        except sqlite3.OperationalError:
            counts[table] = 0 
            continue
        if not rows:
            counts[table] = 0
            continue
        cols = list(rows[0].keys())
        col_list = ", ".join(f'"{c}"' for c in cols)
        placeholders = ", ".join(["%s"] * len(cols))
        n = 0
        for row in rows:
            vals = [row[c] for c in cols]
            cur.execute(
                f'INSERT INTO "{table}" ({col_list}) VALUES ({placeholders})'
                " ON CONFLICT DO NOTHING",
                vals,
            )
            n += cur.rowcount
        counts[table] = n
    pg_conn.commit()
    src.close()



    for table in TABLES:
        if table == "settings":
            continue
        cur.execute(
            "SELECT setval(pg_get_serial_sequence(%s, 'id'),"
            " COALESCE((SELECT MAX(id) FROM " + table + "), 1))",
            (table,),
        )
    pg_conn.commit()
    cur.close()
    return counts
