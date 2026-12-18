"""Is a posting still online? Plus adding one by hand."""

import datetime as dt
import hashlib
import re

import requests

from documents import cmd_prepare
from fetchers import FRANCE_TRAVAIL, TMT_DETAIL, eures_detail, francetravail_open, is_fiondr
from llm import ensure_ollama
from rules import english_ok, evaluate, find_email, language_ok, visa_signal
from store import db, folder_of, set_status


def ats_alive(url):
    """Ask the employer's own job system whether a posting still exists. Ashby and Greenhouse answer through their public APIs; unknown systems count as alive."""
    try:
        m = re.match(r"https?://jobs\.ashbyhq\.com/([^/?#]+)/([0-9a-f\-]{36})", url or "")
        if m:
            jobs = requests.get(f"https://api.ashbyhq.com/posting-api/job-board/{m.group(1)}", timeout=30).json().get("jobs", [])
            return any(j.get("id") == m.group(2) or (j.get("jobUrl") or "").rstrip("/").endswith(m.group(2)) for j in jobs)
        m = re.match(r"https?://(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/([^/?#]+)/jobs/(\d+)", url or "")
        if m:
            return requests.get(f"https://boards-api.greenhouse.io/v1/boards/{m.group(1)}/jobs/{m.group(2)}", timeout=30).status_code != 404
    except Exception:
        pass
    return True


def page_alive(url):
    """True unless the posting's own page answers 404/410 or redirects to an error page. Unknown (network trouble, bot wall) counts as alive."""
    try:
        x = requests.get(url, timeout=30, headers={"User-Agent": "Mozilla/5.0"}, allow_redirects=True)
        return not (x.status_code in (404, 410) or re.search(r"[?&]error=", x.url)) and ats_alive(x.url)
    except Exception:
        return True


CLOSED_TEXT = re.compile(
    r"no longer (?:available|accepting|open|active)|(?:position|job|vacancy|role|posting|offer)\s+(?:has been|is|was)\s+(?:filled|closed|removed|expired|taken down)|job (?:posting )?(?:not found|has expired|is closed)|"
    r"this (?:job|position|vacancy|posting) (?:is )?(?:no longer|has expired|has been (?:filled|closed|removed))|page (?:you(?:'re| are) looking for )?(?:cannot|can't|could not) be found|we couldn't find (?:that|this) (?:job|page)|"
    r"(?:ya no est[aá] disponible|oferta (?:finalizada|cerrada|caducada)|puesto (?:cubierto|cerrado))|"
    r"(?:cette offre (?:n'est plus|a (?:été|ete) (?:pourvue|supprim))|offre (?:expir|pourvue|n'est plus disponible)|poste (?:pourvu|n'est plus))|"
    r"(?:diese stelle (?:ist|wurde)|stelle (?:ist )?(?:nicht mehr|bereits) (?:verf|besetzt)|anzeige (?:ist )?abgelaufen)|"
    r"(?:annuncio (?:non pi[uù]|scaduto|chiuso)|offerta (?:scaduta|chiusa|non pi[uù] disponibile)|posizione (?:chiusa|non pi[uù] disponibile))|"
    r"(?:oferta (?:n[aã]o est[aá] mais|expirou|encerrada)|vaga (?:encerrada|preenchida))|(?:oferta (?:jest )?(?:nieaktualna|wygas)|og[łl]oszenie (?:wygas|jest nieaktualne))|"
    r"(?:stillingen er (?:ikke lenger|utl[oø]pt)|tjänsten är (?:inte längre|tillsatt)|ansökningstiden har gått ut|haku on p[aä][aä]ttynyt|paikka on t[aä]ytetty|vacature (?:is )?(?:vervuld|gesloten|niet meer))",
    re.I,
)


