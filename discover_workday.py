"""Find Workday career sites (used by many large employers) the same way discover_companies.py finds the small ATS boards.
A Workday tenant answers /robots.txt with its site names only on its own server number (wd1, wd3, wd5, ...), so a guessed company name is checked on each of them,
then the site's public search API is asked for developer jobs. Result: boards['workday'] = ["tenant|wdN|site", ...] in discovered_sources.json.

  python discover_workday.py [N] [uk]    N untried names from the curated list + jobs.db (+ UK sponsor register with 'uk'); tried names are remembered in discover_wd_tried.json
Only public endpoints are read (robots.txt and the career sites' own search API)."""

import concurrent.futures as cf, json, re, sqlite3, sys
from pathlib import Path

ARGS = sys.argv[1:]
sys.argv = [sys.argv[0]]
ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))
import requests
import discover_companies as dc, rules
from settings import DATA, DB_PATH

OUT, TRIED = DATA / "discovered_sources.json", DATA / "discover_wd_tried.json"
SERVERS = ["wd3", "wd1", "wd5", "wd103", "wd12", "wd2", "wd102", "wd501"]
H = {"User-Agent": "jobbot personal job search"}
CURATED = """mastercard visa adobe nvidia salesforce autodesk intel dell hp workday schneiderelectric philips thales thalesgroup bnpparibas hsbc barclays ubs deutschebank allianz zurich axa generali
kpmg pwc ey deloitte bosch bmwgroup volkswagen mercedes bayer basf equinor shell bp totalenergies ing abnamro rabobank asml tomtom booking adyen elastic ikea volvogroup ericsson telia tele2 kone nordea
danskebank spotify klarna zalando sap mathworks ansys cadence synopsys keysight nxp stmicroelectronics infineon amd qualcomm micron arm analog nokia orange sanofi loreal danone michelin safran dassault edf engie veolia
capgemini atos sopra worldline amadeus ubisoft cisco juniper ibm oracle microsoft vmware broadcom paypal ebay intuit servicenow splunk okta atlassian twilio zoom docusign snowflake databricks workday sage experian
refinitiv lseg thomsonreuters wolterskluwer relx elsevier randstad adecco medtronic roche novartis abb alstom saab ericsson husqvarna atlascopco sandvik skf electrolux assaabloy hexagon trelleborg alfalaval
carlsberg novonordisk maersk vestas lego pandora orsted jyskebank nets sas finnair nokia fortum wartsila outokumpu stora upm neste elisa telia kesko fiskars kone cargotec metso valmet
ubs credit-suisse julius baer swissre lonza syngenta sika logitech temenos zurichinsurance swisscom sbb post
commerzbank dzbank helaba kfw mtu zeiss trumpf festo sick kuka bechtel eon rwe enbw vattenfall uniper tuv tuvsud dekra
telefonica santander bbva caixabank iberdrola repsol inditex amadeus indra everis
saudiaramco aramco sabic stc elm neom ooredoo qatarairways qatarenergy qnb etisalat emirates dp-world dubaiholding adnoc mubadala""".split()


def candidate_names(limit_uk):
    seen = []
    for n in CURATED:
        seen.append(n)
    db = sqlite3.connect(DB_PATH)
    for (c,) in db.execute("SELECT company FROM jobs GROUP BY lower(company) ORDER BY max(rowid) DESC"):
        if c:
            seen.append(c)
    if "uk" in ARGS:
        seen += [n for n in json.loads((DATA / "uk_sponsors.json").read_text(encoding="utf-8"))["names"] if dc.TECHY.search(n)]
    return seen


def find_site(tenant):
    for wd in SERVERS:
        try:
            r = requests.get(f"https://{tenant}.{wd}.myworkdayjobs.com/robots.txt", headers=H, timeout=10, allow_redirects=False)
        except Exception:
            continue
        if r.status_code == 200 and "Sitemap:" in r.text:
            sites = re.findall(r"myworkdayjobs\.com/([^/\s]+)/siteMap\.xml", r.text, re.I)
            return [f"{tenant}|{wd}|{s}" for s in dict.fromkeys(sites) if s.lower() not in ("en-us",)]
    return []


def check(slug):
    """Keep a site only if its search lists at least one wanted developer title in a place we can relocate to."""
    tenant, wd, site = slug.split("|")
    try:
        d = requests.post(
            f"https://{tenant}.{wd}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs",
            json={"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": "software engineer"},
            headers={**H, "Content-Type": "application/json", "Accept": "application/json"},
            timeout=25,
        ).json()
    except Exception:
        return slug, False
    ok = [j for j in d.get("jobPostings") or [] if rules.title_wanted(j.get("title"), tenant)]
    return slug, bool(ok)


def probe(name):
    out = []
    for tenant in dc.slugs_of(name):
        if "-" in tenant:
            continue  # Workday tenant names are single tokens
        for slug in find_site(tenant):
            s, ok = check(slug)
            if ok:
                out.append(s)
    return name, out


def main():
    limit = int(ARGS[0]) if ARGS and ARGS[0].isdigit() else 800
    tried = set(json.loads(TRIED.read_text(encoding="utf-8"))) if TRIED.exists() else set()
    data = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {"boards": {}}
    have = set(data.setdefault("boards", {}).get("workday", []))
    picked = []
    for n in candidate_names("uk" in ARGS):
        k = (n or "").strip().lower()
        if not k or k in tried or k in picked:
            continue
        picked.append(k)
        if len(picked) >= limit:
            break
    print(f"[discover_workday] {len(picked)} names")
    new = []
    with cf.ThreadPoolExecutor(24) as ex:
        for name, slugs in ex.map(probe, picked):
            for s in slugs:
                if s not in have:
                    have.add(s)
                    new.append(s)
    tried.update(picked)
    TRIED.write_text(json.dumps(sorted(tried)), encoding="utf-8")
    data = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {"boards": {}}  # re-read: other discovery jobs may have written meanwhile
    cur = data.setdefault("boards", {}).setdefault("workday", [])
    for s in new:
        if s not in cur:
            cur.append(s)
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[discover_workday] new Workday sites: {len(new)}", new)


if __name__ == "__main__":
    main()
