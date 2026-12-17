"""Read-only mail check: finds mail about your applications (inbox and spam), reads it with the LOCAL model, and records bounces.

  python jobbot.py mail              (also runs inside the 08:00 / 20:00 daily runs)
  python mailcheck.py 90             look further back once (days)

Privacy: mail is read with IMAP BODY.PEEK (nothing is marked read, moved or deleted). Only mail about job applications is stored or given to the local model:
it comes from a company you wrote to, answers one of your subjects, comes from a hiring system or test platform, or its subject or first lines are clearly about
an application, a test or an interview. Everything else is ignored. Nothing leaves your computer.
Results: tables `replies` and `reply_action` in jobs.db, latest_replies.md, and the Outcome column of applications.html.
"""

import datetime as dt, email, html, imaplib, re, sys
from email.header import decode_header, make_header
from email.utils import parseaddr, parsedate_to_datetime

import mailactions, mailreader
from settings import DATA, PROFILE

CATEGORIES = ("interview", "positive", "redirect", "question", "rejection", "auto_reply", "other", "noise")
LABEL = {
    "interview": "INTERVIEW / CALL",
    "positive": "INTERESTED",
    "redirect": "ASKS YOU TO APPLY ELSEWHERE",
    "question": "QUESTION FOR YOU",
    "rejection": "REFUSED",
    "auto_reply": "automatic reply",
    "other": "other",
    "noise": "ignored",
}
PRIORITY = {c: i for i, c in enumerate(CATEGORIES)}  # lower = more important


def _decode(h):
    try:
        return str(make_header(decode_header(h or "")))
    except Exception:
        return h or ""


def _clean(text):
    """The words of a mail: no page styling, tracking addresses or invisible padding (they used to fill up what the model reads)."""
    text = re.sub(r"(?s)<!--.*?-->", " ", text)
    text = re.sub(r"(?is)<(style|script|head|title)\b.*?</\1\s*>", " ", text)
    if re.search(r"(?i)<(html|body|div|table|p|br|td|span|a)\b", text):
        text = re.sub(r"(?i)<(br|/p|/div|/tr|/li|/h\d|/table)\b[^>]*>", "\n", text)
        text = re.sub(r"<[^<>]{0,2000}>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[͏​‌‍‎‏⁠﻿­]", "", text).replace("\xa0", " ").replace("\r", "")
    text = re.sub(r"(?s)/\*.*?\*/", " ", text)
    for _ in range(3):  # leftover style rules: "selector { property: value }", also inside @media
        text = re.sub(r"[^\n{}]{0,200}\{(?:[^{}]{0,600}:[^{}]{0,600})?\s*\}", " ", text)
    text = re.sub(r"@(import|media|font-face)[^\n]{0,300}", " ", text)
    text = re.sub(r"<?https?://[^\s<>\]\)]+>?", "[link]", text)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", re.sub(r" ?\n ?", "\n", text)).strip()


def _body(msg, limit=3500):
    parts = {"text/plain": "", "text/html": ""}
    for part in msg.walk():
        kind = part.get_content_type()
        if kind in parts and "attachment" not in str(part.get("Content-Disposition", "")):
            try:
                parts[kind] += (part.get_payload(decode=True) or b"").decode(part.get_content_charset() or "utf-8", "ignore") + "\n"
            except Exception:
                pass
    text = _clean(parts["text/plain"])
    if len(text) < 200:  # no text version, or only "view this in your browser"
        other = _clean(parts["text/html"])
        if len(other) > len(text):
            text = other
    kept = []
    for line in text.splitlines():
        if line.startswith(">") or re.match(r"^(On .{5,80} wrote:|Le .{5,80} a [ée]crit\s*:|-----Original Message|De :|From:)", line.strip()):
            break  # drop the quoted earlier mail
        kept.append(line)
    text = "\n".join(kept).strip()
    if len(text) > limit:
        text = text[: limit - 700] + "\n[...]\n" + text[-700:]  # the end often holds the actual request
    return text


def _applications(db):
    """Everything we wrote to: key, kind, company, domain, and the subject we used."""
    apps = []
    for r in db.execute("SELECT email, company, domain, subject FROM spont WHERE status IN ('sent','bounced')"):
        apps.append(
            dict(
                key=r["email"],
                kind="spont",
                company=r["company"],
                domain=(r["domain"] or "").lower(),
                address=r["email"].lower(),
                subject=r["subject"] or "",
            )
        )
    for r in db.execute("SELECT id, company, contact_email, title, source FROM jobs WHERE status IN ('applied','sent')"):
        dom = r["contact_email"].split("@")[1].lower() if r["contact_email"] and "@" in r["contact_email"] else ""
        apps.append(
            dict(key=r["id"], kind="job", company=r["company"], domain=dom, address=(r["contact_email"] or "").lower(), subject=r["title"] or "")
        )
    return apps