def posting_state(url):
    """'open', 'closed' or 'unknown' for one posting. Asks the employer's own system where it has an API (Ashby, Greenhouse, Lever, Workable, SmartRecruiters, Workday, BambooHR, EURES, Arbeitnow),
    otherwise reads the page: 404/410, a redirect to a listing or home page, or 'no longer available' wording in the languages we apply in => closed.
    A page that needs JavaScript (empty shell), a bot wall or a network error => unknown (the caller decides)."""
    H = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
    try:
        u = url or ""
        if "europa.eu/eures" in u:
            info = eures_detail(u)
            if info and info.get("gone"):
                return "closed"
            return "open" if info else "unknown"
        if re.search(r"arbeitnow\.", u):
            p = requests.get(u, timeout=30, headers={"User-Agent": "Mozilla/5.0"})
            if p.status_code in (404, 410):
                return "closed"  # 'This job posting has been removed'
            x = requests.get(u.split("?")[0].rstrip("/") + "/apply", timeout=30, headers={"User-Agent": "Mozilla/5.0"}, allow_redirects=True)
            if x.status_code >= 400 or re.search(r"[?&]error=|/404", x.url) or not ats_alive(x.url):
                return "closed"
            return "open"

        def api(resp):
            if resp.status_code in (404, 410):
                return "closed"
            return "open" if resp.status_code == 200 else "unknown"

        m = re.match(r"https?://jobs\.lever\.co/([^/?#]+)/([0-9a-f\-]{36})", u)
        if m:
            return api(requests.get(f"https://api.lever.co/v0/postings/{m.group(1)}/{m.group(2)}", timeout=30))
        m = re.match(r"https?://apply\.workable\.com/(?:([^/?#]+)/)?j/([0-9A-Fa-f]{8,12})", u)
        if m:
            slug = m.group(1)
            if not slug or slug == "j":  # apply.workable.com/j/CODE redirects to the account's own URL
                slug = (
                    re.match(r"https?://apply\.workable\.com/([^/?#]+)/j/", requests.get(u, timeout=30, headers=H, allow_redirects=True).url)
                    or [None, None]
                )[1]
            if slug:
                return api(requests.get(f"https://apply.workable.com/api/v2/accounts/{slug}/jobs/{m.group(2)}", timeout=30, headers=H))
        if re.match(
            r"https?://jobs\.workable\.com/view/", u
        ):  # 410 once the job is gone; an open one is a JavaScript page with only the title to read
            return api(requests.get(u, timeout=30, headers={"User-Agent": "Mozilla/5.0"}))
        m = re.match(r"https?://(?:www\.)?jobs\.smartrecruiters\.com/([^/?#]+)/(\d{6,})", u)
        if m:
            return api(requests.get(f"https://api.smartrecruiters.com/v1/companies/{m.group(1)}/postings/{m.group(2)}", timeout=30, headers=H))
        m = re.match(r"https?://([^/.]+)\.wd\d+\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([^/?#]+)/job/(.+)", u)
        if m:  # Workday answers 200 for an open job and 403/404 for one that is gone
            x = requests.get(f"https://{u.split('/')[2]}/wday/cxs/{m.group(1)}/{m.group(2)}/job/{m.group(3).split('?')[0]}", timeout=30, headers=H)
            return "open" if x.status_code == 200 else ("closed" if x.status_code in (403, 404, 410) else "unknown")
        m = re.match(r"https?://([^/.]+)\.bamboohr\.com/careers/(\d+)", u)
        if m:
            x = requests.get(f"https://{m.group(1)}.bamboohr.com/careers/{m.group(2)}/detail", timeout=30, headers=H)
            return "closed" if x.status_code in (404, 410) else ("open" if x.status_code == 200 and len(x.text) > 200 else "unknown")
        if re.match(r"https?://(?:jobs\.ashbyhq\.com|(?:job-)?boards(?:\.eu)?\.greenhouse\.io)/", u):
            return "open" if ats_alive(u) else "closed"
        m = re.search(r"tyomarkkinatori\.fi/.*/([0-9a-f]{8}-[0-9a-f\-]{27})", u)
        if m:  # Job Market Finland: the detail endpoint answers 200 while the posting is open, 404 once it is gone
            x = requests.get(TMT_DETAIL % m.group(1), timeout=30, headers=H)
            if x.status_code == 404:
                return "closed"
            if x.status_code != 200:
                return "unknown"
            end = ((x.json().get("application") or {}).get("expires") or "")[:10]
            return "closed" if end and end < dt.date.today().isoformat() else "open"
        if re.search(r"myjobs\.adp\.com|careers\.capgemini\.com|emp\.jobylon\.com|wellfound\.com|himalayas\.app", u):
            return "unknown"  # JavaScript pages that look the same open or closed
        if not ats_alive(u):
            return "closed"
        x = requests.get(u, timeout=30, headers={"User-Agent": "Mozilla/5.0"}, allow_redirects=True)
        if x.status_code in (404, 410):
            return "closed"
        if x.status_code >= 400:
            return "unknown"  # bot wall / server trouble
        if re.search(r"[?&]error=", x.url):
            return "closed"
        a, b = [p for p in re.sub(r"[?#].*", "", u).split("/")[3:] if p], [p for p in re.sub(r"[?#].*", "", x.url).split("/")[3:] if p]
        if len(a) >= 2 and len(b) <= max(0, len(a) - 2):
            return "closed"  # a deep job link that ends on a list or home page: the job is gone
        body = re.sub(r"\s+", " ", re.sub(r"<(script|style)[^>]*>.*?</\1>|<[^>]+>", " ", x.text, flags=re.S))
        if CLOSED_TEXT.search(body[:3000]) or CLOSED_TEXT.search(body[-1500:]):
            return "closed"
        return "open" if len(body) > 600 else "unknown"  # a near-empty page is a JavaScript shell: nothing to read
    except Exception:
        return "unknown"


