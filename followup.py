"""Follow-ups: applications you sent by email that got no answer for 2 weeks or more.

    python followup.py scan                  look in Gmail (read-only) and list who is due
    python followup.py preview [address]     show the message that would be sent (sends nothing)
    python followup.py send list.json        send to the addresses in the file (the dashboard does this after you confirm)

One follow-up per address, ever. Nothing is sent unless you choose it: the scan only reads.
An address is NOT due when anything came back from that company (also an automatic reply), the mail bounced, or you already wrote to them again.
"""

import datetime as dt, email, email.message, imaplib, json, random, re, smtplib, sqlite3, sys, time
from email.header import decode_header, make_header
from email.utils import getaddresses, parsedate_to_datetime
from pathlib import Path

from settings import CFG, CV_NAME, DB_PATH, HOME, PROFILE

if __name__ == "__main__":
    ARGS, sys.argv = sys.argv[1:], [sys.argv[0]]
import cvcompose, duplicates, mailer

WAIT_DAYS = 14
# fmt: off
FREE_MAIL = {"gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "yahoo.com", "yahoo.fr", "live.com", "icloud.com", "proton.me",
    "protonmail.com", "orange.fr", "gmx.de", "web.de"}
# fmt: on
FRENCH_MONTHS = "janvier février mars avril mai juin juillet août septembre octobre novembre décembre".split()


def connect(path=None):
    db = sqlite3.connect(path or DB_PATH, timeout=60)
    db.row_factory = sqlite3.Row
    setup(db)
    return db


def setup(db):
    db.execute(
        """CREATE TABLE IF NOT EXISTS followup(email TEXT PRIMARY KEY, company TEXT, role TEXT, lang TEXT, local INTEGER, subject TEXT, message_id TEXT,
                  sent_at TEXT, state TEXT, why TEXT, followed_at TEXT)"""
    )
    db.commit()


def org(addr):
    """What counts as 'the same company': the domain (acme.co.uk), or the whole address for free mail providers."""
    domain = addr.rsplit("@", 1)[-1].lower().strip(" >.")
    if domain in FREE_MAIL:
        return addr.lower()
    parts = domain.split(".")
    keep = 3 if len(parts) > 2 and len(parts[-1]) == 2 and parts[-2] in ("co", "com", "ac", "org", "net") else 2
    return ".".join(parts[-keep:])


def header(m, name):
    try:
        return " ".join(str(make_header(decode_header(m.get(name) or ""))).split())
    except Exception:
        return " ".join((m.get(name) or "").split())


# ── Gmail (read-only) ──
def login():
    pw = mailer.gmail_password()
    if not pw:
        sys.exit("No Gmail App Password: run `python jobbot.py gmail` first.")
    M = imaplib.IMAP4_SSL("imap.gmail.com", timeout=60)
    M.login(CFG["email"]["from"], pw)
    boxes = {}
    for line in M.list()[1]:
        text = line.decode("utf-8", "ignore")
        for flag in ("All", "Junk", "Trash"):
            if "\\" + flag in text:
                boxes[flag] = text.rsplit(' "/" ', 1)[-1].strip()
    return M, boxes


def search(M, query):
    typ, data = M.uid("SEARCH", "X-GM-RAW", '"' + query + '"')
    if typ != "OK":
        raise RuntimeError(f"Gmail search failed: {query}")
    return data[0].split()


def headers(M, uids, fields):
    for i in range(0, len(uids), 400):
        typ, data = M.uid("FETCH", b",".join(uids[i : i + 400]), f"(BODY.PEEK[HEADER.FIELDS ({fields})])")
        if typ != "OK":
            raise RuntimeError("Gmail fetch failed")
        for part in data:
            if isinstance(part, tuple):
                yield email.message_from_bytes(part[1])


def sent_date(m):
    try:
        return parsedate_to_datetime(m["Date"]).astimezone().replace(tzinfo=None)
    except Exception:
        return None


# ── who is due ──
def known(db, addr):
    """What jobbot knows about this address: (company, role, country or place)."""
    job = db.execute(
        "SELECT title, company, location FROM jobs WHERE lower(contact_email)=? AND status IN ('applied','sent') ORDER BY applied_at DESC", (addr,)
    ).fetchone()
    if job:
        return job["company"], duplicates.clean_title(job["title"]), job["location"] or ""
    try:
        row = db.execute("SELECT company, country FROM spont WHERE lower(email)=?", (addr,)).fetchone()
    except sqlite3.OperationalError:
        row = None
    return (row["company"], "", row["country"] or "") if row else ("", "", "")


