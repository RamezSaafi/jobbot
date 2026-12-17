"""jobbot dashboard: a web page that runs on YOUR computer only, at http://127.0.0.1:8765

    python webapp.py              start it and open the browser   (or double-click start_dashboard.bat)
    python webapp.py --no-browser [--port 8765]

It shows what jobbot already knows (applications, replies, what each email asks you to do, the waiting queue). It can mark a job applied / not for me,
mark a reply as done, open a job folder, start applying to one job (webapply.py fills the form and YOU submit it; an application email goes out only when you press its send button),
read one email from Gmail (read-only: nothing is marked as read), run the normal mail check, and make a CV and
cover letter for a job you add (addjob.py). It never submits a web form.
It goes online only for the Gmail connection jobbot already uses and to read a job link you add.
"""

import ctypes, datetime as dt, email, html, imaplib, json, os, re, secrets, sqlite3, subprocess, sys, threading, time, webbrowser
from contextlib import closing
from email.header import decode_header, make_header
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ARGS = sys.argv[1:]
import cvmatch
import cvcompose
import followup
import mailactions
import mailer
import mailreader
import report
import review
import rules
import settings
from settings import DATA, DB_PATH, HOME, LOGS, ROOT

option = lambda name, default: ARGS[ARGS.index(name) + 1] if name in ARGS else default
PORT = int(option("--port", "8765"))
BIND = option("--host", "127.0.0.1")  # 0.0.0.0 only inside a container, whose port you publish to 127.0.0.1
WEB = ROOT / "web"
TOKEN = secrets.token_urlsafe(24)  # a page from another site cannot know it, so it cannot change anything here
HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
STATIC = {"/app.js": ("app.js", "text/javascript; charset=utf-8"), "/style.css": ("style.css", "text/css; charset=utf-8")}
UNDO = {}  # job id -> (status, applied_at, reasons) before the last change made here
MAIL = {"proc": None, "started": None}
MAIL_LOG = LOGS / "dashboard_mail.log"
ADD = {"proc": None}
APPLY = {"proc": None, "job": None}
APPLY_STATE, APPLY_LOG = LOGS / "apply_state.json", LOGS / "dashboard_apply.log"
APPLY_ANSWERS = {"email": {"y", "e", "m", "n"}, "submitted": {"d", "s", "r"}, "captcha": {""}, "continue": {""}, "watching": {""}}
ADD_REQUEST, ADD_STATE, ADD_LOG = LOGS / "addjob_request.json", LOGS / "addjob.json", LOGS / "addjob.log"
LOCK = threading.Lock()
FOLLOW = {"proc": None}
FOLLOW_LIST, FOLLOW_LOG = LOGS / "followup_send.json", LOGS / "followup.log"


def connect():
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE IF NOT EXISTS reply_handled(id TEXT PRIMARY KEY, handled_at TEXT)")
    mailactions.setup(c)
    mailreader.setup(c)
    return c


def folder_for(db, kind, key):
    """The application folder of a job or of a spontaneous email, or None."""
    if kind == "job":
        r = db.execute("SELECT folder FROM jobs WHERE id=?", (key,)).fetchone()
        base = settings.OUT
    else:
        r = db.execute("SELECT folder FROM spont WHERE email=?", (key,)).fetchone()
        base = DATA / "spontaneous" / "out"
    if not r or not r["folder"]:
        return None
    f = base / Path(r["folder"]).name
    return f if f.is_dir() else None


def files_in(folder):
    if not folder:
        return {"folder": False, "cv": False, "letter": False}
    return {"folder": True, "cv": (folder / f"{settings.CV_NAME}.pdf").exists(), "letter": (folder / f"{settings.LETTER_NAME}.pdf").exists()}


