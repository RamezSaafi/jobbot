"""Light probes of each job system's public listing endpoint: jobs_of(kind, slug) -> [(title, location), ...] or None if the board does not exist."""

import xml.etree.ElementTree as ET
import requests

H = {"User-Agent": "Mozilla/5.0"}


def get(url):
    try:
        r = requests.get(url, timeout=12, headers=H)
        return r if r.status_code == 200 else None
    except Exception:
        return None


def jobs_of(kind, slug):
    if kind == "greenhouse":
        r = get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs")
        return [(j["title"], (j.get("location") or {}).get("name", "")) for j in r.json()["jobs"]] if r else None
    if kind == "ashby":
        r = get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
        return [(j["title"], j.get("location") or "") for j in r.json().get("jobs", [])] if r else None
    if kind == "lever":
        r = get(f"https://api.lever.co/v0/postings/{slug}?mode=json")
        return [(j["text"], (j.get("categories") or {}).get("location") or "") for j in r.json()] if r and isinstance(r.json(), list) else None
    if kind == "recruitee":
        r = get(f"https://{slug}.recruitee.com/api/offers/")
        return [(o["title"], ", ".join(x for x in (o.get("city"), o.get("country")) if x)) for o in r.json().get("offers", [])] if r else None
    if kind == "personio":
        r = get(f"https://{slug}.jobs.personio.de/xml")
        if not r:
            return None
        try:
            return [(p.findtext("name", ""), p.findtext("office", "")) for p in ET.fromstring(r.content).findall("position")]
        except Exception:
            return None
    if kind == "workable":
        r = get(f"https://apply.workable.com/api/v1/widget/accounts/{slug}")
        return [(j["title"], ", ".join(x for x in (j.get("city"), j.get("country")) if x)) for j in r.json().get("jobs", [])] if r else None
    if kind == "smartrecruiters":
        r = get(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100")
        if not r:
            return None
        return [
            (p["name"], ", ".join(x for x in ((p.get("location") or {}).get("city"), (p.get("location") or {}).get("country")) if x))
            for p in r.json().get("content", [])
        ]
    if kind == "teamtailor":
        r = get(f"https://{slug}.teamtailor.com/jobs.rss")
        if not r:
            return None
        try:
            return [
                (
                    i.findtext("title", ""),
                    i.findtext(
                        "{https://teamtailor.com/locations}locations/{https://teamtailor.com/locations}location/{https://teamtailor.com/locations}city"
                    )
                    or i.findtext("location")
                    or "",
                )
                for i in ET.fromstring(r.content).iter("item")
            ]
        except Exception:
            return None
    return None
