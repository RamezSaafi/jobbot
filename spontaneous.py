"""Spontaneous applications to companies you listed yourself in data/spontaneous/contacts.csv (columns: email, company, domain, country, track).

  python spontaneous.py load            import contacts.csv (one contact per company, preferring recruiting/personal addresses)
  python spontaneous.py research [N]    read each company's website, decide if it is worth an email (Europe, software relevant, language)
  python spontaneous.py prepare [N]     tailored CV + letter (+ PDF) and the email subject, per company
  python spontaneous.py review          write data/spontaneous/review.html to read the drafts
  python spontaneous.py approve [all|domain,...]   mark drafts as approved (nothing is sent before this)
  python spontaneous.py send [N]        send approved emails one by one with pauses (daily cap from config.yaml)
  python spontaneous.py status          counts

Nothing is ever sent unless the row is 'approved'. Every email is individual (no BCC).
"""

import csv, email.message, html as htmllib, json, random, re, smtplib, sys, time, datetime as dt
import requests

import documents, letterpdf, mailer
from documents import facts, feedback, grounded
from llm import llm_json, llm_text
from rules import strip_html
from store import db
from settings import CFG, CV_NAME, DATA, HOME, LETTER_NAME, PROFILE

SP = DATA / "spontaneous"
OUTDIR = SP / "out"
OUTDIR.mkdir(parents=True, exist_ok=True)

UA = {"User-Agent": "Mozilla/5.0 (compatible; jobbot-research)"}
# fmt: off
GENERIC_LOCAL = {"info", "contact", "contacts", "hello", "hi", "team", "office", "admin", "mail", "support", "kontakt", "service", "welcome",
    "bonjour", "accueil", "secretariat", "direction"}
# fmt: on
RECRUIT_LOCAL = re.compile(r"recrut|jobs?$|career|carriere|rh$|^hr$|talent|candidat|bewerb|hiring|people|emploi|stage", re.I)
# fmt: off
EU_TLD = {"eu", "fr", "de", "nl", "be", "es", "pt", "it", "pl", "se", "fi", "dk", "no", "ch", "at", "ie", "uk", "lu", "cz", "ee", "lt", "lv",
    "ro", "bg", "hu", "gr", "si", "sk", "hr", "re"}
# fmt: on
NON_EU = re.compile(
    r"canada|montr|qu[eé]bec|saudi|arabie|usa|etats-unis|united states|dubai|emirat|maroc|alg[eé]rie|s[eé]n[eé]gal|c[oô]te d|qatar|japan|china|india",
    re.I,
)
EUROPE = re.compile(
    r"france|germany|allemagne|allemange|allmagne|deutschland|netherlands|pays-bas|belgi|espagne|spain|poland|pologne|sweden|su[eè]de|finland|finlande|italy|italie|portugal|ireland|irlande|switzerland|suisse|austria|autriche|denmark|danemark|norway|norv|luxemb|paris|lyon|toulouse|berlin|munich|hamburg|amsterdam|brussels|bruxelles|madrid|barcelona|london|europe",
    re.I,
)
SKIP_LANG = {"de"}  # German-only sites: you do not speak German


def pick_contact(rows):
    """One contact per company: a recruiting address first, then a personal first.last address, then a generic one."""

    def rank(r):
        local = r["email"].split("@")[0]
        if RECRUIT_LOCAL.search(local):
            return 0
        if re.match(r"^[a-z]{2,}[._-][a-z]{2,}$", local) and local.split(".")[0] not in GENERIC_LOCAL:
            return 1
        if local in GENERIC_LOCAL:
            return 3
        return 2

    return sorted(rows, key=rank)[0]


def cmd_load():
    rows = list(csv.DictReader(open(SP / "contacts.csv", encoding="utf-8")))
    by = {}
    for r in rows:
        by.setdefault(r["domain"], []).append(r)
    applied = " ".join((c or "").lower() for (c,) in db.execute("SELECT company FROM jobs WHERE status IN ('applied','sent')"))
    n = skipped = 0
    for dom, rs in by.items():
        r = pick_contact(rs)
        stem = dom.split(".")[0]
        row = db.execute("SELECT 1 FROM spont WHERE email=?", (r["email"],)).fetchone()
        if row:
            continue
        status, reason = "new", ""
        if len(stem) > 3 and stem in re.sub(r"[^a-z0-9 ]", "", applied):
            status, reason = "skipped", "already applied through a job posting"
        db.execute(
            "INSERT INTO spont(email, company, domain, country, track, status, reason) VALUES(?,?,?,?,?,?,?)",
            (r["email"], r["company"], dom, r["country"], r["track"], status, reason),
        )
        n += 1
        skipped += status == "skipped"
    db.commit()
    print(
        f"[load] {n} companies added ({skipped} skipped: already applied). {len(rows) - len(by)} extra contacts at the same companies are not used."
    )