def _match(apps, from_addr, from_name, subject, body):
    """The application this mail belongs to, or None."""
    dom = from_addr.split("@")[-1].lower() if "@" in from_addr else ""
    base = ".".join(dom.split(".")[-2:])
    best = None
    for a in apps:
        if FREE_MAIL.search(a["domain"]):  # a private mailbox: only that very address, never everybody at gmail.com
            if from_addr == a["address"]:
                return a
        elif a["domain"] and (dom == a["domain"] or dom.endswith("." + a["domain"]) or base == ".".join(a["domain"].split(".")[-2:])):
            return a
    hay = f"{from_name} {subject} {body[:600]}".lower()
    for a in apps:  # web-form applications: replies come from the company's ATS, so match on the company name
        name = re.sub(r"\b(gmbh|ab|inc|ltd|sas|sa|bv|ag|group|holding)\b", "", (a["company"] or "").lower()).strip(" .-")
        where = (
            hay if len(name) > 5 else f"{from_name} {dom}".lower()
        )  # a short name can be an ordinary word in the text ("sera" in French mail): it must name the sender
        if len(name) >= 4 and re.search(r"(?<![a-z0-9])" + re.escape(name) + r"(?![a-z0-9])", where):
            if best is None or len(name) > len(best[0]):
                best = (name, a)
    return best[1] if best else None


HIRING_SENDERS = re.compile(
    r"greenhouse-mail\.io|ashbyhq\.com|hire\.lever\.co|workablemail\.com|recruitee-mail|teamtailor-mail|smartrecruiters\.com|successfactors|myworkday|breezy-mail|softgarden|pinpoint\.email|"
    r"hackerrank|codility\.com|codingame|testgorilla|coderbyte|codesignal|hirevue|testdome|shl\.com|sovaassessment|maki\.ai",
    re.I,
)  # hiring systems and test platforms
HIRING_SUBJECT = re.compile(
    r"\b(assessments?|coding (challenge|test)|online test|technical test|interviews?|entretien|your application|ta candidature|votre candidature|candidature|application (for|to|at)|deine bewerbung|ihre bewerbung)\b",
    re.I,
)
HIRING_BODY = re.compile(
    r"\b(coding (challenge|test)|technical test|interview process|reviewed your application|your application (for|to|at|as)|recruitment process|complete (the|your)( \w+){0,3} (assessments?|coding test)|(next|first) step in (the|our) (interview|recruitment|hiring)|votre candidature)\b",
    re.I,
)
NEVER = re.compile(r"linkedin\.com|quora\.com|facebookmail|zalando", re.I)
FREE_MAIL = re.compile(r"^(gmail|googlemail|outlook|hotmail|live|yahoo|icloud|proton|protonmail|orange|wanadoo|laposte|gmx|aol)\.", re.I)


def about_hiring(addr, subject, body=""):
    """Mail that is clearly part of a job process even when jobbot did not send that application (you applied by hand, or a test platform wrote)."""
    return not NEVER.search(addr) and bool(HIRING_SENDERS.search(addr) or HIRING_SUBJECT.search(subject) or HIRING_BODY.search(body[:1500]))


def hiring_domain(addr):
    """The company's own mail domain (not a shared hiring system or a private mailbox), else ''."""
    domain = addr.split("@")[-1].lower()
    return (
        ""
        if HIRING_SENDERS.search(domain) or SHARED.search(domain) or FREE_MAIL.search(domain) or NEVER.search(domain)
        else ".".join(domain.split(".")[-2:])
    )


SHARED = re.compile(
    r"(^|[.@])(join\.com|taleez\.com|beetween-software\.com)$", re.I
)  # many employers write through these: the platform is not the company


