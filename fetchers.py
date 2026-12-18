"""One fetch_* function per job source (public APIs and feeds), and the fetch command that stores new postings."""

import hashlib
import json
import os
import re
import threading

import requests

from places import is_au, is_gulf, is_uk
from rules import (
    BAD_LOCALPART,
    BLOCKED_COMPANIES,
    UK_SPONSOR_MARK,
    YEARS_RE,
    find_email,
    passes_filters,
    passes_graduate_filters,
    strip_html,
    title_excluded,
    title_wanted,
    track_of,
    visa_signal,
)
from settings import CFG, DATA, HOME
from store import db


def fetch_arbeitnow():
    """Arbeitnow's public API (Germany-centred, many English tech jobs, visa flags): all pages, with a browser-like header and retries."""
    headers = {"User-Agent": "Mozilla/5.0 (compatible; jobbot)", "Accept": "application/json"}
    for page in range(1, 41):
        d = None
        for attempt in range(3):
            try:
                d = requests.get("https://www.arbeitnow.com/api/job-board-api", params={"page": page}, headers=headers, timeout=30).json()
                break
            except Exception:
                import time

                time.sleep(2 + 2 * attempt)
        if not d or not d.get("data"):
            break
        for j in d["data"]:
            desc = strip_html(j.get("description"))
            if j.get("visa_sponsorship"):
                desc += " Visa sponsorship offered."
            yield dict(
                source="arbeitnow",
                title=j["title"],
                company=j["company_name"],
                location=j.get("location", "") + (" remote" if j.get("remote") else ""),
                url=j["url"],
                description=desc,
            )


def http_json(url, tries=3, **kw):
    """GET a JSON document; retries on timeouts / empty or truncated replies (they happen when hundreds of boards are read in parallel)."""
    import time

    kw.setdefault("timeout", 30)
    kw.setdefault("headers", {"User-Agent": "Mozilla/5.0 (compatible; jobbot personal job search)"})
    for attempt in range(tries):
        try:
            return requests.get(url, **kw).json()
        except Exception:
            if attempt == tries - 1:
                raise
            time.sleep(3 * (attempt + 1))


WORKABLE_SLOTS = threading.Semaphore(2)
RECRUITEE_SLOTS = threading.Semaphore(4)  # Recruitee answers with an empty page when too many of its boards are asked at once


def fetch_greenhouse(board):
    d = http_json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs", params={"content": "true"})
    for j in d.get("jobs", []):
        import html

        yield dict(
            source=f"greenhouse:{board}",
            title=j["title"],
            company=board,
            location=j.get("location", {}).get("name", ""),
            url=j["absolute_url"],
            description=strip_html(html.unescape(j.get("content", ""))),
        )


def lever_text(j):
    """Lever keeps the duties and requirements in `lists`, apart from the introduction. Without them '3+ years of experience' is never seen."""
    import html

    lists = [f"{x.get('text') or ''}: {strip_html(html.unescape(x.get('content') or ''))}" for x in j.get("lists") or []]
    return "\n".join(t for t in [j.get("descriptionPlain") or "", *lists, j.get("additionalPlain") or ""] if t.strip())


def fetch_lever(co):
    for j in http_json(f"https://api.lever.co/v0/postings/{co}", params={"mode": "json"}):
        yield dict(
            source=f"lever:{co}",
            title=j["text"],
            company=co,
            location=j.get("categories", {}).get("location", ""),
            url=j["hostedUrl"],
            description=lever_text(j),
        )


def fetch_ashby(board):
    for j in http_json(f"https://api.ashbyhq.com/posting-api/job-board/{board}").get("jobs", []):
        yield dict(
            source=f"ashby:{board}",
            title=j["title"],
            company=board,
            location=(j.get("location") or "") + (" remote" if j.get("isRemote") else ""),
            url=j["jobUrl"],
            description=j.get("descriptionPlain") or strip_html(j.get("descriptionHtml")),
        )


def fetch_recruitee(co):
    with RECRUITEE_SLOTS:
        offers = http_json(f"https://{co}.recruitee.com/api/offers/").get("offers", [])
    for j in offers:
        yield dict(
            source=f"recruitee:{co}",
            title=j["title"],
            company=co,
            location=f"{j.get('location', '')} {j.get('country', '')}".strip(),
            url=j["careers_url"],
            description=strip_html(j.get("description")) + " " + strip_html(j.get("requirements")),
        )


def fetch_personio(co):
    """Personio XML feed. A posting has a text only in the languages the employer wrote it in, so read the English feed first, then the default one."""
    import xml.etree.ElementTree as ET

    def read(query):
        root = ET.fromstring(requests.get(f"https://{co}.jobs.personio.de/xml{query}", timeout=30).content)
        return {
            p.findtext("id", ""): (p, " ".join(strip_html(d.findtext("value", "")) for d in p.iter("jobDescription")).strip())
            for p in root.findall("position")
        }

    jobs = read("?language=en")
    if not jobs or any(not text for _, text in jobs.values()):
        for pid, (p, text) in read("").items():
            if pid not in jobs or not jobs[pid][1]:
                jobs[pid] = (p, text)
    for pid, (p, text) in jobs.items():
        years = re.fullmatch(r"(\d+)-(\d+)", p.findtext("yearsOfExperience") or "")
        if text and years and not YEARS_RE.search(text):
            text += f" Required: {years.group(1)} to {years.group(2)} years of experience (from the employer's form)."
        yield dict(
            source=f"personio:{co}",
            title=p.findtext("name", ""),
            company=co,
            location=p.findtext("office", ""),
            url=f"https://{co}.jobs.personio.de/job/{pid}",
            description=text,
        )


def fetch_workable(co):
    with WORKABLE_SLOTS:  # Workable answers 429 when many boards are asked at once: 2 at a time, patient retries
        import time

        time.sleep(1)
        d = http_json(f"https://apply.workable.com/api/v1/widget/accounts/{co}", tries=6, params={"details": "true"})
    for j in d.get("jobs", []):
        yield dict(
            source=f"workable:{co}",
            title=j["title"],
            company=d.get("name") or co,
            location=f"{j.get('city', '')} {j.get('country', '')}".strip(),
            url=j["url"],
            description=strip_html(j.get("description")),
        )


def fetch_jobtech(query):
    """Sweden's national job bank (Arbetsformedlingen JobTech, free and official). The 'slug' in config is the search query."""
    for offset in (0, 100, 200):
        d = requests.get("https://jobsearch.api.jobtechdev.se/search", params={"q": query, "limit": 100, "offset": offset}, timeout=30).json()
        for h in d.get("hits", []):
            if h.get("removed"):
                continue
            city = (h.get("workplace_address") or {}).get("municipality") or ""
            ad = h.get("application_details") or {}
            how = ""  # the apply-by-email address lives in application_details, not in the ad text: add it so find_email sees it
            if ad.get("email"):
                how += f"\n\nHow to apply: send your application by email to {ad['email']}" + (
                    f" and state the reference: {ad['reference']}" if ad.get("reference") else ""
                )
            yield dict(
                source=f"jobtech:{query}",
                title=(h.get("headline") or "").strip(),
                company=(h.get("employer") or {}).get("name") or "?",
                location=f"{city}, Sweden",
                url=h.get("webpage_url") or ad.get("url") or "",
                description=((h.get("description") or {}).get("text") or "") + how,
            )
        if len(d.get("hits", [])) < 100:
            break


def fetch_landing(_):
    """Landing.jobs: Europe-focused board with relocation/visa-friendly roles (open API, small)."""
    for offset in (0, 50):
        js = requests.get("https://landing.jobs/api/v1/jobs", params={"limit": 50, "offset": offset}, timeout=30).json()
        for j in js:
            locs = j.get("locations") or []
            where = "; ".join(f"{l.get('city', '')}, {l.get('country_code', '')}" for l in locs) + (" remote" if j.get("remote") else "")
            extra = " Relocation support provided." if j.get("relocation_paid") else ""
            yield dict(
                source="landing",
                title=j["title"],
                company=(j["url"].split("/at/")[-1].split("/")[0] if "/at/" in j["url"] else "landing.jobs"),
                location=where,
                url=j["url"],
                description=strip_html(" ".join(str(j.get(k) or "") for k in ("role_description", "main_requirements", "nice_to_have"))) + extra,
            )
        if len(js) < 50:
            break


