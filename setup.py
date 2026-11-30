import getpass
import json
import secrets
import subprocess
import sys
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))


def ask(prompt, default=""):
    show = f" [{default}]" if default else ""
    value = input(f"{prompt}{show}: ").strip()
    return value or default


def ask_secret(prompt):
    try:
        return getpass.getpass(f"{prompt}: ").strip()
    except Exception:
        return input(f"{prompt}: ").strip()


def ensure_psycopg():
    try:
        import psycopg 
        return True
    except ImportError:
        print("psycopg is not installed — installing it now…")
        try:
            subprocess.check_call(
                [sys.executable, "-m", "pip", "install",
                 "psycopg[binary]>=3.1"])
            import psycopg 
            return True
        except Exception as e: 
            print(f"Could not install psycopg: {e}")
            print("Install it by hand and run setup.py again:")
            print(f"  {sys.executable} -m pip install 'psycopg[binary]'")
            return False


def connect(**kw):
    import psycopg
    return psycopg.connect(**kw)


def main():
    print("Lead CRM — first-run setup")
    print("==========================")
    print("This sets up the Postgres database the app stores everything")
    print("in. No official Meta API is needed — WhatsApp logs in by QR")
    print("code, the same as before.")
    print()

    if not ensure_psycopg():
        return 1

    host = ask("Postgres host", "127.0.0.1")
    port = ask("Postgres port", "5432")
    admin_user = ask("Postgres admin user (can create databases)", "postgres")
    admin_pw = ask_secret(
        "Postgres admin password (empty = no password / trust auth)")
    try:
        admin = connect(host=host, port=port, user=admin_user,
                        password=admin_pw or None, dbname="postgres",
                        autocommit=True)
    except Exception as e: 
        print(f"\nCould not connect to Postgres: {e}")
        print("Check that Postgres is running and the user/password are")
        print("right, then run setup.py again.")
        return 1
    print("Connected to Postgres.")
    print()

    from psycopg import sql

    db_name = ask("Database name", "leadcrm")
    exists = admin.execute(
        "SELECT 1 FROM pg_database WHERE datname = %s",
        (db_name,)).fetchone()
    if exists:
        print(f"Database '{db_name}' already exists — it will be used.")
    else:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(
            sql.Identifier(db_name)))
        print(f"Database '{db_name}' created.")

    app_user = ask("App database user (the app logs in as this user)",
                   "leadcrm")
    if app_user == admin_user:
        app_pw = admin_pw
        print("Using the admin user as the app user.")
    else:
        user_exists = admin.execute(
            "SELECT 1 FROM pg_roles WHERE rolname = %s",
            (app_user,)).fetchone()
        app_pw = ask_secret(
            f"Password for '{app_user}' (empty = generate one)")
        if not app_pw:
            app_pw = secrets.token_urlsafe(16)
            print(f"Generated password for '{app_user}' — it is saved in")
            print("config.json (read it with: cat config.json).")
        if user_exists:
            admin.execute(sql.SQL("ALTER USER {} WITH PASSWORD {}").format(
                sql.Identifier(app_user), sql.Literal(app_pw)))
            print(f"User '{app_user}' already exists — password updated.")
        else:
            admin.execute(sql.SQL("CREATE USER {} WITH PASSWORD {}").format(
                sql.Identifier(app_user), sql.Literal(app_pw)))
            print(f"User '{app_user}' created.")
    admin.execute(sql.SQL("GRANT ALL PRIVILEGES ON DATABASE {} TO {}").format(
        sql.Identifier(db_name), sql.Identifier(app_user)))
    admin.close()

    try:
        target = connect(host=host, port=port, user=admin_user,
                         password=admin_pw or None, dbname=db_name,
                         autocommit=True)
        target.execute(sql.SQL("GRANT ALL ON SCHEMA public TO {}").format(
            sql.Identifier(app_user)))


        target.execute(sql.SQL(
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public"
            " GRANT ALL ON TABLES TO {}").format(sql.Identifier(app_user)))
        target.execute(sql.SQL(
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public"
            " GRANT ALL ON SEQUENCES TO {}").format(
                sql.Identifier(app_user)))
        target.close()
    except Exception as e:  
        print(f"(Could not set schema grants: {e} — the app may still work.)")

    print()
    print("WhatsApp settings (press Enter to keep the default — all of")
    print("these can be changed later on the app's WhatsApp page).")
    wa_provider = ask("Send messages via (waha / baileys / cloud)", "waha")
    wa_waha_url = ask("WAHA URL", "http://127.0.0.1:3000")
    wa_waha_key = ask_secret("WAHA API key (empty = none yet)")
    wa_waha_session = ask("WAHA session", "default")
    wa_gap = ask("Gap between sends (30s / 1m / 2m / 3m / 4m / 5m / random)",
                 "random")
    places_key = ask_secret("Google Places API key (optional, empty = none)")

    url = ("postgresql://{}:{}@{}:{}/{}".format(
        urllib.parse.quote(app_user), urllib.parse.quote(app_pw),
        host, port, db_name))
    config_path = ROOT / "config.json"
    config_path.write_text(json.dumps({"database_url": url}, indent=2) + "\n")

    from leadcrm import db as _db
    from leadcrm import store

    store.init_db()
    print()
    print("Tables created.")

    store.set_setting("wa_provider", wa_provider)
    store.set_setting("wa_waha_url", wa_waha_url)
    store.set_setting("wa_waha_api_key", wa_waha_key)
    store.set_setting("wa_waha_session", wa_waha_session)
    store.set_setting("wa_gap", wa_gap)
    if places_key:
        store.set_setting("google_places_api_key", places_key)

    sqlite_db = ROOT / "data" / "leads.db"
    if sqlite_db.exists():
        import sqlite3
        try:
            n_leads = sqlite3.connect(str(sqlite_db)).execute(
                "SELECT COUNT(*) FROM leads").fetchone()[0]
        except Exception:
            n_leads = 0
        if n_leads:
            answer = ask(
                f"Copy {n_leads} lead(s) from the old SQLite file"
                " into Postgres? (Y/n)", "Y")
            if answer.lower() in ("", "y", "yes"):
                from leadcrm import migrate_sqlite
                import psycopg
                pg = psycopg.connect(url)
                counts = migrate_sqlite.copy_sqlite_to_postgres(sqlite_db, pg)
                pg.close()
                done = ", ".join(f"{t}: {n}" for t, n in counts.items() if n)
                print(f"Copied — {done or 'nothing new'}.")

    with store._conn() as c:
        total = c.execute("SELECT COUNT(*) n FROM leads").fetchone()["n"]
    print()
    print(f"Done. Backend: {_db.backend()} — {total} lead(s) in Postgres.")
    print()
    print("Now run the app:")
    print("  python app.py        (or: bash run.sh)")
    print("Then open http://127.0.0.1:8090")
    print()
    print("If WAHA is the provider, scan the QR on the WhatsApp page,")
    print("then press 'Register webhook in WAHA' so replies land in")
    print("the Inbox.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
