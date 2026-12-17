"""The database: one SQLite file with the tables jobs, spont (spontaneous applications) and replies."""

import datetime as dt
import sqlite3
from pathlib import Path

from settings import DB_PATH, OUT

db = sqlite3.connect(DB_PATH, timeout=60)  # wait up to 60 s when another script holds the lock instead of failing
db.row_factory = sqlite3.Row
db.execute("""CREATE TABLE IF NOT EXISTS jobs(
  id TEXT PRIMARY KEY, source TEXT, title TEXT, company TEXT, location TEXT, url TEXT,
  description TEXT, contact_email TEXT, status TEXT DEFAULT 'new',
  score INTEGER, reasons TEXT, folder TEXT, sent_at TEXT, visa_signal TEXT, prepared_at TEXT, track TEXT, applied_at TEXT)""")
# spontaneous applications (spontaneous.py) and replies found by the mail check (mailcheck.py): created here so the dashboard also works on a new database
db.execute("""CREATE TABLE IF NOT EXISTS spont(email TEXT PRIMARY KEY, company TEXT, domain TEXT, country TEXT, track TEXT, status TEXT DEFAULT 'new',
  reason TEXT, info TEXT, lang TEXT, folder TEXT, subject TEXT, sent_at TEXT)""")
db.execute(
    """CREATE TABLE IF NOT EXISTS replies(id TEXT PRIMARY KEY, received TEXT, from_addr TEXT, from_name TEXT, subject TEXT, company TEXT, app_kind TEXT,
  app_key TEXT, category TEXT, summary TEXT, needs_reply INTEGER, checked_at TEXT)"""
)
db.commit()


def set_status(jid, status, **kw):
    if status == "applied" and "applied_at" not in kw:
        kw["applied_at"] = dt.datetime.now().isoformat(timespec="seconds")
    cols = ", ".join(f"{k}=?" for k in kw)
    db.execute(f"UPDATE jobs SET status=?{', ' + cols if cols else ''} WHERE id=?", [status, *kw.values(), jid])
    db.commit()


def folder_of(r):
    """Application folder for a job row (stored as a bare name so the project folder can move)."""
    return OUT / Path(r["folder"]).name