# --------------------------------------------------------------------------- research
def get_page(url):
    try:
        r = requests.get(url, timeout=15, headers=UA, allow_redirects=True)
        if r.status_code != 200 or "html" not in r.headers.get("content-type", ""):
            return None
        return r.text
    except Exception:
        return None


def page_text(raw):
    title = re.search(r"<title[^>]*>(.*?)</title>", raw, re.S | re.I)
    desc = re.search(r"<meta[^>]+(?:name|property)=[\"'](?:og:)?description[\"'][^>]+content=[\"'](.*?)[\"']", raw, re.S | re.I)
    body = re.sub(r"<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
    parts = [
        htmllib.unescape(strip_html(title.group(1))) if title else "",
        htmllib.unescape(desc.group(1)) if desc else "",
        htmllib.unescape(strip_html(body)),
    ]
    return " | ".join(p for p in parts if p)


_BROWSER = {}


def get_page_browser(url):
    """Fallback for sites that build their pages with JavaScript: render them in a real (headless) browser."""
    try:
        from playwright.sync_api import sync_playwright

        if "pw" not in _BROWSER:
            _BROWSER["pw"] = sync_playwright().start()
            _BROWSER["b"] = _BROWSER["pw"].chromium.launch(headless=True)
            _BROWSER["ctx"] = _BROWSER["b"].new_context(locale="en-GB")
        pg = _BROWSER["ctx"].new_page()
        try:
            pg.goto(url, wait_until="domcontentloaded", timeout=30000)
            pg.wait_for_timeout(3500)
            html = pg.content()
        finally:
            pg.close()
        return html
    except Exception:
        return None


def site_info(domain, browser=False):
    getter = get_page_browser if browser else get_page
    texts, careers = [], False
    for base in (f"https://{domain}", f"https://www.{domain}", f"http://{domain}"):
        raw = getter(base)
        if raw and len(page_text(raw)) > 150:
            texts.append(page_text(raw)[:3000])
            break
    if not texts:
        return None, False
    for path in ("/careers", "/jobs", "/carrieres", "/recrutement", "/about", "/a-propos", "/about-us"):
        raw = getter(f"https://{domain}{path}") or getter(f"https://www.{domain}{path}")
        if raw:
            t = page_text(raw)
            careers |= path in ("/careers", "/jobs", "/carrieres", "/recrutement")
            texts.append(t[:1200])
            if len(texts) >= 3:
                break
    return "\n---\n".join(texts), careers


PROFILE_SYS = """You read text taken from a company's website and return JSON about the company. Use ONLY the text; if it does not say, use "unknown".
{"company_name":"", "country":"country of the main office if the text says, else unknown",
 "what_they_do":"one plain factual sentence (max 30 words) about what the company does, builds or sells",
 "tech":["technologies or product areas named in the text"],
 "site_language":"en|fr|de|es|nl|pl|it|other", "english_version":true/false (does the site offer English?),
 "builds_software":"yes|maybe|no"  (yes = clearly builds software or digital products or has engineers; maybe = likely has an IT team, e.g. consulting firm, large company, startup; no = clearly not, e.g. school, clinic, shop, public body),
 "is_home_country": true if the company is based in @COUNTRY@}""".replace("@COUNTRY@", HOME["country"])


def cmd_research(limit=1000):
    rows = db.execute("SELECT * FROM spont WHERE status='new' LIMIT ?", (limit,)).fetchall()
    for r in rows:
        dom, email = r["domain"], r["email"]
        tld = dom.rsplit(".", 1)[-1]
        if NON_EU.search(r["country"] or "") or tld in ("ca", "sa", "ma", "dz", HOME["country_code"].lower()):
            db.execute("UPDATE spont SET status='skipped', reason=? WHERE email=?", ("outside Europe", email))
            db.commit()
            print(f"[research] skip {dom}: outside Europe")
            continue
        text, careers = site_info(dom)
        if not text or len(text) < 120:
            text, careers = site_info(dom, browser=True)  # JavaScript-only site: render it in a real browser
        if not text or len(text) < 120:
            db.execute("UPDATE spont SET status='skipped', reason=? WHERE email=?", ("website not readable (needs a manual look)", email))
            db.commit()
            print(f"[research] skip {dom}: website not readable")
            continue
        try:
            p = llm_json(PROFILE_SYS, f"DOMAIN: {dom}\nCOMPANY (from the list): {r['company']}\n\nWEBSITE TEXT:\n{text[:6500]}")
        except Exception as e:
            print(f"[research] {dom}: model error {e}")
            continue
        country = str(p.get("country") or "unknown")
        reason = ""
        if p.get("is_home_country") is True or HOME["country"].lower() in country.lower():
            reason = "in your home country"
        elif NON_EU.search(country):
            reason = f"outside Europe ({country})"
        elif not (tld in EU_TLD or EUROPE.search(country) or EUROPE.search(r["country"] or "")) and country.lower() == "unknown":
            pass  # unknown place: keep, flagged in review
        elif not (tld in EU_TLD or EUROPE.search(country) or EUROPE.search(r["country"] or "")) and country.lower() != "unknown":
            reason = f"not clearly European ({country})"
        elif str(p.get("builds_software")).lower() == "no":
            reason = "not a software employer"
        elif p.get("site_language") in SKIP_LANG and not p.get("english_version"):
            reason = "German-only website"
        lang = (
            "fr"
            if p.get("site_language") == "fr"
            or re.search(r"france|paris|belgi|suisse|lux", f"{country} {r['country']}", re.I)
            and p.get("site_language") != "en"
            else "en"
        )
        info = json.dumps({**p, "careers_page": careers}, ensure_ascii=False)
        db.execute(
            "UPDATE spont SET status=?, reason=?, info=?, lang=? WHERE email=?", ("skipped" if reason else "researched", reason, info, lang, email)
        )
        db.commit()
        print(
            f"[research] {dom:28s} {'SKIP: ' + reason if reason else 'ok (' + lang + ', ' + str(p.get('builds_software')) + ')'}  {str(p.get('what_they_do'))[:70]}"
        )


# --------------------------------------------------------------------------- prepare
SPONT_SYS = """Write the first TWO paragraphs of a spontaneous application email from the candidate to a company, in {language}. Two short paragraphs separated by a blank line, 80-120 words in total. No greeting, no closing paragraph, no sign-off.
Paragraph 1: the candidate is a software developer applying spontaneously for a {role} role, and one reason this company fits, using ONLY the COMPANY INFO (what it does). No flattery, no claims about the company beyond COMPANY INFO, never say there is an open position.
Paragraph 2: two concrete projects from the FACTS that fit what the company does. Attribute each technology only to the employer/project it is listed under and describe projects exactly as the facts do.
Never say the candidate 'led', 'managed', 'owned' or 'headed' anything: use the verbs the FACTS use (built, migrated, integrated, set up). Rules: first person, plain words, no clichés ('passionate', 'dream', 'I am writing to express'), no filler adjectives ('scalable', 'robust', 'complex'), no metrics, no invented facts, never claim work authorization. {style}
Output only the two paragraphs."""

CLOSING_PARA = {
    "en": "I am willing to relocate anywhere in Europe and am available immediately. My CV and cover letter are attached. Would a short call be possible, or could you tell me who the right person to send this to is?",
    "fr": "Je suis disposé à m'installer en Europe et je suis disponible immédiatement. Mon CV et ma lettre de motivation sont joints. Serait-il possible d'échanger brièvement, ou pourriez-vous m'indiquer la bonne personne à qui l'adresser ?",
}
FILLER = re.compile(r"\b(?:scalables?|robustes?|robust|cutting-edge|passionate|state-of-the-art|high-performance|complex)\s+", re.I)


def assemble(greeting, body, lang):
    body = FILLER.sub("", re.sub(r"\n{3,}", "\n\n", body.strip()))
    paras = [x.strip() for x in re.split(r"\n\s*\n", body) if x.strip()][:2]
    closing = "Cordialement," if lang == "fr" else "Best regards,"
    return "\n\n".join([greeting] + paras + [CLOSING_PARA[lang], closing + "\n" + PROFILE["name"]])


def cmd_polish():
    """Rewrite existing drafts: fixed closing paragraph, filler words removed, letter PDF rebuilt (no model needed)."""
    n = 0
    for r in db.execute("SELECT * FROM spont WHERE status IN ('prepared','approved') AND folder IS NOT NULL").fetchall():
        f = OUTDIR / r["folder"]
        txt = f / "letter.txt"
        if not txt.exists():
            continue
        greeting, paras, _ = letterpdf.parse_letter(txt.read_text(encoding="utf-8"))
        letter = assemble(greeting, "\n\n".join(paras[:2]), r["lang"] or "en")
        txt.write_text(letter, encoding="utf-8")
        info = json.loads(r["info"] or "{}")
        letterpdf.build_pdf(letter, f, LETTER_NAME, PROFILE, info.get("company_name") or r["company"], "Spontaneous application")
        n += 1
    print(f"[polish] {n} letters rewritten")


STYLES = {
    "en": ("English", "Use plain ASCII punctuation only (straight quotes, no dashes or special symbols)."),
    "fr": ("French", "Write natural, polite business French with 'vous'. Accents are fine."),
}


def greeting_for(email, lang):
    local = email.split("@")[0].lower()
    m = re.match(r"^([a-z]{3,})[._-][a-z]{2,}$", local)
    first = m.group(1).capitalize() if m and m.group(1) not in GENERIC_LOCAL and not RECRUIT_LOCAL.search(m.group(1)) else None
    if lang == "fr":
        return f"Bonjour {first}," if first else "Bonjour,"
    return f"Hello {first}," if first else "Dear Hiring Team,"


def cmd_prepare(limit=1000):
    allowed_skills = {s for v in PROFILE["skills"].values() for s in v}
    bullet_ids = {b["id"] for e in PROFILE["experience"] for b in e["bullets"]}
    rows = db.execute("SELECT * FROM spont WHERE status='researched' LIMIT ?", (limit,)).fetchall()
    for r in rows:
        info = json.loads(r["info"])
        lang = r["lang"] or "en"
        company = info.get("company_name") if info.get("company_name") not in (None, "", "unknown") else r["company"]
        folder = OUTDIR / re.sub(r"[^a-z0-9]+", "-", r["domain"].lower())
        folder.mkdir(exist_ok=True)
        try:
            ci = f"Company: {company}\nWhat it does: {info.get('what_they_do')}\nTechnologies / areas named: {', '.join(info.get('tech') or []) or 'not stated'}"
            job = f"SPONTANEOUS APPLICATION for a {PROFILE['target_role']['en']} role.\n{ci}"
            data = json.dumps(
                {
                    "summary_base": PROFILE["base_summary"],
                    "skills": PROFILE["skills"],
                    "experience": [{"id": e["id"], "title": e["title"], "bullets": e["bullets"]} for e in PROFILE["experience"]],
                },
                ensure_ascii=False,
            )
            t = llm_json(documents.TAILOR_SYS, f"CANDIDATE DATA:\n{data}\n\nJOB:\n{job}")
            for k in list(t.get("skills", {})):
                t["skills"][k] = [s for s in t["skills"][k] if s in allowed_skills]
            for e in t.get("experience", []):
                e["bullets"] = [b for b in e["bullets"] if b in bullet_ids]
            t["summary"], bad_sum = grounded(lambda bad: llm_text(documents.SUMMARY_SYS, f"FACTS:\n{facts()}\n\n{job}" + feedback(bad)))
            language, style = STYLES[lang]
            body, bad_let = grounded(
                lambda bad: llm_text(
                    SPONT_SYS.format(role=PROFILE["target_role"][lang], language=language, style=style),
                    f"FACTS:\n{facts()}\n\nCOMPANY INFO:\n{ci}" + feedback(bad),
                )
            )
            letter = assemble(greeting_for(r["email"], lang), body, lang)
            pdf_ok = documents.build_cv(t, folder)
            for ext in ("aux", "log", "out"):
                (folder / f"{CV_NAME}.{ext}").unlink(missing_ok=True)
            (folder / "letter.txt").write_text(letter, encoding="utf-8")
            letterpdf.build_pdf(letter, folder, LETTER_NAME, PROFILE, company, "Spontaneous application")
            subject = (
                ("Candidature spontanée - " if lang == "fr" else "Spontaneous application - ")
                + PROFILE["target_role"][lang]
                + " - "
                + PROFILE["name"]
            )
            problems = [f"summary: {b}" for b in bad_sum] + [f"letter: {b}" for b in bad_let]
            (
                (folder / "warnings.txt").write_text("\n".join(problems), encoding="utf-8")
                if problems
                else (folder / "warnings.txt").unlink(missing_ok=True)
            )
            ok = pdf_ok and (folder / f"{CV_NAME}.pdf").exists() and (folder / f"{LETTER_NAME}.pdf").exists()
            db.execute(
                "UPDATE spont SET status=?, folder=?, subject=?, reason=? WHERE email=?",
                (
                    "prepared" if ok else "failed",
                    folder.name,
                    subject,
                    "; ".join(problems)[:300] if problems else ("" if ok else "PDF build failed"),
                    r["email"],
                ),
            )
            db.commit()
            print(
                f"[prepare] {company[:28]:28s} {lang} -> {folder.name}{' [CHECK unverified claims]' if problems else ''}{'' if ok else ' [PDF FAILED]'}"
            )
        except Exception as e:
            print(f"[prepare] error on {r['domain']}: {e}")


# --------------------------------------------------------------------------- review / approve
def cmd_review():
    rows = db.execute("SELECT * FROM spont WHERE status IN ('prepared','approved','sent') ORDER BY status, company").fetchall()
    cards = []
    for r in rows:
        info = json.loads(r["info"] or "{}")
        letter = (OUTDIR / r["folder"] / "letter.txt").read_text(encoding="utf-8") if r["folder"] else ""
        warn = r["reason"] or ""
        cards.append(
            f'<div class="c"><h3>{htmllib.escape(r["company"])} <small>{htmllib.escape(r["email"])} | {r["status"]} | {r["lang"]}</small></h3>'
            f'<p class="m">{htmllib.escape(str(info.get("what_they_do")))} <i>({htmllib.escape(str(info.get("country")))}; {htmllib.escape(r["domain"])})</i></p>'
            f'<p><b>Subject:</b> {htmllib.escape(r["subject"] or "")}</p>'
            + (f'<p class="w">CHECK: {htmllib.escape(warn)}</p>' if warn else "")
            + f"<pre>{htmllib.escape(letter)}</pre></div>"
        )
    page = (
        "<!doctype html><meta charset=utf-8><title>Spontaneous drafts</title><style>body{font:15px/1.5 system-ui;max-width:820px;margin:20px auto;padding:0 14px;background:#f6f5f2;color:#1d1d1b}"
        ".c{background:#fff;border:1px solid #ddd;border-radius:10px;padding:12px 16px;margin:12px 0}small{color:#777;font-weight:400}.m{color:#555}.w{color:#b3261e}pre{white-space:pre-wrap;font:inherit}"
        "@media(prefers-color-scheme:dark){body{background:#161615;color:#ecebe6}.c{background:#1f1f1d;border-color:#34332f}.m{color:#aaa}}</style>"
        f"<h1>Spontaneous application drafts ({len(rows)})</h1>" + "".join(cards)
    )
    (SP / "review.html").write_text(page, encoding="utf-8")
    print(f"[review] {len(rows)} drafts -> {SP / 'review.html'}")


def cmd_approve(arg="all"):
    if arg == "all":
        n = db.execute("UPDATE spont SET status='approved' WHERE status='prepared' AND (reason IS NULL OR reason='')").rowcount
    else:
        n = 0
        for d in arg.split(","):
            n += db.execute("UPDATE spont SET status='approved' WHERE status='prepared' AND domain=?", (d.strip(),)).rowcount
    db.commit()
    print(f"[approve] {n} approved (drafts with unverified-claim warnings are not approved by 'all'; approve them by domain after checking)")


# --------------------------------------------------------------------------- send
def sent_today_total():
    a = db.execute("SELECT COUNT(*) FROM jobs WHERE sent_at LIKE ?", (dt.date.today().isoformat() + "%",)).fetchone()[0]
    b = db.execute("SELECT COUNT(*) FROM spont WHERE sent_at LIKE ?", (dt.date.today().isoformat() + "%",)).fetchone()[0]
    return a + b


def todays_cap():
    """The daily cap: daily_send_limit in config.yaml."""
    return CFG["email"]["daily_send_limit"]


def build_message(r):
    f = OUTDIR / r["folder"]
    m = email.message.EmailMessage()
    m["From"], m["To"], m["Subject"] = CFG["email"]["from"], r["email"], r["subject"]
    m.set_content((f / "letter.txt").read_text(encoding="utf-8"))
    for name in (CV_NAME, LETTER_NAME):
        pdf = f / f"{name}.pdf"
        m.add_attachment(pdf.read_bytes(), maintype="application", subtype="pdf", filename=f"{name}.pdf")
    return m


def cmd_send(limit=1000):
    pw = mailer.gmail_password()
    if not pw:
        sys.exit("No Gmail App Password: run `python jobbot.py gmail` first.")
    rows = db.execute("SELECT * FROM spont WHERE status='approved' ORDER BY company").fetchall()[:limit]
    cap, fails = todays_cap(), 0
    print(f"[send] {len(rows)} approved; today's cap {cap}, already sent today {sent_today_total()}")
    for i, r in enumerate(rows):
        if sent_today_total() >= cap:
            print("[send] today's cap reached; the rest waits for tomorrow.")
            break
        try:
            m = build_message(r)
            mailer.smtp_send(m, pw)
        except smtplib.SMTPRecipientsRefused as e:
            db.execute("UPDATE spont SET status='failed', reason=? WHERE email=?", (f"address refused: {str(e)[:120]}", r["email"]))
            db.commit()
            fails += 1
            print(f"[send] REFUSED {r['email']}")
            continue
        except Exception as e:
            print(f"[send] STOPPED: {e}. Gmail may be limiting the account; nothing more is sent.")
            break
        db.execute("UPDATE spont SET status='sent', sent_at=? WHERE email=?", (dt.datetime.now().isoformat(timespec="seconds"), r["email"]))
        db.commit()
        print(f"[send] sent -> {r['email']} ({r['company'][:30]})", flush=True)
        if fails >= 5:
            print("[send] too many refused addresses in a row: stopping.")
            break
        if i < len(rows) - 1:
            lo, hi = CFG["email"].get("send_pause", [15, 30])
            time.sleep(random.uniform(lo, hi))


def cmd_manual(path):
    """Companies whose sites cannot be read: company info written by hand in a JSON file {domain: {company_name, country, lang, what_they_do, tech}}.
    They then go through the normal prepare step (tailored CV + letter, fact-checked)."""
    data = json.load(open(path, encoding="utf-8"))
    n = 0
    for dom, info in data.items():
        lang = info.pop("lang", "en")
        info.setdefault("builds_software", "yes")
        info["manual"] = True
        n += db.execute(
            "UPDATE spont SET status='researched', reason='', info=?, lang=? WHERE domain=? AND status IN ('skipped','new')",
            (json.dumps(info, ensure_ascii=False), lang, dom),
        ).rowcount
    db.commit()
    print(f"[manual] {n} companies set to 'researched' with hand-written info")


def cmd_status():
    for s, n in db.execute("SELECT status, COUNT(*) FROM spont GROUP BY status").fetchall():
        print(f"{s:12s} {n}")
    for r, n in db.execute("SELECT reason, COUNT(*) FROM spont WHERE status='skipped' GROUP BY reason ORDER BY 2 DESC LIMIT 8").fetchall():
        print(f"   skipped: {n:3d} {r}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    arg = sys.argv[2] if len(sys.argv) > 2 else None
    {
        "load": cmd_load,
        "research": lambda: cmd_research(int(arg or 1000)),
        "prepare": lambda: cmd_prepare(int(arg or 1000)),
        "review": cmd_review,
        "approve": lambda: cmd_approve(arg or "all"),
        "polish": cmd_polish,
        "manual": lambda: cmd_manual(arg),
        "send": lambda: cmd_send(int(arg or 1000)),
        "status": cmd_status,
    }[cmd]()
