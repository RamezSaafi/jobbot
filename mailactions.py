"""The dashboard's "To do" list: the table reply_action (what each email asks of you) and noticing which ones you already answered.

The deciding is done during the mail check (mailcheck.py + mailreader.py). Gmail is only read: nothing is marked read, moved, deleted or sent.
"""

import datetime as dt, email
from email.utils import parsedate_to_datetime


def setup(db):
    db.execute("CREATE TABLE IF NOT EXISTS reply_action(id TEXT PRIMARY KEY, action TEXT, todo TEXT, deadline TEXT, answered TEXT)")
    db.commit()


def box(M, flag):
    """The name of a special Gmail folder (flag: All, Junk or Sent), whatever the account's language."""
    for line in M.list()[1] or []:
        text = line.decode("utf-8", "ignore")
        if chr(92) + flag in text:
            return text.rsplit(' "/" ', 1)[-1].strip()
    return None


def search(M, header, mid):
    if not mid.isascii() or any(c in mid for c in ('"', chr(92), "\r", "\n")) or mid.startswith("uid-"):
        return []
    typ, data = M.uid("SEARCH", "HEADER", header, f'"{mid}"')
    return data[0].split() if typ == "OK" and data and data[0] else []


def mark_answered(db, M, log=print):
    """Which of the open to-dos did you answer? (a mail in your Sent folder that is a direct reply to it)"""
    setup(db)
    sent = box(M, "Sent")
    open_ids = [r[0] for r in db.execute("SELECT id FROM reply_action WHERE COALESCE(answered,'') = '' AND action != 'none'")]
    answered = 0
    if sent and open_ids and M.select(sent, readonly=True)[0] == "OK":
        for mid in open_ids:
            uids = search(M, "In-Reply-To", mid)
            if not uids:
                continue
            _, msg = M.uid("FETCH", uids[-1], "(BODY.PEEK[HEADER.FIELDS (DATE)])")
            try:
                when = parsedate_to_datetime(email.message_from_bytes(msg[0][1]).get("Date")).strftime("%Y-%m-%d")
            except Exception:
                when = dt.date.today().isoformat()
            db.execute("UPDATE reply_action SET answered=? WHERE id=?", (when, mid))
            answered += 1
        db.commit()
    if answered:
        log(f"[mail] {answered} to-do(s) you already answered")
