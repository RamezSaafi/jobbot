"""Find career boards for companies we already KNOW about but only see through job aggregators (EURES, freehire, Arbeitnow, Workable search, ...).
For each company name in jobs.db without a board yet, guess its board name (alnum / hyphenated), probe the public listing endpoint of every job system,
and keep the boards that list relevant jobs in a place we can relocate to. Result: added to discovered_sources.json, which `jobbot.py fetch` reads.

  python discover_companies.py [N]        probe the next N untried companies from jobs.db (default 600); names already tried are remembered in discover_tried.json
  python discover_companies.py N uk       the same for tech-looking employers on the UK Home Office register of licensed visa sponsors (uk_sponsors.json)
Only public listing endpoints are read, the same ones the fetchers use. Run weekly by run_discover.bat.
"""

import concurrent.futures as cf, json, re, sqlite3, sys
from pathlib import Path

ARGS = sys.argv[1:]
sys.argv = [sys.argv[0]]
ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))
import places, probe_lib, rules, settings
from settings import DATA, DB_PATH

OUT, TRIED = DATA / "discovered_sources.json", DATA / "discover_tried.json"
KINDS = ["greenhouse", "lever", "ashby", "recruitee", "personio", "workable", "smartrecruiters", "teamtailor"]
LEGAL = re.compile(
    r"\b(gmbh|ag|se|sa|sas|sarl|bv|b\.v\.|nv|ab|oy|oyj|as|a/s|ltd|limited|inc|llc|plc|co|kg|ug|mbh|group|groupe|holding|international|deutschland|france|europe|sweden|finland|germany|netherlands|nederland|belgium|the)\b\.?",
    re.I,
)


def slugs_of(company):
    name = LEGAL.sub(" ", (company or "").lower().replace("&", " and "))
    name = re.sub(r"[^a-z0-9 ]", " ", name)
    words = name.split()
    if not words or len(words) > 4:
        return []
    out = {"".join(words), "-".join(words)}
    return [s for s in out if 3 <= len(s) <= 40]


def known_boards():
    have = {}
    for kind, v in settings.CFG["sources"].items():
        if isinstance(v, list):
            have[kind] = set(v)
    try:
        for kind, v in json.loads(OUT.read_text(encoding="utf-8")).get("boards", {}).items():
            have.setdefault(kind, set()).update(v)
    except Exception:
        pass
    return have


def probe(task):
    kind, slug = task
    try:
        js = probe_lib.jobs_of(kind, slug)
    except Exception:
        return task, None
    if not js:
        return task, None
    wanted = [t for t, loc in js if rules.title_wanted(t, slug) and places.location_ok(loc)]
    return task, (len(js), len(wanted)) if wanted else None


TECHY = re.compile(
    r"soft|tech|digital|data|cloud|system|solution|labs?|apps?|cyber|online|platform|games|gaming|fintech|robot|engineer|automation|network|web|code|coding|analytic|studio|interactive|commerce|intelligen|machine|comput|electronic|mobile|internet|saas|crypto|block|stream|travel|booking|dev|logic|bits|byte|pixel|quantum|photonic|semicond|sensor|insurtech|ai$|ml$"
)


def main():
    limit = int(ARGS[0]) if ARGS and ARGS[0].isdigit() else 600
    tried = set(json.loads(TRIED.read_text(encoding="utf-8"))) if TRIED.exists() else set()
    have = known_boards()
    allhave = set().union(*have.values()) if have else set()
    db = sqlite3.connect(DB_PATH)
    if "uk" in ARGS:
        names = [n for n in json.loads((DATA / "uk_sponsors.json").read_text(encoding="utf-8"))["names"] if TECHY.search(n)]
    else:
        names = [r[0] for r in db.execute("SELECT company FROM jobs GROUP BY lower(company) ORDER BY max(rowid) DESC")]
    picked = []
    for company in names:
        key = (company or "").strip().lower()
        if key in tried or not key or key == "unknown":
            continue
        picked.append((key, company))
        if len(picked) >= limit:
            break
    print(f"[discover_companies] {len(picked)} companies", flush=True)
    total = 0
    for i in range(0, len(picked), 300):  # saved after every 300 companies: an interrupted run keeps what it found
        chunk = picked[i : i + 300]
        todo = [(k, s) for _, company in chunk for s in slugs_of(company) if s not in allhave for k in KINDS]
        new = {}
        with cf.ThreadPoolExecutor(24) as ex:
            for (kind, slug), res in ex.map(probe, todo):
                if res:
                    new.setdefault(kind, []).append(slug)
        tried.update(key for key, _ in chunk)
        TRIED.write_text(json.dumps(sorted(tried)), encoding="utf-8")
        data = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {"boards": {}}  # re-read: other discovery scripts write the same file
        added = 0
        for kind, slugs in new.items():
            cur = data.setdefault("boards", {}).setdefault(kind, [])
            for s in slugs:
                if s not in cur:
                    cur.append(s)
                    added += 1
        OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        total += added
        print(f"[discover_companies] {min(i + 300, len(picked))}/{len(picked)} done, +{added} boards: {new}", flush=True)
    print(f"[discover_companies] new boards in total: {total}")


if __name__ == "__main__":
    main()