def replies_data(db):
    jobs = {}
    out = []
    for r in db.execute("""SELECT r.*, h.handled_at, a.action, a.todo, a.deadline, a.answered FROM replies r LEFT JOIN reply_handled h ON h.id = r.id
                           LEFT JOIN reply_action a ON a.id = r.id ORDER BY r.received DESC"""):
        role, url = "", ""
        if r["app_kind"] == "job" and r["app_key"]:
            if r["app_key"] not in jobs:
                j = db.execute("SELECT title, url FROM jobs WHERE id=?", (r["app_key"],)).fetchone()
                jobs[r["app_key"]] = ((j["title"] or "").strip(), j["url"] or "") if j else ("", "")
            role, url = jobs[r["app_key"]]
        elif r["app_kind"] == "spont":
            role = "Spontaneous application"
        out.append(
            dict(
                id=r["id"],
                received=r["received"] or "",
                company=r["company"] or "",
                sender=r["from_addr"] or "",
                name=r["from_name"] or "",
                subject=r["subject"] or "",
                category=r["category"] or "other",
                summary=r["summary"] or "",
                needs=bool(r["needs_reply"]) and r["category"] != "rejection",
                done=bool(r["handled_at"]),
                role=role,
                url=url,
                action=r["action"] or "",
                todo=r["todo"] or "",
                deadline=r["deadline"] or "",
                answered=r["answered"] or "",
                closed="",
            )
        )
    refused = {}  # a later "no" from the same company closes what it asked before
    # many employers behind one name
    # fmt: off
    boards = {"join", "taleez", "beetween-software", "free-work", "francetravail", "service-now", "meteojob", "indeed", "linkedin", "reed",
        "himalayas", "xing"}
    # fmt: on
    for r in out:
        if r["category"] == "rejection" and r["company"].lower() not in boards:
            refused[r["company"].lower()] = max(refused.get(r["company"].lower(), ""), r["received"])
    for r in out:
        no = refused.get(r["company"].lower(), "")
        if r["needs"] and no > r["received"]:
            r["closed"] = no[:10]
    return out


def applications_data(db):
    out = []
    for r in report.collect(db):
        kind = "spont" if r["kind"] == "Spontaneous email" else "job"
        files = files_in(folder_for(db, kind, r["key"])) if r.get("key") else files_in(None)
        out.append(
            dict(
                key=r.get("key", ""),
                kind=kind,
                type=r["kind"],
                date=r["date"],
                company=r["company"] or "",
                role=r["role"],
                status=r["status"],
                where=r["where"],
                contact=r["contact"],
                link=r["link"],
                outcome=r["outcome_cat"],
                note=r["outcome_note"] or r["note"],
                files=files,
            )
        )
    return out


def queue_data(db):
    """The same postings, in the same order, as `python jobbot.py apply`."""
    rows = db.execute(
        "SELECT * FROM jobs WHERE status LIKE 'prepared%' ORDER BY (source='manual') DESC, (track IS NOT NULL) DESC, (track='graduate') DESC, (visa_signal='offered') DESC, score DESC"
    ).fetchall()
    skip = set((settings.CFG.get("apply") or {}).get("skip_sources") or [])
    visa = {"offered": "Sponsorship or relocation mentioned", "blocked": "Requires existing work authorization"}
    out = []
    for r in rows:
        if r["source"] != "manual" and (
            rules.seniority_check(r["title"], r["description"])[0] == "too_senior" or (r["source"] or "").split(":")[0] in skip
        ):
            continue
        out.append(
            dict(
                key=r["id"],
                score=r["score"] or 0,
                title=(r["title"] or "").strip(),
                company=r["company"] or "",
                where=r["location"] or "",
                link=r["url"] or "",
                visa=rules.visa_tag(r) or visa.get(r["visa_signal"], ""),
                added=(r["prepared_at"] or "")[:10],
                track=r["track"] or "",
                remote=bool(re.search(r"remote|t[eé]l[eé]travail", f"{r['title']} {r['location']}", re.I)),
                manual=r["source"] == "manual",
                near=bool(cvcompose.home_city(r["location"])),
                files=files_in(folder_for(db, "job", r["id"])),
            )
        )
    return out


def job_detail(db, key):
    r = db.execute("SELECT * FROM jobs WHERE id=?", (key,)).fetchone()
    if not r:
        return None
    f = folder_for(db, "job", key)
    read = lambda name: (f / name).read_text(encoding="utf-8", errors="replace") if f and (f / name).exists() else ""
    return dict(
        reasons=r["reasons"] or "",
        description=html.unescape(re.sub(r"<[^>]+>", " ", r["description"] or ""))[:8000],
        letter=read("letter.txt"),
        warnings=read("warnings.txt"),
        match=cvmatch.label(cvmatch.analyse(r["title"], r["description"])),
    )


