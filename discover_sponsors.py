"""Visa-friendly employers in the Netherlands: the Dutch immigration service (IND) publishes a public register of recognised sponsors (about 13,000 companies
that may hire non-EU skilled workers). This script reads it, guesses each tech-looking company's job-board names on the free ATS systems, probes them, and saves the boards
that list relevant jobs. Jobs at these companies in the Netherlands are then marked as offering visa sponsorship (see cmd_fetch).

  python discover_sponsors.py        (a few minutes to ~20 min; re-run when you like)
"""

import concurrent.futures as cf, json, re, sys, time
from pathlib import Path
import requests

sys.argv = [sys.argv[0]]
ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))
import discover, settings
from settings import DATA

IND = "https://ind.nl/en/public-register-recognised-sponsors/public-register-regular-labour-and-highly-skilled-migrants"
LEGAL = re.compile(
    r"\b(b\.?v\.?|n\.?v\.?|v\.?o\.?f\.?|c\.?v\.?|holding|holdings|nederland|netherlands|international|europe|stichting|ltd|limited|gmbh|inc|llc|sarl|the)\b",
    re.I,
)
TECHY = re.compile(
    r"soft|tech|digital|data|cloud|\bit\b|system|solution|\blabs?\b|\bapps?\b|\bai\b|cyber|online|platform|games?|fintech|\bpay|robot|engineer|automation|network|\bweb|code|\bdev\b|analytics|"
    r"ventures|media|sensor|photonic|semicond|quantum|space|mobility|innovat|studio|interactive|commerce|intelligen|machine|compute|electronic|mobile|internet|saas|crypto|block|stream|travel|booking|ticket|energy|health|bio",
    re.I,
)


def sponsor_names():
    t = requests.get(IND, headers={"User-Agent": "Mozilla/5.0"}, timeout=90).text
    lines = [x.strip() for x in re.sub(r"<[^>]+>", "\n", t).split("\n") if x.strip()]
    names = [lines[i - 1].replace('""', '"').strip('" ') for i, x in enumerate(lines) if re.fullmatch(r"\d{8}", x) and i > 0]
    return sorted(set(names))


def slug_variants(name):
    base = re.sub(r"[^a-z0-9 ]", "", LEGAL.sub(" ", name.lower().replace("&", " and "))).strip()
    words = base.split()
    if not words:
        return []
    v = {"".join(words), "-".join(words)}
    if len(words) > 2:
        v |= {"".join(words[:2]), "-".join(words[:2])}
    return [x for x in v if 3 <= len(x) <= 40]


def norm(name):
    """Company name reduced to letters and digits without legal suffixes, so 'Booking.com B.V.' and 'booking.com' compare equal."""
    return re.sub(r"[^a-z0-9]", "", LEGAL.sub(" ", (name or "").lower().replace("&", " and ")))


def refresh_names():
    """Download the IND register and keep the normalized names in ind_sponsors.json (used by `jobbot.py fetch` to flag visa-friendly Dutch employers)."""
    names = sponsor_names()
    out = sorted({norm(n) for n in names if len(norm(n)) >= 4})
    (DATA / "ind_sponsors.json").write_text(json.dumps({"updated": time.strftime("%Y-%m-%d"), "names": out}), encoding="utf-8")
    print(len(out), "normalized sponsor names saved to ind_sponsors.json")


def refresh_uk():
    """UK Home Office register of licensed sponsors (Skilled Worker route): organisations that may sponsor a work visa. Saved as normalized names in uk_sponsors.json."""
    import csv, io

    page = requests.get(
        "https://www.gov.uk/government/publications/register-of-licensed-sponsors-workers", headers={"User-Agent": "Mozilla/5.0"}, timeout=60
    ).text
    link = re.search(r'href="(https://assets\.publishing\.service\.gov\.uk/[^"]+\.csv)"', page).group(1)
    text = requests.get(link, headers={"User-Agent": "Mozilla/5.0"}, timeout=180).content.decode("utf-8-sig", "ignore")
    names = set()
    for row in csv.DictReader(io.StringIO(text)):
        route = row.get("Route") or ""
        rating = row.get("Type & Rating") or ""
        if "Skilled Worker" in route and "A rating" in rating or "Skilled Worker" in route and "Premium" in rating:
            n = norm(row.get("Organisation Name") or "")
            if len(n) >= 4:
                names.add(n)
    (DATA / "uk_sponsors.json").write_text(json.dumps({"updated": time.strftime("%Y-%m-%d"), "names": sorted(names)}), encoding="utf-8")
    print(len(names), "UK licensed Skilled Worker sponsors saved to uk_sponsors.json")


def main():
    names = sponsor_names()
    techy = [n for n in names if TECHY.search(n)]
    print(len(names), "recognised sponsors;", len(techy), "look tech-related", flush=True)
    import importlib.util

    spec = importlib.util.spec_from_file_location("probe_lib", str(ROOT / "probe_lib.py"))
    pl = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pl)
    discover.PROBE = pl.jobs_of
    have = {k: set(v) for k, v in settings.CFG["sources"].items() if isinstance(v, list)}
    out = (
        json.loads((DATA / "discovered_sources.json").read_text(encoding="utf-8"))
        if (DATA / "discovered_sources.json").exists()
        else {"boards": {}, "checked": {}}
    )
    checked = out.setdefault("checked", {})
    tasks = []
    for n in techy:
        for s in slug_variants(n):
            for k in ("recruitee", "teamtailor", "personio", "workable", "greenhouse", "lever", "smartrecruiters", "ashby"):
                if s not in have.get(k, set()) and f"{k}:{s}" not in checked:
                    tasks.append((k, s))
    tasks = list(dict.fromkeys(tasks))
    print(len(tasks), "board guesses to probe", flush=True)
    sponsor = out.setdefault("nl_sponsor_boards", [])
    kept = done = 0
    with cf.ThreadPoolExecutor(64) as ex:
        for res in ex.map(discover.probe, tasks):
            done += 1
            if done % 3000 == 0:
                print(f"  probed {done}/{len(tasks)}; kept {kept}", flush=True)
            if res is None:
                continue
            checked[f"{res['kind']}:{res['slug']}"] = res["total"]
            if res["relevant"] >= 1 or res["eu_tech"] >= 2:
                out["boards"].setdefault(res["kind"], [])
                if res["slug"] not in out["boards"][res["kind"]]:
                    out["boards"][res["kind"]].append(res["slug"])
                    kept += 1
                key = f"{res['kind']}:{res['slug']}"
                if key not in sponsor:
                    sponsor.append(key)
    out["updated"] = time.strftime("%Y-%m-%d %H:%M")
    (DATA / "discovered_sources.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print("new sponsor boards kept:", kept, "| total sponsor boards:", len(sponsor))


if __name__ == "__main__":
    refresh_names()
    refresh_uk()