def fetch_relocateme(_):
    """relocate.me: every job on it comes with relocation and/or visa support. Reads only the public listing pages (robots.txt allows them), politely, and opens a job page
    only when its title already looks like a developer role."""
    import time, html as htmllib

    S = CFG["search"]
    headers = {"User-Agent": "Mozilla/5.0 (compatible; jobbot personal job search)"}
    seen = set()
    for page in range(1, 31):
        try:
            t = requests.get("https://relocate.me/international-jobs", params={"page": page}, headers=headers, timeout=40).text
        except Exception:
            break
        found = re.findall(r'href="(/([a-z\-]+)/([a-z\-]+)/([a-z0-9\-]+)/([a-z0-9\-]+-\d+))"[^>]*>\s*(?:<[^>]+>\s*)*([^<]{6,100})<', t)
        new = [f for f in found if f[0] not in seen]
        if not new:
            break
        for path, country, city, company, slug, title in new:
            seen.add(path)
            title = htmllib.unescape(title).strip()
            tl = title.lower()
            if not any(k in tl for k in S["title_include"]) or title_excluded(tl):
                continue
            time.sleep(0.6)
            try:
                d = requests.get("https://relocate.me" + path, headers=headers, timeout=40).text
            except Exception:
                continue
            body = htmllib.unescape(strip_html(re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", d, flags=re.S)))
            yield dict(
                source="relocateme",
                title=title,
                company=company.replace("-", " ").title(),
                location=f"{city.replace('-', ' ').title()}, {country.replace('-', ' ').title()}",
                url="https://relocate.me" + path,
                description=body[:6000] + " Relocation and visa support offered (listed on relocate.me).",
            )
        time.sleep(0.6)


TMT_SEARCH = "https://tyomarkkinatori.fi/api/jobpostingfulltext/search/v2/search"
TMT_DETAIL = "https://tyomarkkinatori.fi/api/jobposting-new/v1/public/jobpostings/%s"
# fmt: off
TMT_QUERIES = ["junior developer", "software developer", "software engineer", "full stack", "frontend developer", "backend developer",
    "web developer", "graduate software", "trainee developer", "react developer", "java developer", "python developer", "mobile developer",
    "node.js developer", "kehittäjä", "ohjelmistokehittäjä"]
# fmt: on


def _tmt_pick(m):
    m = m or {}
    return next(
        (m[k].strip() for k in ("en", "fi", "sv") if (m.get(k) or "").strip()), next((v.strip() for v in m.values() if (v or "").strip()), "")
    )


def fetch_tyomarkkinatori(_):
    """Job Market Finland (tyomarkkinatori.fi), the national public job portal: official same-origin JSON API, free, no key. Searches developer terms, keeps postings whose
    title passes the usual filters, and reads each one's detail page (description, employer, apply link, recruiter e-mail) gently: the detail endpoint rate-limits (403), and the
    first 403 stops the remaining detail requests for this run."""
    import time

    S = CFG["search"]
    H = {
        "User-Agent": "Mozilla/5.0 (jobbot personal job search; polite, low volume)",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    items = {}
    for q in TMT_QUERIES:
        for page in range(0, 4):
            try:
                d = requests.post(
                    TMT_SEARCH,
                    json={"query": q, "filters": {"regions": []}, "paging": {"pageNumber": page, "pageSize": 90}, "sorting": "LATEST"},
                    headers=H,
                    timeout=40,
                ).json()
            except Exception:
                break
            for it in d.get("content") or []:
                items[it["id"]] = it
            if page + 1 >= (d.get("lastPage") or 1):
                break
            time.sleep(0.3)
        time.sleep(0.3)
    for it in items.values():
        title = _tmt_pick(it.get("title"))
        tl = title.lower()
        if not title or not any(k in tl for k in S["title_include"]) or title_excluded(tl):
            continue
        time.sleep(0.5)
        try:
            r = requests.get(TMT_DETAIL % it["id"], headers=H, timeout=40)
        except Exception:
            continue
        if r.status_code == 403:
            break  # rate-limited: the rest waits for the next run
        if r.status_code != 200:
            continue
        d = r.json()
        pos = d.get("position") or {}
        desc = strip_html(_tmt_pick(pos.get("jobDescription")))
        langs = d.get("languages") or ["fi"]
        lang = "en" if "en" in langs else langs[0]
        company = _tmt_pick((d.get("owner") or {}).get("company")) or _tmt_pick((it.get("employer") or {}).get("ownerName")) or "unknown"
        place = ", ".join(x for x in (_tmt_pick(m.get("label")) for m in ((it.get("location") or {}).get("municipalities") or [])) if x)
        if not (it.get("location") or {}).get("foreignCountry"):
            place = (place + ", Finland") if place else "Finland"
        app = d.get("application") or {}
        link = _tmt_pick(app.get("url"))
        mail = next((c.get("email") for c in ((d.get("recruiter") or {}).get("contacts") or []) if c.get("email")), None)
        if link:
            desc += f" Apply at: {link}"
        elif mail:
            desc += f" Send your application to {mail}."
        yield dict(
            source="tyomarkkinatori",
            title=title,
            company=company,
            location=place,
            url=f"https://tyomarkkinatori.fi/henkiloasiakkaat/avoimet-tyopaikat/{it['id']}/{lang}",
            description=desc[:7000],
        )


FREEHIRE_CATEGORIES = ["software_engineering", "backend", "frontend", "fullstack", "mobile"]
GULF_QUERIES = ["Qatar", "Doha", "Saudi Arabia", "Riyadh", "Jeddah", "Dubai", "Abu Dhabi", "UAE"]
AU_QUERIES = ["Australia", "Sydney", "Melbourne", "Brisbane", "Perth"]


def fetch_freehire(_):
    """freehire.me (open source, MIT): a keyless public API over postings crawled from company career pages, with ready-made facets for seniority, region, visa sponsorship and relocation.
    Asks only for junior roles in EU/UK in the developer categories, plus any-seniority-but-not-senior roles where the posting itself says visa sponsorship or relocation is supported.
    The link is the employer's own page; every result still goes through the usual checks (location, visa, seniority, CV match, still-open)."""
    import time

    S = CFG["search"]
    B = "https://freehire.me/api/v1/jobs/search"
    seen = set()
    queries = []
    for region in ("eu", "uk"):
        for cat in FREEHIRE_CATEGORIES:
            queries.append(dict(category=cat, seniority="junior", regions=region))
            queries.append(dict(category=cat, seniority="middle", regions=region, visa_sponsorship="true"))
            queries.append(dict(category=cat, seniority="middle", regions=region, relocation="supported"))
            queries.append(
                dict(category=cat, q="junior", regions=region)
            )  # many junior roles carry no seniority label: find them by the word in the posting
            queries.append(dict(category=cat, q="graduate", regions=region))
    for (
        city
    ) in GULF_QUERIES:  # Qatar, Saudi Arabia and the UAE have no region facet: search their cities in the text, keep only postings located there
        for cat in FREEHIRE_CATEGORIES:
            queries.append(dict(category=cat, q=city, seniority="junior", _gulf=True))
    for city in AU_QUERIES:  # Australia: junior roles, and any role whose posting says visa sponsorship is offered (the 'apply' rules then check it)
        for cat in FREEHIRE_CATEGORIES:
            queries.append(dict(category=cat, q=city, seniority="junior", _au=True))
            queries.append(dict(category=cat, q=city, visa_sponsorship="true", _au=True))
    for q in queries:
        gulf = q.get("_gulf")
        au = q.get("_au")
        q = {k: v for k, v in q.items() if not k.startswith("_")}
        for offset in range(0, 300, 100):
            try:
                d = requests.get(
                    B,
                    params={**q, "limit": 100, "offset": offset},
                    headers={"User-Agent": "jobbot personal job search (polite, low volume)"},
                    timeout=60,
                ).json()
            except Exception:
                break
            rows = d.get("data") or []
            for j in rows:
                url = re.sub(r"[?&]utm_source=freehire\.me", "", j.get("url") or "").rstrip("?&")
                title = (j.get("title") or "").strip()
                tl = title.lower()
                if not url or url in seen or j.get("closed_at") or "echojobs.io" in url:
                    continue  # EchoJobs is a paid aggregator: no free way to apply there
                if au and not (is_au(j.get("location") or "") or (not (j.get("location") or "").strip() and is_au(title))):
                    continue
                if gulf and not (is_gulf(j.get("location") or "") or (not (j.get("location") or "").strip() and is_gulf(title))):
                    continue  # the word only appeared somewhere in the text
                if re.search(r"whatjobs\.com|joppy\.me|jobleads\.com", url):
                    continue  # aggregator redirect links behind Cloudflare: cannot be checked or applied through
                if re.search(r"categorie protette|protected categor", title + " " + (j.get("description") or "")[:600], re.I):
                    continue  # Italian disability-quota roles
                if not any(k in tl for k in S["title_include"]) or title_excluded(tl):
                    continue
                en = j.get("enrichment") or {}
                if en.get("education_level") in ("phd", "master") and q.get("seniority") != "junior":
                    continue
                seen.add(url)
                body = strip_html(j.get("description") or "")[:6000]
                if en.get("visa_sponsorship") is True:
                    body += " Visa sponsorship offered (freehire)."
                if en.get("relocation") == "supported":
                    body += " Relocation support offered (freehire)."
                yield dict(
                    source="freehire", title=title, company=j.get("company") or "unknown", location=j.get("location") or "", url=url, description=body
                )
            if len(rows) < 100:
                break
            time.sleep(0.5)
        time.sleep(0.5)


EURES_URL = "https://europa.eu/eures/api/jv-searchengine/public/jv-search/search"
# fmt: off
EURES_COUNTRIES = {"de": "Germany", "fr": "France", "nl": "Netherlands", "se": "Sweden", "fi": "Finland", "be": "Belgium", "es": "Spain",
    "pt": "Portugal", "ie": "Ireland", "it": "Italy", "at": "Austria", "dk": "Denmark", "no": "Norway", "pl": "Poland", "cz": "Czech Republic",
    "ee": "Estonia", "lt": "Lithuania", "lv": "Latvia", "lu": "Luxembourg", "ch": "Switzerland", "ro": "Romania", "hu": "Hungary", "gr": "Greece",
    "bg": "Bulgaria", "hr": "Croatia", "si": "Slovenia", "sk": "Slovakia", "mt": "Malta", "cy": "Cyprus", "is": "Iceland"}
# fmt: on
# fmt: off
EURES_QUERIES = ["junior developer", "software developer", "software engineer", "web developer", "full stack developer",
    "frontend developer", "backend developer", "graduate software", "développeur", "développeur web", "développeur full stack",
    "développeur front", "développeur back", "développeur java", "développeur javascript", "développeur python", "développeur php",
    "développeur junior", "ingénieur logiciel", "ingénieur développement", "développeur react", "développeur angular", "développeur node",
    "développeur mobile", "react developer", "node.js developer", "python developer", "java developer", "typescript", "mobile developer",
    "junior", "Softwareentwickler", "Webentwickler"]
# fmt: on
FRANCE_TRAVAIL = re.compile(r"pole-emploi\.fr|francetravail\.fr", re.I)


def francetravail_open(url):
    """France Travail offer pages answer 404 once the offer is closed."""
    try:
        return requests.get(url, headers={"User-Agent": "jobbot personal job search", "Accept-Language": "fr-FR"}, timeout=30).status_code != 404
    except Exception:
        return True


def fetch_bsj(_):
    """Berlin Startup Jobs (public RSS feed of engineering jobs at Berlin startups): title 'Role // Company'. A job's page is opened only when the title already looks like a developer role."""
    import time, html as htmllib

    S = CFG["search"]
    H = {"User-Agent": "Mozilla/5.0 (compatible; jobbot personal job search)"}
    seen = set()
    for page in range(1, 8):
        try:
            xml = requests.get("https://berlinstartupjobs.com/engineering/feed/", params={"paged": page}, headers=H, timeout=30).text
        except Exception:
            break
        items = re.findall(r"<item>(.*?)</item>", xml, re.S)
        if not items:
            break
        for it in items:
            link = (re.search(r"<link>(.*?)</link>", it) or [None, ""])[1].strip()
            raw = htmllib.unescape((re.search(r"<title>(.*?)</title>", it, re.S) or [None, ""])[1]).strip()
            if not link or link in seen:
                continue
            seen.add(link)
            role, _, company = raw.partition(" // ")
            tl = role.lower()
            if not any(k in tl for k in S["title_include"]) or title_excluded(tl):
                continue
            time.sleep(0.5)
            try:
                page_html = requests.get(link, headers=H, timeout=30).text
            except Exception:
                continue
            body = htmllib.unescape(strip_html(re.sub(r"<(script|style|nav|footer|header)[^>]*>.*?</\1>", " ", page_html, flags=re.S)))
            yield dict(
                source="bsj",
                title=role.strip(),
                company=(company or "unknown").strip(),
                location="Berlin, Germany",
                url=link,
                description=body[:6000],
            )
        time.sleep(0.5)


def fetch_francetravail(_):
    """France Travail's official API (free key from francetravail.io; set FT_CLIENT_ID and FT_CLIENT_SECRET). Gives the EMPLOYER name, full text and a direct application link,
    and can filter to 'beginner accepted' offers: much better than the anonymized copies on EURES."""
    cid, sec = os.environ.get("FT_CLIENT_ID"), os.environ.get("FT_CLIENT_SECRET")
    if not (cid and sec):
        return
    try:
        tok = requests.post(
            "https://entreprise.francetravail.fr/connexion/oauth2/access_token",
            params={"realm": "/partenaire"},
            data={"grant_type": "client_credentials", "client_id": cid, "client_secret": sec, "scope": "api_offresdemploiv2 o2dsoffre"},
            timeout=30,
        ).json()["access_token"]
    except Exception as e:
        try:
            err = (
                requests.post(
                    "https://entreprise.francetravail.fr/connexion/oauth2/access_token",
                    params={"realm": "/partenaire"},
                    data={"grant_type": "client_credentials", "client_id": cid, "client_secret": sec, "scope": "api_offresdemploiv2 o2dsoffre"},
                    timeout=30,
                )
                .json()
                .get("error")
            )
        except Exception:
            err = None
        if err == "invalid_scope":
            print(
                "[fetch] France Travail: the login works but your application is not subscribed to the API 'Offres d'emploi v2' yet. On francetravail.io open your application and add that API."
            )
        elif err == "invalid_client":
            print("[fetch] France Travail: the client id / secret were rejected (recopy them from your application).")
        else:
            print(f"[fetch] France Travail login failed: {e}")
        return
    import time

    seen = set()
    for q in [
        "développeur",
        "développeur web",
        "développeur full stack",
        "développeur front",
        "développeur back",
        "développeur java",
        "développeur javascript",
        "développeur python",
        "développeur php",
        "ingénieur logiciel",
        "développeur junior",
        "software engineer",
        "web developer",
    ]:
        for start in (0, 150, 300):
            try:
                r = requests.get(
                    "https://api.francetravail.io/partenaire/offresdemploi/v2/offres/search",
                    params={"motsCles": q, "experience": 1, "range": f"{start}-{start + 149}", "typeContrat": "CDI,CDD"},
                    headers={"Authorization": f"Bearer {tok}"},
                    timeout=40,
                )
                if r.status_code not in (200, 206):
                    break
                items = r.json().get("resultats") or []
            except Exception:
                break
            for o in items:
                if o["id"] in seen:
                    continue
                seen.add(o["id"])
                contact = o.get("contact") or {}
                url = (
                    contact.get("urlPostulation")
                    or (o.get("origineOffre") or {}).get("urlOrigine")
                    or f"https://candidat.francetravail.fr/offres/recherche/detail/{o['id']}"
                )
                yield dict(
                    source="francetravail",
                    title=o.get("intitule") or "",
                    company=(o.get("entreprise") or {}).get("nom") or "unknown",
                    location=((o.get("lieuTravail") or {}).get("libelle") or "France") + ", France",
                    url=url,
                    description=strip_html(o.get("description") or ""),
                )
            if len(items) < 150:
                break
            time.sleep(0.4)


FIONDR_TEMPLATE = re.compile(r"^\W*[^,]{2,50}, an? [^,.]{4,70} in [^,.]{2,40}, [^,.]{2,40}, is hiring an? \b|ship features end to end", re.I)


def is_fiondr(source, url, description):
    """Fiondr (fiondr.com) is a placement marketplace that is not free: you open a profile and its recruiter decides, there is no application to the employer.
    Its listings reach us through Jooble ads with one fixed text template ('<Company>, a <type> in <City>, <Country>, is hiring a <role> ...'); they are never kept.
    """
    if "fiondr" in (url or "").lower():
        return True
    return (source or "").startswith("jooble") and bool(FIONDR_TEMPLATE.search((description or "").strip()[:400]))


def fetch_jooble(country):
    """Jooble job aggregator (free key from jooble.org/api/about; set JOOBLE_KEY). Snippets are short, so the filters judge mostly the title and location."""
    key = os.environ.get("JOOBLE_KEY")
    if not key:
        return
    import time

    seen = set()
    for q in [
        "junior developer",
        "software engineer",
        "full stack developer",
        "frontend developer",
        "backend developer",
        "graduate software developer",
    ]:
        for page in (1, 2, 3):
            try:
                d = requests.post(f"https://jooble.org/api/{key}", json={"keywords": q, "location": country, "page": page}, timeout=40).json()
            except Exception:
                break
            for j in d.get("jobs") or []:
                if j.get("id") in seen:
                    continue
                seen.add(j.get("id"))
                if is_fiondr("jooble", j.get("link"), strip_html(j.get("snippet") or "")):
                    continue  # Fiondr listings are not free: never kept
                yield dict(
                    source="jooble",
                    title=strip_html(j.get("title") or ""),
                    company=j.get("company") or "unknown",
                    location=(j.get("location") or country) + f", {country}",
                    url=j.get("link") or "",
                    description=strip_html(j.get("snippet") or ""),
                )
            if not d.get("jobs"):
                break
            time.sleep(0.4)


def fetch_reed(_):
    """Reed.co.uk (UK jobs; free key from reed.co.uk/developers; set REED_KEY). UK jobs are kept only at licensed visa sponsors (see cmd_fetch / cmd_score)."""
    key = os.environ.get("REED_KEY")
    if not key:
        return
    import time

    seen = set()
    for q in [
        "junior developer",
        "graduate software engineer",
        "software engineer",
        "full stack developer",
        "frontend developer",
        "backend developer",
    ]:
        try:
            d = requests.get("https://www.reed.co.uk/api/1.0/search", params={"keywords": q, "resultsToTake": 100}, auth=(key, ""), timeout=40).json()
        except Exception:
            continue
        for j in d.get("results") or []:
            if j["jobId"] in seen:
                continue
            seen.add(j["jobId"])
            yield dict(
                source="reed",
                title=j.get("jobTitle") or "",
                company=j.get("employerName") or "unknown",
                location=(j.get("locationName") or "") + ", United Kingdom",
                url=j.get("jobUrl") or "",
                description=strip_html(j.get("jobDescription") or ""),
            )
        time.sleep(0.4)


# fmt: off
DUUNITORI_QUERIES = ["software developer", "software engineer", "fullstack", "full stack", "frontend", "backend", "junior developer",
    "react", "javascript", "java developer", "python developer", "web developer", "node", "typescript", "ohjelmistokehittäjä",
    "ohjelmistosuunnittelija", "graduate"]
# fmt: on


def fetch_duunitori(_):
    """Duunitori (Finland's biggest job board) public JSON API: all pages of a set of developer queries, newest first. Finnish-only postings are dropped later by language_ok."""
    import time

    H = {"User-Agent": "Mozilla/5.0 (compatible; jobbot personal job search)"}
    seen = set()
    for q in DUUNITORI_QUERIES:
        url, params = "https://duunitori.fi/api/v1/jobentries", {"search": q, "format": "json"}
        for _page in range(8):
            try:
                d = requests.get(url, params=params, headers=H, timeout=30).json()
            except Exception:
                break
            for j in d.get("results") or []:
                if j["slug"] in seen:
                    continue
                seen.add(j["slug"])
                yield dict(
                    source="duunitori",
                    title=j.get("heading") or "",
                    company=j.get("company_name") or "unknown",
                    location=f"{j.get('municipality_name') or 'Finland'}, Finland",
                    url=f"https://duunitori.fi/tyopaikat/tyo/{j['slug']}",
                    description=strip_html(j.get("descr") or ""),
                )
            if not d.get("next"):
                break
            url, params = d["next"], None
            time.sleep(0.4)
        time.sleep(0.4)


# fmt: off
ISO3 = {"POL": "Poland", "HUN": "Hungary", "CZE": "Czech Republic", "SVK": "Slovakia", "DEU": "Germany", "NLD": "Netherlands", "AUT": "Austria",
    "ROU": "Romania", "BGR": "Bulgaria", "HRV": "Croatia", "LTU": "Lithuania", "LVA": "Latvia", "EST": "Estonia", "PRT": "Portugal", "ESP": "Spain",
    "GBR": "United Kingdom", "IRL": "Ireland", "FRA": "France", "SWE": "Sweden", "FIN": "Finland"}
# fmt: on


def fetch_nofluff(region):
    """NoFluffJobs (Poland/Hungary tech jobs, English, salary and seniority shown): newest postings that are junior/trainee or have no seniority label; each one's detail record gives the
    full text, benefits, expiry date and application form. Polite pace."""
    import time, datetime

    S = CFG["search"]
    H = {"User-Agent": "Mozilla/5.0 (compatible; jobbot personal job search)", "Accept": "application/json"}
    seen = set()
    for page in range(1, 41):
        try:
            d = requests.get(
                "https://nofluffjobs.com/api/joboffers/main",
                params={"pageTo": page, "pageSize": 20, "salaryCurrency": "EUR", "salaryPeriod": "month", "region": region, "language": "en"},
                headers=H,
                timeout=40,
            ).json()
        except Exception:
            break
        posts = d.get("postings") or []
        if not posts:
            break
        for p in posts:
            pid = p.get("id")
            if not pid or pid in seen:
                continue
            seen.add(pid)
            sen = [x.lower() for x in (p.get("seniority") or [])]
            title = p.get("title") or ""
            tl = title.lower()
            if sen and not (set(sen) & {"junior", "trainee", "intern"} or re.search(r"junior|graduate|entry|trainee", tl)):
                continue
            if "intern" in sen and not set(sen) - {"intern"}:
                continue  # internships only
            if not any(k in tl for k in S["title_include"]) or title_excluded(tl):
                continue
            places = (p.get("location") or {}).get("places") or []
            cities = []
            for pl in places:
                c = ISO3.get((pl.get("country") or {}).get("code") or "", "")
                if c and (pl.get("city") or c) not in cities:
                    cities.append(f"{pl.get('city') or ''}, {c}".strip(", "))
            where = "; ".join(cities[:3]) or ("Poland" if region == "pl" else region)
            if p.get("fullyRemote"):
                where += " remote"
            time.sleep(0.4)
            try:
                det = requests.get(f"https://nofluffjobs.com/api/posting/{pid}", headers=H, timeout=40).json()
            except Exception:
                continue
            exp = det.get("expiresAt") or ""
            try:
                if exp and datetime.datetime.fromisoformat(exp) < datetime.datetime.now():
                    continue  # expired
            except Exception:
                pass
            req = det.get("requirements") or {}
            musts = ", ".join(x.get("value", "") for x in req.get("musts", []))
            nices = ", ".join(x.get("value", "") for x in req.get("nices", []))
            ben = ", ".join(((det.get("benefits") or {}).get("benefits")) or [])
            body = strip_html(((det.get("details") or {}).get("description")) or "")
            desc = f"{body} Requirements: {musts}. Nice to have: {nices}. Benefits: {ben}."
            yield dict(
                source="nofluffjobs",
                title=title,
                company=p.get("name") or "unknown",
                location=where,
                url="https://nofluffjobs.com/job/" + (p.get("url") or pid),
                description=desc,
            )
        time.sleep(0.4)


EURES_BAD_OFFERING = {
    "apprenticeship",
    "internship",
    "traineeship",
    "volunteering",
    "temporaryagency",
    "temporary_agency",
    "workexperience",
    "student",
}
EURES_DETAIL = "https://europa.eu/eures/api/jv-searchengine/public/jv/id/{}?lang=en"


def eures_detail(url):
    """One EURES posting's detail record -> {'gone': True} if it is no longer listed, else {'offering', 'apply_url', 'email'} (the employer's real application route)."""
    m = re.search(r"jv-details/([^?&#]+)", url or "")
    if not m:
        return None
    try:
        r = requests.get(EURES_DETAIL.format(m.group(1)), headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"}, timeout=30)
        if r.status_code == 404:
            return {"gone": True}
        d = r.json()
    except Exception:
        return None
    prof = next(iter((d.get("jvProfiles") or {}).values()), {})
    text = " ".join(prof.get("applicationInstructions") or []) + " " + json.dumps(prof.get("personContacts") or [], ensure_ascii=False)
    link = re.search(r"https?://[^\s\"'<>\\]+", text)
    emails = [e for e in re.findall(r"[\w.+'\-]+@[\w\-]+(?:\.[\w\-]+)+", text) if not any(b in e.split("@")[0].lower() for b in BAD_LOCALPART)]
    return {
        "offering": prof.get("positionOfferingCode") or "",
        "apply_url": link.group(0).rstrip(".,;)") if link else None,
        "email": emails[0].lower() if emails else None,
    }


def fetch_eures(code):
    """EURES, the EU's official job portal (public employment services of all member states): a free, reliable feed. Postings in a language you do not read are skipped later by language_ok."""
    seen = set()
    country = EURES_COUNTRIES.get(code.lower(), code)
    for q in EURES_QUERIES:
        for page in range(1, 7):  # 6 pages of 50 per query, newest first
            # fmt: off
            body = {"resultsPerPage": 50, "page": page, "sortSearch": "MOST_RECENT", "keywords": [{"keyword": q, "specificSearchCode": "EVERYWHERE"}],
                "publicationPeriod": None, "occupationUris": [], "skillUris": [], "requiredExperienceCodes": [], "positionScheduleCodes": [],
                "sectorCodes": [], "educationAndQualificationLevelCodes": [], "positionOfferingCodes": [], "locationCodes": [code.lower()],
                "euresFlagCodes": [], "otherBenefitsCodes": [], "requiredLanguages": [], "minNumberPost": None, "sessionId": "jobbot"}
            # fmt: on
            try:
                d = requests.post(
                    EURES_URL,
                    json=body,
                    headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json", "Content-Type": "application/json"},
                    timeout=60,
                ).json()
            except Exception:
                break
            jvs = d.get("jvs") or []
            for j in jvs:
                if j["id"] in seen:
                    continue
                seen.add(j["id"])
                langs = j.get("availableLanguages") or []
                if langs and not set(langs) & {"en", "fr"}:
                    continue  # written only in a language you do not read
                if (j.get("positionOfferingCode") or "") in EURES_BAD_OFFERING:
                    continue  # apprenticeships, internships, agency temp work
                yield dict(
                    source="eures",
                    title=j.get("title") or "",
                    company=(j.get("employer") or {}).get("name") or "unknown",
                    location=country,
                    url=f"https://europa.eu/eures/portal/jv-se/jv-details/{j['id']}?lang=en",
                    description=strip_html(j.get("description") or ""),
                )
            if len(jvs) < 50:
                break


WORKABLE_QUERIES = ["junior developer", "software engineer", "full stack developer", "frontend developer", "backend developer", "graduate software"]
WORKABLE_LOCK = threading.Lock()  # fetching runs in many threads: Workable requests go one at a time
WORKABLE_STATE = {"limited": False}  # set when Workable answers 429: the rest of this run leaves it alone


def workable_account_jobs(slug):
    """The company's own current openings on apply.workable.com -> {title.lower(): shortcode}, or None if unreadable."""
    try:
        r = requests.get(
            f"https://apply.workable.com/api/v1/widget/accounts/{slug}",
            headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"},
            timeout=30,
        )
        if r.status_code != 200:
            return None
        return {(x.get("title") or "").strip().lower(): x.get("shortcode") for x in r.json().get("jobs", [])}
    except Exception:
        return None


def fetch_workablesearch(country):
    """Workable's public job search (jobs.workable.com), gently: few queries, short pauses, stops on a 429, skips postings older than 90 days."""
    import time, datetime

    seen = set()
    for q in WORKABLE_QUERIES:
        token = None
        for _ in range(2):  # 2 pages of 20 per query
            if WORKABLE_STATE["limited"]:
                return
            params = {"query": q, "location": country}
            if token:
                params["pageToken"] = token
            try:
                with WORKABLE_LOCK:
                    time.sleep(0.5)
                    resp = requests.get(
                        "https://jobs.workable.com/api/v1/jobs",
                        params=params,
                        headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"},
                        timeout=30,
                    )
                if resp.status_code == 429:
                    WORKABLE_STATE["limited"] = True
                    print("[fetch] Workable search rate limit reached: skipping it for the rest of this run", flush=True)
                    return
                d = resp.json()
            except Exception:
                break
            for j in d.get("jobs", []):
                if j["id"] in seen:
                    continue
                seen.add(j["id"])
                try:
                    age = (
                        datetime.datetime.now(datetime.timezone.utc)
                        - datetime.datetime.fromisoformat((j.get("created") or "").replace("Z", "+00:00"))
                    ).days
                    if age > 90:
                        continue  # old postings are usually filled
                except Exception:
                    pass
                loc = j.get("location") or {}
                where = ", ".join(x for x in (loc.get("city"), loc.get("subregion"), loc.get("countryName")) if x)
                if j.get("workplace") == "remote":
                    where += " remote"
                desc = " ".join(strip_html(j.get(k) or "") for k in ("description", "requirementsSection", "benefitsSection"))
                account = ((j.get("company") or {}).get("url") or "").rstrip("/").split("/")[-1]
                yield dict(
                    source="workablesearch",
                    title=j["title"],
                    company=(j.get("company") or {}).get("title") or "workable",
                    location=where,
                    url=j["url"],
                    description=desc + (f" [workable-account:{account}]" if account else ""),
                )
            token = d.get("nextPageToken")
            if not token:
                break


HN_ROLE = re.compile(r"engineer|developer|programmer|software|full.?stack|front.?end|back.?end", re.I)


def fetch_hn(_):
    """'Ask HN: Who is hiring?' (the latest two monthly threads, free official API). Posts read 'Company | Role | Location | ...'; the usual title/location/visa filters decide what is kept."""
    import html as htmllib

    hits = requests.get(
        "https://hn.algolia.com/api/v1/search_by_date",
        params={"query": "Who is hiring", "tags": "story,author_whoishiring", "hitsPerPage": 6},
        timeout=30,
    ).json()["hits"]
    for tid in [h["objectID"] for h in hits if h["title"].startswith("Ask HN: Who is hiring")][:2]:
        for c in requests.get(f"https://hn.algolia.com/api/v1/items/{tid}", timeout=90).json().get("children", []):
            raw = c.get("text") or ""
            fields = [f.strip() for f in htmllib.unescape(strip_html(raw.split("<p>")[0])).split("|") if f.strip()]
            if len(fields) < 3:
                continue
            role = next((f for f in fields[1:] if HN_ROLE.search(f)), None)
            if not role:
                continue
            company = re.sub(r"https?://\S+", "", fields[0]).strip(" -(") or "hn-company"
            location = " | ".join(f for f in fields[1:] if f != role and not f.startswith("http"))[:200]
            m = re.search(r'href="(https?://[^"]+)"', raw)
            link = htmllib.unescape(m.group(1)) if m else ""
            url = link if link and "ycombinator.com" not in link else f"https://news.ycombinator.com/item?id={c['id']}"
            yield dict(source="hn", title=role[:150], company=company[:60], location=location, url=url, description=htmllib.unescape(strip_html(raw)))


REMOTE_H = {"User-Agent": "Mozilla/5.0 (compatible; jobbot personal job search)", "Accept": "application/json"}


def fetch_himalayas(query):
    """Himalayas remote-jobs search (free, no key). The country filter keeps only jobs a candidate in your home country may take (worldwide jobs included)."""
    for page in range(1, 6):
        try:
            params = {"q": query, "country": HOME["country_code"], "sort": "recent", "page": page}
            if CFG["search"].get("remote_entry_only"):
                params["seniority"] = "Entry-level"
            d = requests.get("https://himalayas.app/jobs/api/search", params=params, headers=REMOTE_H, timeout=40).json()
        except Exception:
            break
        jobs = d.get("jobs") or []
        for j in jobs:
            restr = j.get("locationRestrictions") or []
            yield dict(
                source=f"himalayas:{query}",
                title=(j.get("title") or "").strip(),
                company=j.get("companyName") or "?",
                location="Remote, " + (", ".join(restr) if restr else "Worldwide"),
                url=j.get("applicationLink") or j.get("guid") or "",
                description=strip_html(j.get("description") or j.get("excerpt") or "")
                + (f" Seniority level (Himalayas): {j.get('seniority')}" if j.get("seniority") else ""),
            )
        if len(jobs) < 20:
            break


def fetch_remotive(_):
    for cat in ("software-dev", "all-others"):
        try:
            d = requests.get(
                "https://remotive.com/api/remote-jobs",
                params={"category": cat} if cat != "all-others" else {"search": "developer"},
                headers=REMOTE_H,
                timeout=40,
            ).json()
        except Exception:
            continue
        for j in d.get("jobs", []):
            yield dict(
                source="remotive",
                title=(j.get("title") or "").strip(),
                company=j.get("company_name") or "?",
                location="Remote, " + (j.get("candidate_required_location") or "Worldwide"),
                url=j.get("url") or "",
                description=strip_html(j.get("description") or ""),
            )


def fetch_remoteok(_):
    try:
        d = requests.get("https://remoteok.com/api", headers=REMOTE_H, timeout=40).json()
    except Exception:
        return
    for j in d[1:]:
        yield dict(
            source="remoteok",
            title=(j.get("position") or "").strip(),
            company=j.get("company") or "?",
            location="Remote" + (", " + j["location"] if j.get("location") else ""),
            url=j.get("url") or j.get("apply_url") or "",
            description=strip_html(j.get("description") or ""),
        )


def fetch_jobicy(tag):
    try:
        d = requests.get("https://jobicy.com/api/v2/remote-jobs", params={"count": 100, "tag": tag}, headers=REMOTE_H, timeout=40).json()
    except Exception:
        return
    for j in d.get("jobs", []):
        geo = j.get("jobGeo") or "Anywhere"
        yield dict(
            source=f"jobicy:{tag}",
            title=(j.get("jobTitle") or "").strip(),
            company=j.get("companyName") or "?",
            location="Remote, " + geo,
            url=j.get("url") or "",
            description=strip_html(j.get("jobDescription") or j.get("jobExcerpt") or ""),
        )


def fetch_workingnomads(_):
    try:
        d = requests.get("https://www.workingnomads.com/api/exposed_jobs/", headers=REMOTE_H, timeout=40).json()
    except Exception:
        return
    for j in d:
        yield dict(
            source="workingnomads",
            title=(j.get("title") or "").strip(),
            company=j.get("company_name") or "?",
            location="Remote, " + (j.get("location") or "Worldwide"),
            url=j.get("url") or "",
            description=strip_html(j.get("description") or ""),
        )


def fetch_wwr(category):
    """We Work Remotely RSS feed of one category (free). The <region> tag says where the employer hires."""
    import xml.etree.ElementTree as ET

    try:
        root = ET.fromstring(requests.get(f"https://weworkremotely.com/categories/{category}.rss", headers=REMOTE_H, timeout=40).content)
    except Exception:
        return
    for it in root.iter("item"):
        title = it.findtext("title") or ""
        company, _, role = title.partition(": ")
        yield dict(
            source=f"wwr:{category}",
            title=(role or title).strip(),
            company=company.strip() or "?",
            location="Remote, " + (it.findtext("region") or it.findtext("{https://weworkremotely.com}region") or "Anywhere in the World"),
            url=it.findtext("link") or "",
            description=strip_html(it.findtext("description") or ""),
        )


def fetch_adzuna(query):
    """Adzuna aggregator (FR, DE, NL, BE, AT, ES, IT, PL, CH). Needs a free key: set ADZUNA_APP_ID and ADZUNA_APP_KEY. Skipped silently otherwise."""
    app_id, app_key = os.environ.get("ADZUNA_APP_ID"), os.environ.get("ADZUNA_APP_KEY")
    if not (app_id and app_key):
        return
    for cc in ("fr", "de", "nl", "be", "au"):
        for page in (1, 2):
            d = requests.get(
                f"https://api.adzuna.com/v1/api/jobs/{cc}/search/{page}",
                timeout=30,
                params={"app_id": app_id, "app_key": app_key, "what": query, "results_per_page": 50, "max_days_old": 14},
            ).json()
            for j in d.get("results", []):
                yield dict(
                    source=f"adzuna:{cc}",
                    title=j["title"],
                    company=(j.get("company") or {}).get("display_name", "?"),
                    location=f"{(j.get('location') or {}).get('display_name', '')}, {cc.upper()}",
                    url=j["redirect_url"],
                    description=strip_html(j.get("description")),
                )


def fetch_teamtailor(slug):
    """Teamtailor career sites (very common in Sweden/Nordics). Public RSS feed per company."""
    import xml.etree.ElementTree as ET

    r = requests.get(f"https://{slug}.teamtailor.com/jobs.rss", headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    if r.status_code != 200:
        return
    for it in ET.fromstring(r.content).find("channel").findall("item"):
        loc = ", ".join(
            dict.fromkeys((t.text or "").strip() for t in it.iter() if t.tag.split("}")[-1] in ("city", "country", "name") and (t.text or "").strip())
        )
        if (it.findtext("{*}remoteStatus") or "none") not in ("none", ""):
            loc += " remote"
        yield dict(
            source=f"teamtailor:{slug}",
            title=(it.findtext("title") or "").strip(),
            company=(it.findtext("{*}company_name") or slug),
            location=loc,
            url=it.findtext("link") or "",
            description=strip_html(it.findtext("description")),
        )


# fmt: off
EU_ISO = {"fr", "de", "nl", "se", "fi", "be", "pt", "es", "ie", "it", "at", "dk", "no", "pl", "cz", "lt", "ee", "lv", "ch", "lu", "ro", "hu",
    "gr", "sk", "hr", "bg"}
# fmt: on


def fetch_smartrecruiters(slug):
    """SmartRecruiters company boards. Lists postings, then reads the full text only for European, title-matching ones."""
    H = {"User-Agent": "Mozilla/5.0"}
    for offset in (0, 100, 200, 300):
        j = requests.get(
            f"https://api.smartrecruiters.com/v1/companies/{slug}/postings", params={"limit": 100, "offset": offset}, headers=H, timeout=30
        ).json()
        for p in j.get("content", []):
            loc = p.get("location") or {}
            if (loc.get("country") or "").lower() not in EU_ISO:
                continue
            if not passes_filters({"title": p["name"], "company": slug, "location": "", "description": ""}):
                continue
            d = requests.get(p["ref"], headers=H, timeout=30).json()
            secs = (d.get("jobAd") or {}).get("sections", {})
            text = " ".join(strip_html((secs.get(k) or {}).get("text", "")) for k in ("jobDescription", "qualifications", "additionalInformation"))
            yield dict(
                source=f"smartrecruiters:{slug}",
                title=p["name"],
                company=(p.get("company") or {}).get("name") or slug,
                location=loc.get("fullLocation") or loc.get("city", ""),
                url=d.get("postingUrl") or d.get("applyUrl") or "",
                description=text,
            )
        if len(j.get("content", [])) < 100:
            break


def fetch_breezy(slug):
    for j in requests.get(f"https://{slug}.breezy.hr/json", headers={"User-Agent": "Mozilla/5.0"}, timeout=30).json():
        loc = j.get("location") or {}
        where = ", ".join(x for x in ((loc.get("city") or ""), ((loc.get("country") or {}).get("name") or "")) if x) + (
            " remote" if loc.get("is_remote") else ""
        )
        yield dict(
            source=f"breezy:{slug}",
            title=j["name"],
            company=(j.get("company") or {}).get("name") or slug,
            location=where,
            url=j["url"],
            description="",
        )


# more junior / entry-level search terms for the EU portal and the Finnish board (the lists above are broad; these target new graduates)
# fmt: off
EURES_QUERIES += ["entry level developer", "trainee developer", "graduate developer", "junior software engineer", "junior web developer",
    "junior frontend", "junior backend", "junior full stack", "junior java", "junior python", "junior react", "junior mobile",
    "new graduate engineer", "early careers software", "associate software engineer", "junior programmer", "développeur débutant",
    "jeune diplômé développeur", "ingénieur débutant", "junior software developer"]
# fmt: on
DUUNITORI_QUERIES += [
    "junior",
    "trainee",
    "entry level",
    "junior ohjelmistokehittäjä",
    "uusi valmistunut",
    "associate software engineer",
    "junior software engineer",
]


def fetch_bamboohr(co):
    H = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
    d = requests.get(f"https://{co}.bamboohr.com/careers/list", headers=H, timeout=30).json().get("result", [])
    for j in d:
        if not title_wanted(j.get("jobOpeningName"), co):
            continue
        loc = j.get("location") or {}
        ats = j.get("atsLocation") or {}
        where = ", ".join(x for x in (loc.get("city"), loc.get("state") or ats.get("province"), ats.get("country")) if x) + (
            " remote" if j.get("isRemote") else ""
        )
        try:
            det = requests.get(f"https://{co}.bamboohr.com/careers/{j['id']}/detail", headers=H, timeout=30).json()["result"]["jobOpening"]
        except Exception:
            continue
        yield dict(
            source=f"bamboohr:{co}",
            title=j["jobOpeningName"],
            company=co,
            location=where,
            url=f"https://{co}.bamboohr.com/careers/{j['id']}",
            description=strip_html(det.get("description")),
        )


def fetch_rippling(co):
    H = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
    for j in requests.get(f"https://api.rippling.com/platform/api/ats/v1/board/{co}/jobs", headers=H, timeout=30).json():
        if not title_wanted(j.get("name"), co):
            continue
        try:
            det = requests.get(f"https://api.rippling.com/platform/api/ats/v1/board/{co}/jobs/{j['uuid']}", headers=H, timeout=30).json()
        except Exception:
            continue
        desc = det.get("description") or {}
        yield dict(
            source=f"rippling:{co}",
            title=j["name"],
            company=co,
            location=(j.get("workLocation") or {}).get("label") or "",
            url=j["url"],
            description=strip_html(" ".join(str(v) for v in desc.values()) if isinstance(desc, dict) else str(desc)),
        )


def fetch_gem(co):
    for j in requests.get(f"https://api.gem.com/job_board/v0/{co}/job_posts/", headers={"User-Agent": "Mozilla/5.0"}, timeout=30).json():
        yield dict(
            source=f"gem:{co}",
            title=j.get("title") or "",
            company=co,
            location=((j.get("location") or {}).get("name") or "") + (" remote" if j.get("location_type") == "remote" else ""),
            url=j["absolute_url"],
            description=j.get("content_plain") or strip_html(j.get("content")),
        )


def fetch_pinpoint(co):
    for j in requests.get(f"https://{co}.pinpointhq.com/postings.json", headers={"User-Agent": "Mozilla/5.0"}, timeout=30).json().get("data", []):
        loc = j.get("location") or {}
        where = ", ".join(x for x in (loc.get("city"), loc.get("name")) if x) + (" remote" if j.get("workplace_type") == "remote" else "")
        yield dict(
            source=f"pinpoint:{co}",
            title=j.get("title") or "",
            company=co,
            location=where,
            url=j["url"],
            description=strip_html(" ".join(str(j.get(k) or "") for k in ("description", "key_responsibilities", "skills_knowledge_expertise"))),
        )


WORKDAY_QUERIES = [
    "software engineer",
    "software developer",
    "full stack",
    "frontend",
    "backend",
    "junior developer",
    "graduate software",
    "web developer",
]


def fetch_workday(slug):
    """A Workday career site ('tenant|wdN|site'): the public search API, a few developer queries (20 results per page), detail page only for titles that pass the cheap title filter."""
    import time

    tenant, wd, site = slug.split("|")
    H = {"User-Agent": "jobbot personal job search", "Content-Type": "application/json", "Accept": "application/json"}
    base = f"https://{tenant}.{wd}.myworkdayjobs.com/wday/cxs/{tenant}/{site}"
    seen = set()
    for q in WORKDAY_QUERIES:
        for page in range(5):
            try:
                d = requests.post(
                    base + "/jobs", json={"appliedFacets": {}, "limit": 20, "offset": page * 20, "searchText": q}, headers=H, timeout=30
                ).json()
            except Exception:
                break
            posts = d.get("jobPostings") or []
            for j in posts:
                path = j.get("externalPath")
                if not path or path in seen:
                    continue
                seen.add(path)
                if not title_wanted(j.get("title"), tenant):
                    continue
                try:
                    info = requests.get(base + path, headers=H, timeout=30).json().get("jobPostingInfo") or {}
                except Exception:
                    continue
                loc = ", ".join(x for x in [info.get("location"), (info.get("country") or {}).get("descriptor")] if x) or (
                    j.get("locationsText") or ""
                )
                extra = "; ".join(x for x in (info.get("additionalLocations") or []) if x)
                yield dict(
                    source=f"workday:{tenant}",
                    title=j["title"],
                    company=tenant,
                    location=loc + (f"; {extra}" if extra else ""),
                    url=info.get("externalUrl") or f"https://{tenant}.{wd}.myworkdayjobs.com/{site}{path}",
                    description=strip_html(info.get("jobDescription") or ""),
                )
                time.sleep(0.15)
            if len(posts) < 20:
                break
            time.sleep(0.2)


# fmt: off
BA_QUERIES = ["software developer", "software engineer", "full stack developer", "frontend developer", "backend developer", "web developer",
    "junior developer", "react developer", "python developer", "angular developer", "java developer", "node.js developer", "typescript",
    "mobile developer", "flutter", "graduate software", "Softwareentwickler Berufseinsteiger", "Junior Softwareentwickler", "Webentwickler",
    "Fullstack Entwickler", "Frontend Entwickler", "Backend Entwickler"]
# fmt: on


def fetch_arbeitsagentur(_):
    """German Federal Employment Agency job search (documented public API, public client key): postings of the last 14 days, temp-agency offers skipped.
    The list has no description, so the detail page is read only for titles that pass the cheap title filter. German-only postings are dropped later by language_ok.
    """
    import base64, time

    H = {"X-API-Key": "jobboerse-jobsuche", "User-Agent": "jobbot personal job search"}
    base = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/"
    seen = set()
    for q in BA_QUERIES:
        for page in range(1, 4):
            try:
                d = requests.get(
                    base + "v6/jobs",
                    params={"was": q, "size": 50, "page": page, "angebotsart": 1, "veroeffentlichtseit": 14, "zeitarbeit": "false"},
                    headers=H,
                    timeout=30,
                ).json()
            except Exception:
                break
            items = d.get("ergebnisliste") or []
            for j in items:
                ref = j.get("referenznummer")
                if not ref or ref in seen:
                    continue
                seen.add(ref)
                title, company = j.get("stellenangebotsTitel") or "", j.get("firma") or "unknown"
                if not title_wanted(title, company):
                    continue
                try:
                    det = requests.get(base + "v4/jobdetails/" + base64.b64encode(ref.encode()).decode(), headers=H, timeout=30).json()
                except Exception:
                    continue
                loc = (j.get("stellenlokationen") or [{}])[0].get("adresse") or {}
                yield dict(
                    source="arbeitsagentur",
                    title=title,
                    company=company,
                    location=f"{loc.get('ort') or 'Germany'}, Germany",
                    url=f"https://www.arbeitsagentur.de/jobsuche/jobdetail/{ref}",
                    description=strip_html(det.get("stellenangebotsBeschreibung") or ""),
                )
                time.sleep(0.2)
            if len(items) < 50:
                break
            time.sleep(0.3)
        time.sleep(0.3)


# fmt: off
BRAINPORT_QUERIES = ["software developer", "software engineer", "junior developer", "backend developer", "frontend developer",
    "full stack developer", "python developer", "web developer", "javascript", "embedded software", "devops engineer", "data engineer",
    "graduate software"]
# fmt: on


def fetch_brainport(_):
    """Brainport Eindhoven job portal (brainporteindhoven.com/int/work/jobs): English-speaking tech jobs of ASML, Philips, NXP and others in the Eindhoven region.
    The portal's own search widget reads its list from a JSON service with a client token that the page hands to every visitor: the token is read fresh from the
    page each run (never stored) and the service is asked politely: a few searches, one request at a time, short pauses. The 'url' of a posting is the portal's link to the employer's page.
    """
    import time

    ua = {"User-Agent": "jobbot personal job search"}
    page = requests.get("https://brainporteindhoven.com/int/work/jobs", headers=ua, timeout=30).text
    api, tok = re.search(r'api-url="([^"]+)"', page), re.search(r'api-token="([^"]+)"', page)
    if not (api and tok):
        print("[fetch] brainport: the portal page no longer shows its job service: skipped", flush=True)
        return
    headers = {**ua, "Authorization": f"Bearer {tok.group(1)}", "Accept": "application/json"}
    seen = set()
    for q in BRAINPORT_QUERIES:
        for pg in (1, 2, 3):
            time.sleep(1)
            d = http_json(
                api.group(1) + "vacancies",
                tries=3,
                headers=headers,
                params={"page": pg, "per_page": 100, "filter[language]": "en", "filter[searchTerm]": q},
            )
            for j in d.get("data") or []:
                if j["id"] in seen:
                    continue
                seen.add(j["id"])
                loc = (j.get("location") or {}).get("name") or ""
                yield dict(
                    source="brainport",
                    title=(j.get("title") or "").strip(),
                    company=((j.get("organization") or {}).get("name") or "unknown"),
                    location=f"{loc}, Netherlands".strip(", "),
                    url=j.get("url") or "",
                    description=strip_html(j.get("description") or ""),
                )
            if pg >= ((d.get("meta") or {}).get("last_page") or 1):
                break


# fmt: off
FETCHERS = {"brainport": fetch_brainport, "arbeitsagentur": fetch_arbeitsagentur, "workday": fetch_workday, "bamboohr": fetch_bamboohr,
    "rippling": fetch_rippling, "gem": fetch_gem, "pinpoint": fetch_pinpoint, "himalayas": fetch_himalayas, "remotive": fetch_remotive,
    "remoteok": fetch_remoteok, "jobicy": fetch_jobicy, "workingnomads": fetch_workingnomads, "wwr": fetch_wwr, "francetravail": fetch_francetravail,
    "jooble": fetch_jooble, "reed": fetch_reed, "bsj": fetch_bsj, "duunitori": fetch_duunitori, "nofluffjobs": fetch_nofluff, "relocateme": fetch_relocateme,
    "freehire": fetch_freehire, "tyomarkkinatori": fetch_tyomarkkinatori, "eures": fetch_eures, "workablesearch": fetch_workablesearch, "hn": fetch_hn,
    "teamtailor": fetch_teamtailor, "smartrecruiters": fetch_smartrecruiters, "breezy": fetch_breezy, "landing": fetch_landing, "adzuna": fetch_adzuna,
    "jobtech": fetch_jobtech, "greenhouse": fetch_greenhouse, "lever": fetch_lever, "ashby": fetch_ashby, "recruitee": fetch_recruitee,
    "personio": fetch_personio, "workable": fetch_workable}
# fmt: on


def cmd_fetch():
    src = {k: (list(v) if isinstance(v, list) else v) for k, v in CFG["sources"].items()}
    disc = DATA / "discovered_sources.json"  # boards found by discover.py (Common Crawl harvest + probe)
    if disc.exists():
        try:
            for kind, slugs in json.loads(disc.read_text(encoding="utf-8")).get("boards", {}).items():
                src[kind] = list(dict.fromkeys((src.get(kind) or []) + slugs))
        except Exception as e:
            print(f"[fetch] could not read discovered_sources.json: {e}")
    sponsor_boards = set()  # boards of companies on the Dutch IND register of recognised visa sponsors (discover_sponsors.py)
    if disc.exists():
        try:
            sponsor_boards = set(json.loads(disc.read_text(encoding="utf-8")).get("nl_sponsor_boards", []))
        except Exception:
            pass
    # fmt: off
    NL_PLACES = ("netherlands", "nederland", "amsterdam", "rotterdam", "utrecht", "eindhoven", "the hague", "den haag", "delft", "leiden",
        "groningen", "breda", "tilburg", "haarlem", "almere", "nijmegen", "arnhem", "maastricht", "enschede", "amersfoort", "zwolle",
        "delft")
    # fmt: on
    ind_names = set()  # normalized names of companies on the Dutch IND register of recognised sponsors (ind_sponsors.json)
    try:
        ind_names = set(json.loads((DATA / "ind_sponsors.json").read_text(encoding="utf-8")).get("names", []))
    except Exception:
        pass
    _LEGAL = re.compile(
        r"\b(b\.?v\.?|n\.?v\.?|v\.?o\.?f\.?|c\.?v\.?|holding|holdings|nederland|netherlands|international|europe|stichting|ltd|limited|gmbh|inc|llc|sarl|the)\b",
        re.I,
    )
    uk_names = set()  # UK Home Office register of licensed Skilled Worker sponsors (uk_sponsors.json)
    try:
        uk_names = set(json.loads((DATA / "uk_sponsors.json").read_text(encoding="utf-8")).get("names", []))
    except Exception:
        pass

    def sponsor_norm(n):
        return re.sub(r"[^a-z0-9]", "", _LEGAL.sub(" ", (n or "").lower().replace("&", " and ")))

    for env, label in (("FT_CLIENT_ID", "France Travail"), ("JOOBLE_KEY", "Jooble"), ("REED_KEY", "Reed")):
        if not os.environ.get(env):
            print(f"[fetch] {label} is idle: no key set (see README, API keys)")
    jobs_gens = []  # (name, generator, filter)
    if src.get("arbeitnow"):
        jobs_gens.append(("arbeitnow", fetch_arbeitnow(), passes_filters))
    for kind, fn in FETCHERS.items():
        jobs_gens += [(f"{kind}:{slug}", fn(slug), passes_filters) for slug in src.get(kind) or []]
    gsrc = CFG.get("graduate_sources") or {}  # boards of employers known for graduate programmes: read ALL their postings, keep graduate/junior ones
    for kind, fn in FETCHERS.items():
        jobs_gens += [(f"grad:{kind}:{slug}", fn(slug), passes_graduate_filters) for slug in gsrc.get(kind) or []]
    new = grad_new = 0

    def collect(task):
        """Read one board/feed completely (in a worker thread) and keep only the postings that pass the title/language filters."""
        name, g, flt = task
        out = []
        try:
            for j in g:
                j.update(
                    {k: j.get(k) or "" for k in ("title", "company", "location", "url", "description")}
                )  # a board can send null: one such posting once stopped a whole search
                if any(w in j["company"].lower() for w in BLOCKED_COMPANIES):
                    continue
                if flt(j) or (flt is passes_filters and passes_graduate_filters(j)):
                    in_nl = any(k in (j["location"] or "").lower() for k in NL_PLACES)
                    if in_nl and (name in sponsor_boards or sponsor_norm(j["company"]) in ind_names):
                        j["description"] += " Visa sponsorship available (recognised sponsor of the Dutch IND)."
                    elif is_uk(j["location"]) and sponsor_norm(j["company"]) in uk_names:
                        j["description"] += UK_SPONSOR_MARK
                    out.append(j)
        except Exception as e:
            print(f"[fetch] {name} failed: {e}", flush=True)
        return out

    import concurrent.futures as cf

    with cf.ThreadPoolExecutor(16) as pool:  # many boards at once: fetching is network-bound
        for kept in pool.map(collect, jobs_gens):
            for j in kept:
                jid = hashlib.sha1(j["url"].encode()).hexdigest()[:12]
                if db.execute(
                    "SELECT 1 FROM jobs WHERE lower(company)=? AND lower(title)=? AND lower(location)=?",
                    (j["company"].lower(), j["title"].lower(), j["location"].lower()),
                ).fetchone():
                    continue  # same posting seen via another board/mirror
                j["contact_email"] = find_email(j["description"])
                tr = track_of(j["title"])
                # fmt: off
                cur = db.execute(
                    "INSERT OR IGNORE INTO jobs(id,source,title,company,location,url,description,contact_email,visa_signal,track) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (jid, j["source"], j["title"], j["company"], j["location"], j["url"], j["description"], j["contact_email"], visa_signal(
                    j["description"]), tr))
                # fmt: on
                new += cur.rowcount
                grad_new += cur.rowcount and tr == "graduate"
            db.commit()  # commit per board so other scripts are never locked out for long
    print(f"[fetch] {new} new postings ({grad_new} graduate-programme)")