def read_email(db, mid):
    """One stored reply, fetched from Gmail as plain text. BODY.PEEK + readonly: it stays unread."""
    if not db.execute("SELECT 1 FROM replies WHERE id=?", (mid,)).fetchone():
        return {"error": "Unknown email."}
    if not mid.isascii() or any(c in mid for c in '"\\\r\n') or mid.startswith("uid-"):
        return {"error": "This email cannot be looked up here. Open it in Gmail."}
    pw = mailer.gmail_password()
    if not pw:
        return {"error": "No Gmail App Password saved. Run: python jobbot.py gmail"}
    M = imaplib.IMAP4_SSL("imap.gmail.com", timeout=25)
    try:
        M.login(settings.CFG["email"]["from"], pw)
        boxes = ["INBOX"]
        for line in M.list()[1] or []:  # archived mail lives in the folder flagged \All, whatever its language
            text = line.decode("utf-8", "ignore")
            if "\\All" in text or "\\Junk" in text:
                boxes.append(text.rsplit(' "/" ', 1)[-1].strip())
        for box in boxes:
            if M.select(box, readonly=True)[0] != "OK":
                continue
            _, data = M.uid("SEARCH", "HEADER", "Message-ID", f'"{mid}"')
            uids = data[0].split()
            if not uids:
                continue
            _, msg = M.uid("FETCH", uids[-1], "(BODY.PEEK[])")
            m = email.message_from_bytes(msg[0][1])
            plain, rich = "", ""
            for p in m.walk():
                if p.get_content_type() not in ("text/plain", "text/html") or "attachment" in str(p.get("Content-Disposition", "")):
                    continue
                try:
                    chunk = (p.get_payload(decode=True) or b"").decode(p.get_content_charset() or "utf-8", "ignore")
                except Exception:
                    continue
                if p.get_content_type() == "text/plain":
                    plain += chunk
                else:
                    rich += chunk
            if not plain.strip():
                rich = re.sub(r"(?is)<(style|script|head)\b.*?</\1>", " ", rich)
                rich = re.sub(r"(?i)<(br|/p|/div|/tr|/li|/h\d)\b[^>]*>", "\n", rich)
                plain = html.unescape(re.sub(r"<[^>]+>", " ", rich))
            plain = re.sub(r"[ \t ‌͏]+", " ", plain.replace("\r", ""))
            plain = re.sub(r"\n\s*\n\s*(\n\s*)+", "\n\n", plain).strip()
            return {"text": plain[:20000], "subject": str(make_header(decode_header(m.get("Subject", ""))))}
        return {"error": "Not found in your mailbox (deleted or moved to spam?). Try 'Open in Gmail'."}
    finally:
        try:
            M.logout()
        except Exception:
            pass


def mail_state():
    p = MAIL["proc"]
    running = bool(p and p.poll() is None)
    tail = MAIL_LOG.read_text(encoding="utf-8", errors="replace")[-1500:] if MAIL_LOG.exists() and MAIL["started"] else ""
    try:
        last = dt.datetime.fromtimestamp((DATA / "latest_replies.md").stat().st_mtime).strftime("%Y-%m-%d %H:%M")
    except OSError:
        last = ""
    return dict(running=running, ok=None if running or not p else p.returncode == 0, log=tail, last=last)


