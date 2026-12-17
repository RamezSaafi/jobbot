"""Email applications. Nothing is sent without your yes, and never with the example files."""

import datetime as dt
import email.message
import os
import smtplib
import ssl
import sys

import settings
from documents import french_letter
from settings import CFG, CV_NAME, DATA, LETTER_NAME, PROFILE
from store import db, folder_of, set_status


def is_email_apply(r):
    """Swedish Platsbanken ads that say 'send your CV to <address>' have no web form: the application is an email."""
    return bool(r["contact_email"]) and (
        "arbetsformedlingen.se" in (r["url"] or "")
        or (r["source"] or "") in ("hn", "eures")
        or ((r["source"] or "") == "tyomarkkinatori" and "Apply at:" not in (r["description"] or ""))
    )


PW_FILE = DATA / ".gmail_app_password"


def gmail_password():
    """Gmail App Password: env var GMAIL_APP_PASSWORD, or the file saved by `python jobbot.py gmail`. None while the example files are in use, so nothing can be sent for a fictional person."""
    if settings.USING_EXAMPLE:
        return None
    pw = os.environ.get("GMAIL_APP_PASSWORD")
    if not pw and PW_FILE.exists():
        pw = PW_FILE.read_text(encoding="utf-8").strip()
    return (pw or "").replace(" ", "") or None


def build_email(r, subject=None):
    f = folder_of(r)
    m = email.message.EmailMessage()
    m["From"], m["To"] = CFG["email"]["from"], r["contact_email"]
    m["Subject"] = subject or (("Candidature - " if french_letter(f) else "") + f"{r['title'].strip()} - {PROFILE['name']}")
    body = (f / "letter.txt").read_text(encoding="utf-8").strip()
    i = body.find("Best regards")  # some older letters have the closing glued to the last sentence
    if i > 0:
        body = body[:i].rstrip() + chr(10) * 2 + chr(10).join(l.strip() for l in body[i:].splitlines() if l.strip())
    m.set_content(body)
    for name in (CV_NAME, LETTER_NAME):
        pdf = f / f"{name}.pdf"
        if pdf.exists():
            m.add_attachment(pdf.read_bytes(), maintype="application", subtype="pdf", filename=f"{name}.pdf")
    return m


def smtp_send(m, pw):
    if settings.USING_EXAMPLE:
        raise RuntimeError("example profile in use: nothing is sent")
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ssl.create_default_context()) as srv:
        srv.login(CFG["email"]["from"], pw)
        srv.send_message(m)


def sent_today():
    return db.execute("SELECT COUNT(*) FROM jobs WHERE sent_at LIKE ?", (dt.date.today().isoformat() + "%",)).fetchone()[0]


def cmd_gmail():
    """One-time setup for automatic emailing: paste a Gmail App Password (hidden as you type); it is tested by logging in (nothing is sent) and saved locally."""
    import getpass

    if settings.USING_EXAMPLE:
        sys.exit("First create your own config.yaml, profile.yaml and answers.yaml (see README).")
    print("Create an App Password: myaccount.google.com/apppasswords (2-Step Verification must be on). Name it 'jobbot'; Google shows 16 letters.")
    pw = getpass.getpass("Paste the 16-letter App Password (nothing shows as you type) > ").replace(" ", "")
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ssl.create_default_context()) as srv:
            srv.login(CFG["email"]["from"], pw)
    except Exception as e:
        sys.exit(f"Login failed ({e}). Nothing saved. Check the 16 letters and that 2-Step Verification is on.")
    PW_FILE.write_text(pw, encoding="utf-8")
    print(
        f"Login works. Saved to {PW_FILE.name} in this folder (keep it private; revoke it anytime at myaccount.google.com/apppasswords). Automatic sending is on."
    )


def cmd_send():
    """Send every job with status 'approved' that has a contact email (uses the saved Gmail App Password)."""
    pw = gmail_password()
    rows = db.execute("SELECT * FROM jobs WHERE status='approved'").fetchall()
    for r in rows:
        if not r["contact_email"]:
            print(f"[send] no email, apply manually: {r['url']}  (CV: {folder_of(r)})")
            continue
        if sent_today() >= CFG["email"]["daily_send_limit"]:
            print("[send] daily limit reached")
            break
        if not pw:
            sys.exit("Run `python jobbot.py gmail` first to save a Gmail App Password.")
        smtp_send(build_email(r), pw)
        set_status(r["id"], "sent", sent_at=dt.datetime.now().isoformat())
        print(f"[send] sent -> {r['contact_email']} ({r['title']} @ {r['company']})")
