"""Find company career boards automatically (free): harvest board names from Common Crawl's public index, probe each one on its own job system,
and keep the boards that currently list relevant jobs in Europe. Result: discovered_sources.json, which `jobbot.py fetch` reads from the data folder.

  python discover.py            harvest + probe + save        (takes a while; run it now and then, e.g. weekly)
Nothing here touches job boards' private areas: it only reads public job listing endpoints, the same ones the fetchers already use.
"""

import concurrent.futures as cf, json, re, sys, time
from pathlib import Path
import requests

sys.argv = [sys.argv[0]]
ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))
import places, rules, settings
from settings import DATA

OUT = DATA / "discovered_sources.json"
H = {"User-Agent": "jobbot-research (personal job search)"}
CC = "https://index.commoncrawl.org"

# (kind, index query, how to read the board name)
# fmt: off
TARGETS = [("greenhouse", "boards.greenhouse.io/*", "path"), ("greenhouse", "job-boards.greenhouse.io/*", "path"), ("greenhouse",
    "job-boards.eu.greenhouse.io/*", "path"), ("lever", "jobs.lever.co/*", "path"), ("lever", "jobs.eu.lever.co/*", "path"), ("ashby",
    "jobs.ashbyhq.com/*", "path"), ("workable", "apply.workable.com/*", "path"), ("recruitee", "*.recruitee.com", "host"), ("personio",
    "*.jobs.personio.de", "host"), ("personio", "*.jobs.personio.com", "host"), ("teamtailor", "*.teamtailor.com", "host"), (
    "smartrecruiters", "careers.smartrecruiters.com/*", "path"), ]
# fmt: on
# fmt: off
SKIP = {"www", "robots.txt", "embed", "api", "static", "assets", "careers", "jobs", "apply", "app", "login", "blog", "support", "help",
    "docs", "career", "en", "de", "fr", "favicon.ico", "sitemap.xml", "widget", "recruitee", "personio", "teamtailor", "lever", "greenhouse",
    "ashby", "workable", "images", "cdn", "mail", "status"}
# fmt: on


def get(url, params, tries=4):
    for i in range(tries):
        try:
            r = requests.get(url, params=params, headers=H, timeout=120)
            if r.status_code == 200:
                return r
        except Exception:
            pass
        time.sleep(3 + 4 * i)
    return None


def slugs_for(cid, kind, query, how):
    found = set()
    r = get(f"{CC}/{cid}-index", {"url": query, "output": "json", "showNumPages": "true"})
    if not r:
        return found
    try:
        pages = json.loads(r.text.strip().splitlines()[0]).get("pages", 1)
    except Exception:
        return found
    for p in range(min(pages, 60)):
        r = get(f"{CC}/{cid}-index", {"url": query, "output": "json", "fl": "url", "page": p})
        if not r:
            continue
        for line in r.text.splitlines():
            try:
                u = json.loads(line)["url"]
            except Exception:
                continue
            m = re.match(r"https?://([^/]+)/?([^/?#]*)", u)
            if not m:
                continue
            s = (m.group(1).split(".")[0] if how == "host" else m.group(2)).strip().lower()
            if s and s not in SKIP and re.fullmatch(r"[a-z0-9][a-z0-9_\-]{1,60}", s):
                found.add(s)
    return found


def harvest(n_crawls=24):
    try:
        cols = [c["id"] for c in get(f"{CC}/collinfo.json", {}, tries=3).json()][:n_crawls]
    except Exception:
        print("Common Crawl index unreachable: using Hacker News harvest only", flush=True)
        return {}
    jobs = [(cid, kind, q, how) for cid in cols for kind, q, how in TARGETS]
    found = {}
    with cf.ThreadPoolExecutor(4) as ex:  # polite: few parallel requests against the free index
        for (cid, kind, q, how), s in zip(jobs, ex.map(lambda a: slugs_for(*a), jobs)):
            found.setdefault(kind, set()).update(s)
            print(f"  {cid} {q}: {len(s)} boards", flush=True)
        print({k: len(v) for k, v in found.items()}, flush=True)
    return found