def posting_alive(url):
    return posting_state(url) != "closed"


def cmd_check(budget=None):
    """Re-verify that prepared postings are still live on their company board; mark vanished ones 'closed'.
    budget = seconds this may take at most (apply uses it, so a slow site can never keep you waiting): the postings not reached are simply checked next time.
    """
    import time

    t0 = time.time()
    live = {}  # source -> set of ids currently listed (None if the board could not be read)

    def listing(source):
        kind, _, slug = source.partition(":")
        try:
            if kind == "greenhouse":
                return {str(j["id"]) for j in requests.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs", timeout=(5, 15)).json()["jobs"]}
            if kind == "ashby":
                return {
                    j["jobUrl"].rstrip("/").rsplit("/", 1)[-1]
                    for j in requests.get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}", timeout=(5, 15)).json()["jobs"]
                }
        except Exception as e:
            print(f"[check] could not read {source}: {e}")
        return None  # no list, or it could not be read: the posting itself is asked below (Lever too: some of its lists take minutes to download)

    def arbeitnow_open(url):
        """Arbeitnow keeps listing jobs after the employer closed them; its Apply link then lands on an error page of the employer's board."""
        try:
            x = requests.get(url.split("?")[0].rstrip("/") + "/apply", timeout=30, headers={"User-Agent": "Mozilla/5.0"}, allow_redirects=True)
            return not (x.status_code >= 400 or "error=true" in x.url or re.search(r"[?&]error=", x.url) or "/404" in x.url) and ats_alive(x.url)
        except Exception:
            return True  # cannot tell: leave it

    closed, unsure = 0, []

    def gone(r):
        """For every board without a listing above: ask the posting itself. Pages that cannot be read (bot wall, server error) are kept and named at the end."""
        # LinkedIn limits programs after a few requests, so it is never asked here
        state = "unknown" if "linkedin.com" in (r["url"] or "") else posting_state(r["url"])
        if state == "unknown":
            unsure.append(f"{r['title'].strip()[:45]} @ {r['company'][:22]}")
        if state != "closed":
            return False
        set_status(r["id"], "closed")
        print(f"[check] CLOSED: {r['title'].strip()} @ {r['company']}")
        return True

    rows_c = db.execute("SELECT * FROM jobs WHERE status LIKE 'prepared%'").fetchall()
    if budget:
        import random

        random.shuffle(rows_c)  # a time limit must not always cut off the same postings
    print(f"[check] verifying that {len(rows_c)} waiting posting(s) are still open ...", flush=True)
    for i, r in enumerate(rows_c):
        if budget and time.time() - t0 > budget:
            print(f"[check] time limit ({budget}s) reached after {i} of {len(rows_c)}: the rest are checked next time", flush=True)
            break
        if i and i % 25 == 0:
            print(f"[check] {i}/{len(rows_c)} verified ...", flush=True)
        if (r["source"] or "") == "eures":
            if FRANCE_TRAVAIL.search(r["url"] or ""):  # (after scoring the url is the employer's apply link)
                if not francetravail_open(r["url"]):
                    set_status(r["id"], "closed")
                    closed += 1
                    print(f"[check] CLOSED: {r['title'].strip()} @ {r['company']}")
            elif gone(r):
                closed += 1
            continue
        if (r["source"] or "") == "arbeitnow" and not arbeitnow_open(r["url"]):
            set_status(r["id"], "closed")
            closed += 1
            print(f"[check] CLOSED: {r['title'].strip()} @ {r['company']}")
            continue
        if (
            len(r["description"] or "") > 300
            and not language_ok((r["title"] or "") + " " + (r["description"] or ""))
            and not english_ok(r["description"])
        ):  # safety net: a restored or old row can never keep a posting written in a language you do not speak
            set_status(
                r["id"], "rejected", reasons=(r["reasons"] or "") + " | posting written in a language you do not speak (language check at apply time)"
            )
            closed += 1
            print(f"[check] CLOSED (language): {r['title'].strip()} @ {r['company']}")
            continue
        if is_fiondr(r["source"], r["url"], r["description"]):
            set_status(r["id"], "rejected", reasons=(r["reasons"] or "") + " | Fiondr listing (paid placement marketplace, not free)")
            closed += 1
            print(f"[check] CLOSED (Fiondr): {r['title'].strip()} @ {r['company']}")
            continue
        if re.search(
            r"whatjobs\.com|joppy\.me|jobleads\.com|echojobs\.io", r["url"] or ""
        ):  # aggregator redirect links land on the aggregator's home page: never a real posting
            set_status(r["id"], "rejected", reasons="link is an aggregator redirect (whatjobs/joppy/jobleads): no real posting")
            closed += 1
            print(f"[check] CLOSED (aggregator link): {r['title'].strip()} @ {r['company']}")
            continue
        if (r["source"] or "") in (
            "freehire",
            "tyomarkkinatori",
        ):  # these link to many different employer systems: ask the posting itself, every time
            if not posting_alive(r["url"]):
                set_status(r["id"], "closed")
                closed += 1
                print(f"[check] CLOSED: {r['title'].strip()} @ {r['company']}")
            continue
        if r["source"] not in live:
            live[r["source"]] = listing(r["source"])
        ids = live[r["source"]]
        if ids is None:  # no list of open jobs for this board (SmartRecruiters, Workable, Workday, Reed ...) or it could not be read
            if not (r["source"] or "").startswith("arbeitnow") and gone(r):
                closed += 1
            continue
        gh = re.search(
            r"gh_jid=(\d+)", r["url"]
        )  # company-hosted Greenhouse pages (stripe.com/jobs/search?gh_jid=...) carry the real ID in the query
        jid = gh.group(1) if gh else r["url"].rstrip("/").split("?")[0].rsplit("/", 1)[-1]
        if jid not in ids:
            set_status(r["id"], "closed")
            closed += 1
            print(f"[check] CLOSED: {r['title'].strip()} @ {r['company']}")
            continue
        if not page_alive(r["url"]):  # a board's API can still list a posting whose page is already gone (404)
            set_status(r["id"], "closed")
            closed += 1
            print(f"[check] CLOSED (page gone): {r['title'].strip()} @ {r['company']}")
    print(f"[check] {closed} posting(s) no longer open")
    if unsure:
        print(f"[check] {len(unsure)} could not be checked (the site blocks programs): open these yourself before applying: " + "; ".join(unsure))


