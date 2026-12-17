"""Finds the same job posted twice (several cities, or several times on a job board)."""

import re

from llm import llm_json
from rules import priority_bonus
from settings import CFG
from store import db

# job boards and recruiters that list many different employers: never named as the employer in a letter
AGGREGATOR = re.compile(r"\s*(?:" + "|".join(re.escape(w) for w in CFG["search"].get("aggregators") or ["jobgether"]) + ")", re.I)


def clean_title(title):
    """'Hybrid Junior Java Developer - Torino | Spring/Hibernate & SQL' -> 'Hybrid Junior Java Developer'; drops (m/f/d) tags."""
    s = re.sub(r"\s+", " ", (title or "").replace("\xa0", " ")).strip()
    s = re.sub(r"\s*[\(\[]\s*(?:[mwfhdxn]\s*[/|]\s*){1,3}[mwfhdxn]\s*[\)\]]|\s*\(?\bH/F\b\)?", "", s, flags=re.I)
    head = re.split(r"\s+[|\u2013\u2014]\s+|\s*\|\s*" + (r"|\s+-\s+" if len(s) > 50 else ""), s)[0].strip(" -,")
    return head if len(head) >= 12 else s


def _posting_body(r):
    """Posting text with its own location removed, so the same job listed once per country reads the same."""
    t = (r["description"] or "")[:2500].lower()
    loc = (r["location"] or "").lower().strip()
    if loc:
        t = t.replace(loc, " ")
    return re.sub(r"\W+", " ", t).strip()


def same_posting(a, b):
    """True if two postings advertise the same job opening (only the country or city may differ). Near-identical text is decided directly, clearly different text is a no;
    anything in between is decided by the local LLM. If the LLM fails the answer is False (a job is never hidden on a guess)."""
    import difflib

    ta, tb = _posting_body(a), _posting_body(b)
    if not ta or not tb:
        return False
    ratio = difflib.SequenceMatcher(None, ta, tb, autojunk=False).ratio()
    if ratio >= 0.97:
        return True
    if ratio < 0.55:
        return False
    try:
        ans = llm_json(
            "You compare two job postings. Say whether they advertise the SAME job opening: same role, same responsibilities and requirements, same hiring company or partner. "
            'A difference in country, city or remote region alone does NOT make them different jobs. Different duties, seniority or tech stack DO. Return JSON: {"same": true|false, "why": "one short sentence"}',
            f"POSTING A (location: {a['location']}):\n{(a['description'] or '')[:1800]}\n\nPOSTING B (location: {b['location']}):\n{(b['description'] or '')[:1800]}",
        )
        return bool(ans.get("same"))
    except Exception as e:
        print(f"[dedupe] LLM check failed ({e}); kept both", flush=True)
        return False


def dedupe_repeats(apply=True):
    """A posting that repeats is shown once: the best copy stays 'prepared', the others become 'rejected' with the reason 'repeat of <id>'. A job you already applied to counts as the original.
    Same employer and same title = repeat. For recruiters and job boards (one listing per country) the local LLM also checks that the texts describe the same job.
    Employers that are not named are never grouped. Returns (groups, removed)."""
    groups = {}
    for r in db.execute("SELECT * FROM jobs WHERE status IN ('prepared','applied','sent')").fetchall():
        if not known_employer(r["company"]):
            continue
        key = ((r["company"] or "").lower().strip(), re.sub(r"\s+", " ", (r["title"] or "").lower()).strip())
        groups.setdefault(key, []).append(r)
    removed, ngroups = [], 0
    for (company, _), rs in groups.items():
        if len(rs) < 2:
            continue
        if AGGREGATOR.match(company):  # one listing per country: split the group into truly different jobs (LLM-checked)
            rs.sort(key=lambda r: (r["status"] not in ("applied", "sent"), -priority_bonus(r), -(r["score"] or 0), r["id"]))
            clusters = []
            for r in rs:
                for cl in clusters:
                    if same_posting(cl[0], r):
                        cl.append(r)
                        break
                else:
                    clusters.append([r])
        else:
            clusters = [rs]
        for cl in clusters:
            done = [r for r in cl if r["status"] in ("applied", "sent")]
            waiting = [r for r in cl if r["status"] == "prepared"]
            if not waiting:
                continue
            waiting.sort(key=lambda r: (-priority_bonus(r), -(r["score"] or 0), r["id"]))
            keeper = done[0] if done else waiting[0]
            extra = waiting if done else waiting[1:]
            if not extra:
                continue
            ngroups += 1
            for r in extra:
                removed.append((r, keeper))
                if apply:
                    db.execute(
                        "UPDATE jobs SET status='rejected', reasons=COALESCE(reasons,'') || ? WHERE id=?",
                        (
                            (
                                f" | repeat of {keeper['id']} (same job, listed again for another place)"
                                if AGGREGATOR.match(company)
                                else f" | repeat of {keeper['id']} (same employer and title)"
                            ),
                            r["id"],
                        ),
                    )
    if apply:
        db.commit()
    return ngroups, removed


UNKNOWN_EMPLOYER = {
    "",
    "?",
    "unknown",
    "n/a",
    "non renseigné",
    "non renseigne",
    "confidentiel",
    "anonyme",
}  # a placeholder is not one company: never treat two of them as the same employer


def known_employer(name):
    return (name or "").strip().lower() not in UNKNOWN_EMPLOYER