# fmt: off
ATS_LINK = [("greenhouse", re.compile(r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/([a-z0-9_\-]+)", re.I)), ("lever", re.compile(
    r"jobs(?:\.eu)?\.lever\.co/([a-z0-9_\-]+)", re.I)), ("ashby", re.compile(r"jobs\.ashbyhq\.com/([a-z0-9_\-%.]+)", re.I)), ("workable", re.compile(
    r"apply\.workable\.com/([a-z0-9_\-]+)", re.I)), ("recruitee", re.compile(r"([a-z0-9\-]+)\.recruitee\.com", re.I)), ("personio", re.compile(
    r"([a-z0-9\-]+)\.jobs\.personio\.(?:de|com)", re.I)), ("teamtailor", re.compile(r"([a-z0-9\-]+)\.teamtailor\.com", re.I)), (
    "smartrecruiters", re.compile(r"careers\.smartrecruiters\.com/([A-Za-z0-9_\-]+)", re.I)), ("breezy", re.compile(
    r"([a-z0-9\-]+)\.breezy\.hr", re.I))]
# fmt: on


def hn_slugs(months=14):
    """Companies that posted in the monthly 'Ask HN: Who is hiring?' threads link their ATS board: harvest those board names (actively hiring startups, many offer visas)."""
    found = {}
    hits = requests.get(
        "https://hn.algolia.com/api/v1/search_by_date",
        params={"query": "Who is hiring", "tags": "story,author_whoishiring", "hitsPerPage": months * 2},
        headers=H,
        timeout=60,
    ).json()["hits"]
    ids = [h["objectID"] for h in hits if h["title"].startswith("Ask HN: Who is hiring")][:months]
    for tid in ids:
        try:
            tree = requests.get(f"https://hn.algolia.com/api/v1/items/{tid}", headers=H, timeout=120).json()
        except Exception:
            continue
        blob = __import__("html").unescape(json.dumps(tree))
        for kind, rx in ATS_LINK:
            for m in rx.findall(blob.replace("\\/", "/")):
                sl = m.lower().strip("/")
                if sl and sl not in SKIP and re.fullmatch(r"[a-z0-9][a-z0-9_\-]{1,60}", sl):
                    found.setdefault(kind, set()).add(sl)
    print("HN threads gave:", {k: len(v) for k, v in found.items()}, flush=True)
    return found


def probe(args):
    kind, slug = args
    try:
        js = PROBE(kind, slug)
    except Exception:
        return None
    if js is None:
        return None
    S = settings.CFG["search"]
    rel = tech = 0
    for t, loc in js:
        tl = t.lower()
        inc = any(k in tl for k in S["title_include"])
        if inc and places.location_ok(loc):
            tech += 1
            if not rules.title_excluded(tl):
                rel += 1
    return dict(kind=kind, slug=slug, total=len(js), relevant=rel, eu_tech=tech)


def main():
    global PROBE
    import importlib.util

    spec = importlib.util.spec_from_file_location("probe_new", str(ROOT / "probe_lib.py"))
    lib = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lib)
    PROBE = lib.jobs_of
    have = {k: set(v) for k, v in settings.CFG["sources"].items() if isinstance(v, list)}
    old = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {"boards": {}, "checked": {}}
    checked = old.get("checked", {})
    found = harvest()
    for k, v in hn_slugs().items():
        found.setdefault(k, set()).update(v)
    todo = [(k, s) for k, ss in found.items() for s in sorted(ss) if s not in have.get(k, set()) and f"{k}:{s}" not in checked]
    print(len(todo), "new boards to probe", flush=True)
    boards = old.get("boards", {})
    done = 0
    with cf.ThreadPoolExecutor(48) as ex:
        for res in ex.map(probe, todo):
            done += 1
            if res is None:
                continue
            checked[f"{res['kind']}:{res['slug']}"] = res["total"]
            if res["relevant"] >= 1 or res["eu_tech"] >= 2:
                boards.setdefault(res["kind"], [])
                if res["slug"] not in boards[res["kind"]]:
                    boards[res["kind"]].append(res["slug"])
            if done % 500 == 0:
                print(f"  probed {done}/{len(todo)}; kept so far: {sum(len(v) for v in boards.values())}", flush=True)
    for k, s in found.items():  # remember dead slugs too so the next run skips them
        for x in s:
            checked.setdefault(f"{k}:{x}", 0)
    OUT.write_text(json.dumps({"boards": boards, "checked": checked, "updated": time.strftime("%Y-%m-%d %H:%M")}, indent=1), encoding="utf-8")
    print("kept boards:", {k: len(v) for k, v in boards.items()}, "total", sum(len(v) for v in boards.values()))


if __name__ == "__main__":
    main()
