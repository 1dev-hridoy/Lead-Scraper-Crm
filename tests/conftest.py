# Tests must NEVER touch a real database. The app reads its Postgres URL
# from config.json when one exists (a developer machine that also runs
# the app live) — force the SQLite backend for the whole test session.
# The store tests then point store.DB_PATH at a tmp file each.
import os

os.environ["LEADCRM_BACKEND"] = "sqlite"