def platform_company(name, subject):
    """The employer behind a mail sent through a shared hiring platform. '' when it cannot be told (the sender is often a person, not the company)."""
    name = " ".join((name or "").split())
    bracket = re.match(r"^\s*\[([^\]]{2,40})\]", subject or "")
    if bracket:
        return bracket.group(1).strip()
    team = r"(?i)\b(service recrutement|team recrutement|recrutement|recruiting team|recruiting|recruitment|talent team)\b|\s-\s"
    if re.search(team, name):
        cleaned = " ".join(re.sub(team, " ", name).split())
        if len(cleaned) >= 2:
            return cleaned[:60]
    m = re.search(r"\b(?:bei(?: der)?|chez|at|Bewerbung an)\s+([A-ZÀ-Ý][\w&.\- ]{1,40}?)(?:\s+(?:for|pour|als|abzu\w*)\b|[!?:,]|$)", subject or "")
    found = m.group(1).strip(" .-") if m else ""
    if found and found.split()[0].lower() not in ("join", "the", "your"):
        return found
    person = re.fullmatch(r"[A-ZÀ-Ý][a-zà-ÿ'-]+(?: [A-ZÀ-Ý][a-zà-ÿ'-]+)+", name)
    return "" if person or name.lower() in ("", "join") or "@" in name else name[:60]


def sender_company(name, addr):
    """Who a mail we have no application for is from: the company's own domain, or the display name when a hiring system or private address sent it."""
    domain = addr.split("@")[-1].lower()
    parts = domain.split(".")
    if SHARED.search(domain):
        return platform_company(name, "") or parts[-2].capitalize()
    base = parts[-3] if len(parts) > 2 and parts[-2] in ("co", "com", "ac") else parts[-2] if len(parts) > 1 else domain
    if not HIRING_SENDERS.search(domain) and not FREE_MAIL.search(domain):
        return base.capitalize()
    name = re.sub(r"(?i)\b(recruiting|recruitment|talent acquisition|assessments?|careers?|hiring|team|hr|no[- ]?reply)\b", " ", name or "")
    name = re.sub(r"\s*\(.*?\)|[\"']", "", name).strip(" -|,")
    return name[:60] if len(name) >= 3 and "@" not in name else base.capitalize()


def run(db, cfg, gmail_password, root, log=print, days=21, ask=None):
    mailactions.setup(db)
    mailreader.setup(db)
    db.commit()
    pw = gmail_password()
    if not pw:
        log("[mail] no Gmail App Password saved: run `python jobbot.py gmail` first")
        return
    ask = ask or mailreader.model(cfg)
    M = imaplib.IMAP4_SSL("imap.gmail.com", timeout=120)
    M.login(cfg["email"]["from"], pw)
    apps = _applications(db)
    sent_subjects = {a["subject"].lower() for a in apps if a["subject"]} | {
        "spontaneous application",
        "candidature spontanée",
        PROFILE["name"].lower(),
    }
    me = cfg["email"]["from"].lower()
    known = {r[0] for r in db.execute("SELECT id FROM replies")}
    new = []
    wrote = {hiring_domain(r[0]) for r in db.execute("SELECT from_addr FROM replies WHERE category != 'noise'")} - {
        ""
    }  # companies that already wrote about a job

    # 1) mail about applications, in the inbox and in spam
    for folder, where, spam in (("INBOX", "inbox", False), (mailactions.box(M, "Junk"), "spam", True)):
        if not folder or M.select(folder, readonly=True)[0] != "OK":
            continue
        typ, data = M.uid("SEARCH", "X-GM-RAW", f'"in:{where} newer_than:{int(days)}d -from:me"')
        for uid in data[0].split():
            typ, head = M.uid("FETCH", uid, "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)])")
            mid = (email.message_from_bytes(head[0][1]).get("Message-ID") or f"uid-{uid.decode()}").strip()
            if mid in known:
                continue
            typ, msg = M.uid("FETCH", uid, "(BODY.PEEK[])")
            m = email.message_from_bytes(msg[0][1])
            name, addr = parseaddr(_decode(m.get("From")))
            addr = addr.lower()
            if addr == me or re.search(r"mailer-daemon|postmaster", addr):
                continue
            subject = " ".join(_decode(m.get("Subject")).split())
            body = _body(m)
            app = _match(apps, addr, name, subject, body)
            is_reply = bool(re.match(r"^\s*(re|aw|réf|ref|sv)\s*:", subject, re.I)) and any(s in subject.lower() for s in sent_subjects if len(s) > 6)
            if spam:  # spam also holds fakes: only a company you wrote to, or a known hiring system or test platform
                if not app and not HIRING_SENDERS.search(addr):
                    continue
            elif not app and not is_reply and hiring_domain(addr) not in wrote and not about_hiring(addr, subject, body):
                continue  # not about an application: not stored, not read by the model
            try:
                when = parsedate_to_datetime(m.get("Date")).strftime("%Y-%m-%d %H:%M")
            except Exception:
                when = ""
            try:
                got = mailreader.judge(db, ask, when, addr, name, subject, body)
            except Exception as e:
                log(f"[mail] model error, will try again at the next check: {e}")
                continue
            category, needs, action = mailreader.KINDS[got["kind"]]
            note = "IN YOUR SPAM FOLDER, check the sender. " if spam else ""
            employer = (platform_company(name, subject) if SHARED.search(addr) else "") or (app or {}).get("company") or sender_company(name, addr)
            row = (
                mid,
                when,
                addr,
                name,
                subject[:200],
                employer,
                (app or {}).get("kind", ""),
                (app or {}).get("key", ""),
                category,
                (note + got["summary"])[:300],
                needs,
                dt.datetime.now().isoformat(timespec="seconds"),
            )
            db.execute("INSERT OR IGNORE INTO replies VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", row)
            db.execute("INSERT OR REPLACE INTO reply_print VALUES (?,?)", (mid, mailreader.fingerprint(body)))
            if needs:
                db.execute(
                    "INSERT OR REPLACE INTO reply_action(id, action, todo, deadline, answered) VALUES (?,?,?,?,'')",
                    (mid, action, (note + got["todo"]) if got["todo"] else "", got["deadline"]),
                )
            db.commit()
            new.append(row)
            known.add(mid)
            if category != "noise" and hiring_domain(addr):
                wrote.add(hiring_domain(addr))

    # 2) bounces
    M.select("INBOX", readonly=True)
    sent = {r[0].lower() for r in db.execute("SELECT email FROM spont WHERE status IN ('sent','bounced')")}
    sent |= {r[0].lower() for r in db.execute("SELECT contact_email FROM jobs WHERE contact_email IS NOT NULL AND sent_at IS NOT NULL")}
    typ, data = M.uid("SEARCH", "X-GM-RAW", '"from:(mailer-daemon OR postmaster) newer_than:14d"')
    nb = 0
    for uid in data[0].split():
        typ, msg = M.uid("FETCH", uid, "(BODY.PEEK[])")
        m = email.message_from_bytes(msg[0][1])
        text = ""
        for part in m.walk():
            ct = part.get_content_type()
            if ct in ("text/plain", "message/delivery-status", "text/rfc822-headers"):
                try:
                    text += (part.get_payload(decode=True) or b"").decode("utf-8", "ignore") + "\n"
                except Exception:
                    pass
            elif ct.startswith("message/"):
                for sub in part.get_payload():
                    try:
                        text += str(sub) + "\n"
                    except Exception:
                        pass
        for a in {x.lower().strip(".,;<>()") for x in re.findall(r"[\w.+'\-]+@[\w\-]+(?:\.[\w\-]+)+", text)} & sent:
            nb += db.execute("UPDATE spont SET status='bounced', reason='delivery failure notice' WHERE email=? AND status='sent'", (a,)).rowcount
    db.commit()
    try:
        mailactions.mark_answered(db, M, log)
    except Exception as e:
        log(f"[mail] could not check your sent mail: {e}")
    M.logout()
    write_report(db, root, new, nb, log)
    return new