def start_mail_check():
    with LOCK:
        if MAIL["proc"] and MAIL["proc"].poll() is None:
            return
        with open(MAIL_LOG, "w", encoding="utf-8") as log:
            MAIL["proc"] = subprocess.Popen(
                [sys.executable, "-u", str(ROOT / "jobbot.py"), "mail"],
                cwd=ROOT,
                stdout=log,
                stderr=subprocess.STDOUT,
                env={**os.environ, "PYTHONIOENCODING": "utf-8", "JOBBOT_DATA": str(DATA)},
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        MAIL["started"] = dt.datetime.now()


# ── is jobbot searching for offers right now? ──
RUN_STATE = LOGS / "run_state.json"
TASK = {"at": 0.0, "info": {}, "busy": False}
TASK_QUERY = (
    "$t = @(Get-ScheduledTask -TaskName 'jobbot-daily*' -ErrorAction Stop); $i = @($t | Get-ScheduledTaskInfo); "
    "@{running = [bool]($t | Where-Object State -eq 'Running'); "
    "last = [string]($i.LastRunTime | Where-Object { $_.Year -gt 2000 } | Sort-Object | Select-Object -Last 1 | ForEach-Object { $_.ToString('s') }); "
    "next = [string]($i.NextRunTime | Where-Object { $_ } | Sort-Object | Select-Object -First 1 | ForEach-Object { $_.ToString('s') })} | ConvertTo-Json -Compress"
)


def read_task():
    """The Windows scheduled searches (08:00, 20:00 and at log-on). Asked in the background: PowerShell takes a second or two."""
    try:
        if os.name != "nt" or settings.USING_EXAMPLE:
            raise OSError("no scheduled task to look at")
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", TASK_QUERY],
            capture_output=True,
            text=True,
            timeout=40,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
        TASK["info"] = json.loads(out)
    except Exception:
        TASK["info"] = {}
    TASK["at"], TASK["busy"] = time.time(), False


def pid_alive(pid):
    if os.name != "nt":
        try:
            os.kill(int(pid or 0), 0)
            return bool(pid)
        except (OSError, ValueError):
            return False
    kernel = ctypes.windll.kernel32  # os.kill(pid, 0) is NOT a harmless check on Windows
    handle = kernel.OpenProcess(0x1000, False, int(pid or 0))
    if not handle:
        return False
    code = ctypes.c_ulong()
    ok = kernel.GetExitCodeProcess(handle, ctypes.byref(code))
    kernel.CloseHandle(handle)
    return bool(ok) and code.value == 259


def search_status(db):
    if time.time() - TASK["at"] > 20 and not TASK["busy"]:
        TASK["busy"] = True
        threading.Thread(target=read_task, daemon=True).start()
    task = TASK["info"]
    try:
        s = json.loads(RUN_STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        s = {}
    live = bool(s.get("step")) and pid_alive(s.get("pid"))
    running = live or bool(task.get("running"))
    count = lambda since: db.execute("SELECT count(*) FROM jobs WHERE prepared_at >= ?", (since,)).fetchone()[0]
    now = dt.datetime.now()
    return dict(
        known=bool(task) or live,
        asked=TASK["at"] > 0,  # True once Windows was asked: 'not known' then means no scheduled search exists
        running=running,
        step=s["step"] if live else "",
        since=(s.get("started") if live else task.get("last")) if running else "",
        last=task.get("last", ""),
        next=task.get("next", ""),
        today=count(now.date().isoformat()),
        week=count((now - dt.timedelta(days=7)).isoformat()),
    )


def add_state():
    p = ADD["proc"]
    running = bool(p and p.poll() is None)
    try:
        items = json.loads(ADD_STATE.read_text(encoding="utf-8"))["items"]
    except (OSError, ValueError, KeyError):
        items = []
    for i in items:
        if not running and i.get("state") in ("waiting", "working"):
            i.update(state="error", message="Stopped before it finished. Try again (details in data/logs/addjob.log).")
    return dict(running=running, items=items)


def start_add(body):
    """Links (one per line) and/or one pasted posting. Returns an error text, or None once the work has started."""
    field = lambda name, size: str(body.get(name) or "").strip()[:size]
    links = [x.strip() for x in field("links", 6000).splitlines() if x.strip()]
    text = field("text", 40000)
    if not links and not text:
        return "Paste a job link, or the job text."
    if any(not re.match(r"https?://\S+$", x) for x in links):
        return "Each line in the links box must be one link starting with http."
    if text and len(links) > 1:
        return "With pasted text, give only the one link of that job."
    if len(links) > 10:
        return "Ten links at a time at most."
    typed = {k: field(k, 150) for k in ("title", "company", "location")}
    if any(typed.values()) and len(links) > 1:
        return "Title, company and place are for one job: give one link."
    items = [dict(url=links[0] if links else "", text=text, **typed)] if text or len(links) == 1 else [dict(url=x) for x in links]
    with LOCK:
        if ADD["proc"] and ADD["proc"].poll() is None:
            return "Still working on the last ones. Wait until they finish."
        ADD_REQUEST.write_text(json.dumps({"items": items}, ensure_ascii=False), encoding="utf-8")
        ADD_STATE.write_text(
            json.dumps({"items": [dict(input=i["url"] or "pasted text", state="waiting", message="Starting") for i in items]}), encoding="utf-8"
        )
        with open(ADD_LOG, "w", encoding="utf-8") as log:
            ADD["proc"] = subprocess.Popen(
                [sys.executable, "-u", str(ROOT / "addjob.py"), str(ADD_REQUEST), str(ADD_STATE)],
                cwd=ROOT,
                stdout=log,
                stderr=subprocess.STDOUT,
                env={**os.environ, "PYTHONIOENCODING": "utf-8", "JOBBOT_DATA": str(DATA)},
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
    return None


def apply_running():
    return bool(APPLY["proc"] and APPLY["proc"].poll() is None)


def apply_state(db):
    if not APPLY["job"]:
        return {"job": None}
    try:
        st = json.loads(APPLY_STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        st = {"job": APPLY["job"], "seq": 0, "step": "working"}
    r = db.execute("SELECT title, company, url FROM jobs WHERE id=?", (APPLY["job"],)).fetchone()
    st.update(
        title=(r["title"] or "").strip() if r else "",
        company=r["company"] if r else "",
        url=r["url"] if r else "",
        running=apply_running(),
        log=APPLY_LOG.read_text(encoding="utf-8", errors="replace")[-3000:] if APPLY_LOG.exists() else "",
    )
    if not st["running"] and st.get("step") != "finished":
        st.update(step="finished", outcome="It stopped before the end. The details are below.")
    return st


def start_apply(db, key):
    """Returns an error text, or None once the browser work has started."""
    if not db.execute("SELECT 1 FROM jobs WHERE id=? AND status LIKE 'prepared%'", (key,)).fetchone():
        return "This job is no longer waiting in your queue."
    with LOCK:
        if apply_running():
            return "You are already applying to a job. Finish or cancel it first."
        APPLY_STATE.unlink(missing_ok=True)
        with open(APPLY_LOG, "w", encoding="utf-8") as log:
            APPLY["proc"] = subprocess.Popen(
                [sys.executable, "-u", str(ROOT / "webapply.py"), key, str(APPLY_STATE)],
                cwd=ROOT,
                stdin=subprocess.PIPE,
                stdout=log,
                stderr=subprocess.STDOUT,
                env={**os.environ, "PYTHONIOENCODING": "utf-8", "JOBBOT_DATA": str(DATA)},
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        APPLY["job"] = key
    return None


def answer_apply(db, body):
    """Passes one button press on. 'seq' must be the question you were looking at, so a double click can never answer (or send) twice."""
    with LOCK:
        st = apply_state(db)
        step, answer = st.get("step"), str(body.get("a", ""))
        if not st.get("running") or body.get("seq") != st.get("seq") or APPLY.get("answered") == (APPLY["proc"].pid, st.get("seq")):
            return "That question is gone. Look at the panel again."
        if step == "subject":
            answer = " ".join(str(body.get("text", "")).split())[:200]
        elif answer not in APPLY_ANSWERS.get(step, set()) or (step == "email" and answer == "y" and body.get("confirm") is not True):
            return "That answer does not fit this question."
        APPLY["proc"].stdin.write((answer + "\n").encode("utf-8"))
        APPLY["proc"].stdin.flush()
        APPLY["answered"] = (APPLY["proc"].pid, st.get("seq"))
    return None


def stop_apply():
    if apply_running():
        APPLY["proc"].terminate()
        APPLY["proc"].wait(timeout=10)
        review.close_job_folders()
    APPLY["job"] = None


def follow_state():
    p = FOLLOW["proc"]
    running = bool(p and p.poll() is None)
    log = FOLLOW_LOG.read_text(encoding="utf-8", errors="replace")[-1500:] if p and FOLLOW_LOG.exists() else ""
    return dict(running=running, log=log)


def follow_send(body):
    """Sends the follow-ups you ticked and confirmed. Returns an error text, or None once sending has started."""
    emails = [str(x) for x in body.get("emails") or []][:500]
    if not emails or body.get("confirm") is not True:
        return "Choose who to write to, then confirm."
    if settings.USING_EXAMPLE:
        return "These are the example files: nothing is sent for a fictional person."
    with LOCK:
        if FOLLOW["proc"] and FOLLOW["proc"].poll() is None:
            return "Still sending the last ones."
        FOLLOW_LIST.write_text(json.dumps(emails), encoding="utf-8")
        with open(FOLLOW_LOG, "w", encoding="utf-8") as log:
            FOLLOW["proc"] = subprocess.Popen(
                [sys.executable, "-u", str(ROOT / "followup.py"), "send", str(FOLLOW_LIST)],
                cwd=ROOT,
                stdout=log,
                stderr=subprocess.STDOUT,
                env={**os.environ, "PYTHONIOENCODING": "utf-8", "JOBBOT_DATA": str(DATA)},
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
    return None


def change_job(db, key, action):
    """'applied' and 'skip' only act on a waiting job; 'undo' restores what this dashboard changed."""
    r = db.execute("SELECT status, applied_at, reasons FROM jobs WHERE id=?", (key,)).fetchone()
    if not r:
        return False
    if action == "undo":
        if key not in UNDO:
            return False
        db.execute("UPDATE jobs SET status=?, applied_at=?, reasons=? WHERE id=?", (*UNDO.pop(key), key))
    elif action in ("applied", "skip") and (r["status"] or "").startswith("prepared"):
        UNDO[key] = (r["status"], r["applied_at"], r["reasons"])
        if action == "applied":
            db.execute("UPDATE jobs SET status='applied', applied_at=? WHERE id=?", (dt.datetime.now().isoformat(timespec="seconds"), key))
        else:
            db.execute(
                "UPDATE jobs SET status='rejected', reasons=COALESCE(reasons,'') || ' | marked not for me in the dashboard' WHERE id=?", (key,)
            )
    else:
        return False
    db.commit()
    return True


class Handler(BaseHTTPRequestHandler):
    server_version = "jobbot"

    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if not isinstance(body, bytes):
            body = (body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)).encode("utf-8")
        self.send_response(code)
        for k, v in {
            "Content-Type": ctype,
            "Content-Length": str(len(body)),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            **(extra or {}),
        }.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.headers.get("Host") not in HOSTS:  # blocks a web page that points its own domain at this computer
            return self.send(403, {"error": "forbidden"})
        u = urlsplit(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path == "/":
                page = (WEB / "index.html").read_text(encoding="utf-8").replace("__TOKEN__", TOKEN)
                return self.send(
                    200,
                    page,
                    "text/html; charset=utf-8",
                    {"Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'"},
                )
            if u.path in STATIC:
                name, ctype = STATIC[u.path]
                return self.send(200, (WEB / name).read_bytes(), ctype)
            with closing(connect()) as db:
                if u.path == "/api/status":
                    return self.send(200, search_status(db))
                if u.path == "/api/data":
                    return self.send(
                        200,
                        dict(
                            replies=replies_data(db),
                            applications=applications_data(db),
                            queue=queue_data(db),
                            followups=followup.listing(db),
                            follow=follow_state(),
                            mail=mail_state(),
                            search=search_status(db),
                            home=dict(city=HOME["city"], cities=HOME["cities"], country=HOME["country"]),
                            updated=dt.datetime.now().strftime("%H:%M"),
                        ),
                    )
                if u.path == "/api/mail":
                    return self.send(200, mail_state())
                if u.path == "/api/add":
                    return self.send(200, add_state())
                if u.path == "/api/followup":
                    return self.send(200, follow_state())
                if u.path == "/api/apply":
                    return self.send(200, apply_state(db))
                if u.path == "/api/job":
                    d = job_detail(db, q.get("key", ""))
                    return self.send(200 if d else 404, d or {"error": "not found"})
                if u.path == "/api/email":
                    return self.send(200, read_email(db, q.get("id", "")))
                if u.path == "/file":
                    f = folder_for(db, "spont" if q.get("kind") == "spont" else "job", q.get("key", ""))
                    name = {"cv": settings.CV_NAME, "letter": settings.LETTER_NAME}.get(q.get("name"))
                    if f and name and (f / f"{name}.pdf").exists():
                        return self.send(
                            200, (f / f"{name}.pdf").read_bytes(), "application/pdf", {"Content-Disposition": f'inline; filename="{name}.pdf"'}
                        )
            return self.send(404, {"error": "not found"})
        except (BrokenPipeError, ConnectionError):
            pass
        except Exception as e:
            self.send(500, {"error": f"{type(e).__name__}: {str(e)[:200]}"})

    def do_POST(self):
        if self.headers.get("Host") not in HOSTS or not secrets.compare_digest(self.headers.get("X-Token", ""), TOKEN):
            return self.send(403, {"error": "Reload the page: the dashboard was restarted."})
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length > 300000:
                return self.send(413, {"error": "That text is too long."})
            body = json.loads(self.rfile.read(length) or b"{}")
            path = urlsplit(self.path).path
            if path == "/api/mailcheck":
                start_mail_check()
                return self.send(200, mail_state())
            if path == "/api/add":
                problem = start_add(body)
                return self.send(400 if problem else 200, {"error": problem} if problem else add_state())
            if path == "/api/followup/send":
                problem = follow_send(body)
                return self.send(409 if problem else 200, {"error": problem} if problem else follow_state())
            with closing(connect()) as db:
                if path == "/api/followup/skip":
                    followup.skip(db, str(body.get("email", "")))
                    return self.send(200, {"ok": True})
                if path in ("/api/apply", "/api/apply/answer"):
                    problem = start_apply(db, str(body.get("key", ""))) if path == "/api/apply" else answer_apply(db, body)
                    return self.send(409 if problem else 200, {"error": problem} if problem else apply_state(db))
                if path == "/api/apply/stop":
                    stop_apply()
                    return self.send(200, {"job": None})
                if path == "/api/job":
                    ok = change_job(db, str(body.get("key", "")), body.get("action"))
                    return self.send(200 if ok else 409, {"ok": ok} if ok else {"error": "This job changed in the meantime. Reload the page."})
                if path == "/api/reply":
                    mid = str(body.get("id", ""))
                    if body.get("done"):
                        db.execute("INSERT OR REPLACE INTO reply_handled VALUES (?,?)", (mid, dt.datetime.now().isoformat(timespec="seconds")))
                    else:
                        db.execute("DELETE FROM reply_handled WHERE id=?", (mid,))
                    db.commit()
                    return self.send(200, {"ok": True})
                if path == "/api/kind":
                    ok = mailreader.correct(db, str(body.get("id", "")), str(body.get("kind", "")))
                    return self.send(200 if ok else 404, {"ok": ok} if ok else {"error": "Unknown email."})
                if path == "/api/folder":
                    kind = "spont" if body.get("kind") == "spont" else "job"
                    f = folder_for(db, kind, str(body.get("key", "")))
                    if not f:
                        return self.send(404, {"error": "No folder for this one."})
                    if os.name != "nt":
                        return self.send(409, {"error": f"Opening folders only works on Windows. It is here: {f}"})
                    if kind == "job":
                        review.open_job_folder(f)  # exactly one job folder open at a time
                    else:
                        os.startfile(f)
                    return self.send(200, {"ok": True})
            return self.send(404, {"error": "not found"})
        except Exception as e:
            self.send(500, {"error": f"{type(e).__name__}: {str(e)[:200]}"})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # on Windows "reuse" would let a second copy share the port silently


def main():
    address = f"http://127.0.0.1:{PORT}"
    try:
        server = Server((BIND, PORT), Handler)  # by default this computer only: not reachable from the network
    except OSError:
        print(f"The dashboard seems to be running already: {address}")
        if "--no-browser" not in ARGS:
            webbrowser.open(address)
        return
    print(f"jobbot dashboard: {address}\nKeep this window open while you use it. Close it (or press Ctrl+C) to stop.")
    if "--no-browser" not in ARGS:
        threading.Timer(0.6, webbrowser.open, (address,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