def role_from_subject(subject):
    s = re.sub(r"^(application|candidature)\s*[-:]\s*", "", subject, flags=re.I)
    s = re.sub(r"\s*[-–]\s*" + re.escape(PROFILE["name"]) + r"\s*$", "", s).strip()
    general = "|".join(re.escape(role) for role in PROFILE["target_role"].values())  # 'Junior Full-Stack Developer' alone is not one precise opening
    return "" if re.search(rf"spontan|^(?:{general})$", s, re.I) else s


def replied_in_dashboard(db, addr, company):
    """A reply the mail check already tied to this application (it may come from another domain, such as a hiring system)."""
    try:
        if db.execute("SELECT 1 FROM replies WHERE app_kind='spont' AND lower(app_key)=?", (addr,)).fetchone():
            return True
        if db.execute(
            """SELECT 1 FROM replies r JOIN jobs j ON r.app_kind='job' AND r.app_key=j.id WHERE lower(j.contact_email)=?""", (addr,)
        ).fetchone():
            return True
        return bool(company) and bool(
            db.execute("SELECT 1 FROM replies WHERE lower(company)=? AND category NOT IN ('noise')", (company.lower(),)).fetchone()
        )
    except sqlite3.OperationalError:
        return False


def scan(db=None, quiet=False):
    db = db or connect()
    setup(db)
    me = CFG["email"]["from"].lower()
    M, boxes = login()
    try:
        M.select(boxes["All"], readonly=True)
        uids = search(M, f"in:sent filename:{CV_NAME}.pdf")
        first = {}  # address -> the application email
        for m in headers(M, uids, "TO SUBJECT DATE MESSAGE-ID X-JOBBOT-FOLLOWUP"):
            to, when = [a.lower() for _, a in getaddresses([header(m, "To")]) if "@" in a], sent_date(m)
            if len(to) != 1 or to[0] == me or not when or m.get("X-Jobbot-Followup"):
                continue
            old = first.get(to[0])
            if not old or when < old["when"]:
                first[to[0]] = dict(when=when, subject=header(m, "Subject"), mid=(m.get("Message-ID") or "").strip())
        if not first:
            return []
        since = (min(x["when"] for x in first.values()) - dt.timedelta(days=1)).strftime("%Y/%m/%d")
        written = {}  # address -> how many emails you sent there
        for m in headers(M, search(M, f"in:sent after:{since}"), "TO CC"):
            for _, a in getaddresses([header(m, "To"), header(m, "Cc")]):
                written[a.lower()] = written.get(a.lower(), 0) + 1
        came, refs, bounced = {}, {}, set()  # company -> newest mail from them; message-id answered; addresses that bounced
        for flag in ("All", "Junk", "Trash"):
            if flag not in boxes or M.select(boxes[flag], readonly=True)[0] != "OK":
                continue
            for m in headers(M, search(M, f"-from:me after:{since}"), "FROM REPLY-TO DATE IN-REPLY-TO REFERENCES"):
                when = sent_date(m) or dt.datetime.now()
                for _, a in getaddresses([header(m, "From"), header(m, "Reply-To")]):
                    if "@" in a and not re.match(r"(mailer-daemon|postmaster)@", a, re.I):
                        came[org(a)] = max(came.get(org(a), when), when)
                for ref in re.findall(r"<[^>]+>", f"{m.get('In-Reply-To') or ''} {m.get('References') or ''}"):
                    refs[ref] = True
            for uid in search(M, f"from:(mailer-daemon OR postmaster) after:{since}"):
                raw = M.uid("FETCH", uid, "(BODY.PEEK[]<0.60000>)")[1][0][1].decode("utf-8", "ignore").lower()
                bounced.update(a for a in re.findall(r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}", raw) if a in first)
    finally:
        try:
            M.logout()
        except Exception:
            pass

    now = dt.datetime.now()
    kept = {r["email"]: r for r in db.execute("SELECT * FROM followup WHERE state IN ('done','skipped')")}
    for addr, x in first.items():
        if addr in kept:
            continue
        company, role, place = known(db, addr)
        role = role or role_from_subject(x["subject"])
        try:
            status = db.execute("SELECT status FROM spont WHERE lower(email)=?", (addr,)).fetchone()
        except sqlite3.OperationalError:
            status = None
        state, why = "due", ""
        if addr in bounced or (status and status["status"] == "bounced"):
            state, why = "bounced", "the address does not work"
        elif (
            (status and status["status"] == "replied")
            or x["mid"] in refs
            or came.get(org(addr), dt.datetime.min) > x["when"]
            or replied_in_dashboard(db, addr, company)
        ):
            state, why = "answered", "they wrote back"
        elif written.get(addr, 0) > 1:
            state, why = "done", "you already wrote to them again"
        elif now - x["when"] < dt.timedelta(days=WAIT_DAYS):
            state, why = "wait", f"less than {WAIT_DAYS} days"
        lang = "fr" if x["subject"].lower().startswith("candidature") else "en"
        local = int(
            bool(cvcompose.home_city(place)) or place.strip().lower() == HOME["country"].lower() or addr.endswith("." + HOME["country_code"].lower())
        )
        db.execute(
            "INSERT OR REPLACE INTO followup VALUES (?,?,?,?,?,?,?,?,?,?,NULL)",
            (addr, company, role, lang, local, x["subject"], x["mid"], x["when"].isoformat(timespec="seconds"), state, why),
        )
    db.commit()
    counts = dict(db.execute("SELECT state, count(*) FROM followup GROUP BY state").fetchall())
    if not quiet:
        print(f"[followup] {counts.get('due', 0)} due (no answer for {WAIT_DAYS}+ days) | {counts}")
    return counts


# ── the message ──
def compose(r):
    """-> (subject, body). Fixed wording with facts only; no model."""
    sent = dt.datetime.fromisoformat(r["sent_at"])
    subject = r["subject"] if r["subject"].lower().startswith("re:") else "Re: " + r["subject"]
    company = r["company"] if r["company"] and duplicates.known_employer(r["company"]) else ""
    if r["lang"] == "fr":
        day = f"{sent.day if sent.day > 1 else '1er'} {FRENCH_MONTHS[sent.month - 1]}"
        what = f"le poste de {r['role']}" if r["role"] else f"un poste de {PROFILE['target_role']['fr']}"
        where = f" chez {company}" if company else ""
        place = (
            f"J'habite à {HOME['city']}, {HOME['country_fr']} : je n'ai pas besoin d'autorisation de travail."
            if r["local"]
            else f"J'habite {HOME['country_fr']} : j'aurai besoin d'une autorisation de travail, et je suis prêt à déménager."
        )
        body = (
            f"Bonjour,\n\nJe reviens vers vous au sujet de mon e-mail du {day} concernant {what}{where}. Je suis toujours très intéressé et disponible immédiatement.\n\n"
            f"{place} Vous trouverez à nouveau mon CV en pièce jointe.\n\nSi vous n'avez pas de poste ouvert pour le moment, je vous serais reconnaissant de conserver mon profil.\n\n"
            f"Cordialement,\n{PROFILE['name']}\n"
        )
    else:
        what = f"the {r['role']} position" if r["role"] else f"{PROFILE['target_role']['en']} opportunities"
        where = f" at {company}" if company else ""
        place = (
            f"I live in {HOME['city']}, {HOME['country']}, so I do not need a work permit."
            if r["local"]
            else f"I live in {HOME['country']}, so I would need a work permit (visa sponsorship), and I am ready to relocate."
        )
        body = (
            f"Hello,\n\nI am following up on the email I sent you on {sent.day} {sent:%B} about {what}{where}. I am still very interested and can start immediately.\n\n"
            f"{place} I have attached my CV again for convenience.\n\nIf you have no opening at the moment, I would be grateful if you kept my profile on file.\n\n"
            f"Best regards,\n{PROFILE['name']}\n"
        )
    return subject, body


def listing(db):
    """For the dashboard: who is due (oldest first), with the exact message."""
    setup(db)
    now = dt.datetime.now()
    due = []
    for r in db.execute("SELECT * FROM followup WHERE state='due' ORDER BY sent_at"):
        subject, body = compose(r)
        due.append(
            dict(
                email=r["email"],
                company=r["company"] or r["email"].split("@")[1],
                role=r["role"] or "Spontaneous application",
                sent=r["sent_at"][:10],
                days=(now - dt.datetime.fromisoformat(r["sent_at"])).days,
                subject=subject,
                body=body,
            )
        )
    done = db.execute("SELECT count(*) FROM followup WHERE followed_at IS NOT NULL").fetchone()[0]
    return dict(due=due, sent=done)


def skip(db, addr):
    db.execute("UPDATE followup SET state='skipped', why='you chose not to' WHERE email=? AND state='due'", (addr,))
    db.commit()


# ── sending (only the addresses you chose) ──
def original_cv(M, boxes, message_id):
    """The CV exactly as that company received it."""
    M.select(boxes["All"], readonly=True)
    typ, data = M.uid("SEARCH", "HEADER", "Message-ID", f'"{message_id}"')
    uids = data[0].split() if typ == "OK" else []
    if not uids:
        return None
    m = email.message_from_bytes(M.uid("FETCH", uids[0], "(BODY.PEEK[])")[1][0][1])
    for part in m.walk():
        if part.get_filename() == f"{CV_NAME}.pdf":
            return part.get_payload(decode=True)
    return None


def message(r, cv):
    subject, body = compose(r)
    m = email.message.EmailMessage()
    m["From"], m["To"], m["Subject"] = CFG["email"]["from"], r["email"], subject
    if r["message_id"]:
        m["In-Reply-To"] = m["References"] = r["message_id"]
    m["X-Jobbot-Followup"] = "1"
    m.set_content(body)
    m.add_attachment(cv, maintype="application", subtype="pdf", filename=f"{CV_NAME}.pdf")
    return m


def sent_today(db):
    today = dt.date.today().isoformat() + "%"
    n = 0
    for table, column in (("jobs", "sent_at"), ("spont", "sent_at"), ("followup", "followed_at")):
        try:
            n += db.execute(f"SELECT count(*) FROM {table} WHERE {column} LIKE ?", (today,)).fetchone()[0]
        except sqlite3.OperationalError:
            pass
    return n


def send(addresses, db=None):
    db = db or connect()
    print("[followup] checking your mailbox again before sending...", flush=True)
    scan(db, quiet=True)  # someone may have answered since the list was made
    wanted = {a.lower() for a in addresses}
    rows = [r for r in db.execute("SELECT * FROM followup WHERE state='due' ORDER BY sent_at") if r["email"] in wanted]
    if len(rows) < len(wanted):
        print(f"[followup] {len(wanted) - len(rows)} left out: they are no longer due", flush=True)
    pw, cap, sent = mailer.gmail_password(), CFG["email"]["daily_send_limit"], 0
    lo, hi = CFG["email"].get("send_pause", [15, 30])
    for i, r in enumerate(rows):
        if sent_today(db) >= cap:
            print("[followup] today's limit is reached; the rest waits for tomorrow", flush=True)
            break
        try:
            M, boxes = login()
            cv = original_cv(M, boxes, r["message_id"])
            M.logout()
            if not cv:
                print(f"[followup] skipped {r['email']}: the first email was not found", flush=True)
                continue
            mailer.smtp_send(message(r, cv), pw)
        except smtplib.SMTPRecipientsRefused:
            db.execute("UPDATE followup SET state='bounced', why='address refused' WHERE email=?", (r["email"],))
            db.commit()
            print(f"[followup] refused: {r['email']}", flush=True)
            continue
        except Exception as e:
            print(f"[followup] STOPPED: {e}. Nothing more is sent.", flush=True)
            break
        db.execute(
            "UPDATE followup SET state='done', why='followed up', followed_at=? WHERE email=?",
            (dt.datetime.now().isoformat(timespec="seconds"), r["email"]),
        )
        db.commit()
        sent += 1
        print(f"[followup] {sent}/{len(rows)} sent to {r['email']}", flush=True)
        if i < len(rows) - 1:
            time.sleep(random.uniform(lo, hi))
    print(f"[followup] finished: {sent} sent", flush=True)
    return sent


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    cmd = ARGS[0] if ARGS else "scan"
    if cmd == "scan":
        scan()
    elif cmd == "preview":
        db = connect()
        due = listing(db)["due"]
        pick = [d for d in due if len(ARGS) < 2 or d["email"] == ARGS[1].lower()][:1]
        print(f"{len(due)} due")
        for d in pick:
            print(f"To: {d['email']}\nSubject: {d['subject']}\n\n{d['body']}")
    elif cmd == "send" and len(ARGS) > 1:
        send(json.loads(Path(ARGS[1]).read_text(encoding="utf-8")))
    else:
        print(__doc__)