def cmd_add():
    """Add any job you found yourself (LinkedIn, a company site, a recruiter message): paste it, get a tailored CV + letter."""
    print("Add a job. Paste the details; nothing is sent anywhere.")
    url = input("Job URL: ").strip()
    company = input("Company: ").strip()
    title = input("Job title: ").strip()
    location = input("Location (e.g. Paris, France): ").strip()
    print("Paste the full job description, then type END on its own line:")
    lines = []
    while (line := input()).strip() != "END":
        lines.append(line)
    desc = "\n".join(lines)
    jid = hashlib.sha1((url or title + company).encode()).hexdigest()[:12]
    db.execute(
        "INSERT OR REPLACE INTO jobs(id,source,title,company,location,url,description,contact_email,visa_signal,status) VALUES(?,?,?,?,?,?,?,?,?,'new')",
        (jid, "manual", title, company, location, url, desc, find_email(desc), visa_signal(desc)),
    )
    db.commit()
    r = db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
    ensure_ollama()
    if r["visa_signal"] == "blocked":
        print("WARNING: this posting seems to require existing work authorization.")
    if not language_ok(desc):
        print("WARNING: the posting looks like it is written in a language you do not speak.")
    score, reasons, family = evaluate(r)
    print(f"Fit score {score} [{family}]: {reasons}")
    set_status(jid, "scored", score=score, reasons=reasons)  # you chose this job, so it is prepared whatever the score
    cmd_prepare()
    print(
        f"Done. Files are in data\\out\\{folder_of(db.execute('SELECT * FROM jobs WHERE id=?', (jid,)).fetchone()).name}. Run: python jobbot.py review"
    )