def write_report(db, root, new, nb, log=print):
    rows = db.execute("SELECT * FROM replies WHERE category != 'noise' ORDER BY received DESC").fetchall()
    by = {}
    for r in rows:
        by.setdefault(r["category"], []).append(r)
    lines = [
        f"# Replies to your applications ({dt.date.today()})",
        "",
        f"{len(rows)} replies recorded in total, {len(new)} new since the last check, {nb} new bounce(s).",
        "",
    ]
    for cat in CATEGORIES:
        rs = by.get(cat, [])
        if not rs:
            continue
        lines.append(f"## {LABEL[cat]} ({len(rs)})")
        for r in rs:
            flag = " **(answer this)**" if r["needs_reply"] and cat != "rejection" else ""
            lines.append(f"- **{r['company']}** ({r['from_addr']}, {r['received'][:10]}){flag}: {r['summary']}  ")
            lines.append(f"  Subject: {r['subject']}")
        lines.append("")
    (root / "latest_replies.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    counts = {c: len(by.get(c, [])) for c in CATEGORIES if by.get(c)}
    log(f"[mail] {len(new)} new repl{'y' if len(new) == 1 else 'ies'}, {nb} new bounce(s); all replies so far: {counts or 'none yet'}")
    for r in new:
        if r[8] != "noise":
            log(f"   {LABEL[r[8]]:28s} {r[5][:28]:28s} {r[9][:90]}")


if __name__ == "__main__":
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 90
    sys.argv = sys.argv[:1]
    import llm, mailer, report, settings, store

    llm.ensure_ollama()
    run(store.db, settings.CFG, mailer.gmail_password, DATA, days=days)
    report.build(store.db)
