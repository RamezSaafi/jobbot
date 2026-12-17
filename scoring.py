"""The score, rescore and stretch commands: the model proposes a score, rules.evaluate has the last word."""

import re

import requests

from documents import cmd_prepare
from duplicates import known_employer
from fetchers import EURES_BAD_OFFERING, FRANCE_TRAVAIL, eures_detail, francetravail_open, workable_account_jobs
from llm import ensure_ollama
from places import AU_CITIZEN_ONLY, GULF_NATIONALS, is_au, is_gulf, is_na, is_uk, location_ok, remote_europe_with_help, remote_open
from postings import posting_state
from rules import UK_SPONSOR_MARK, WORKDAY_MIN_SCORE, WORKDAY_URL, entry_level_signal, evaluate, pass_bar, precheck, stretch_ok, strip_html
from settings import CFG
from store import db, set_status


def cmd_stretch():
    """The 'stretch' tier: developer roles that ask for about 2 years (more than your profile shows). Pick which ones to prepare a CV and letter for."""
    rows = db.execute("SELECT * FROM jobs WHERE status='stretch' ORDER BY id").fetchall()
    if not rows:
        print("No stretch postings right now.")
        return
    for i, r in enumerate(rows, 1):
        print(f"{i:2d}. {r['title'].strip()[:50]} @ {r['company'][:24]} ({r['location'][:24]})\n     {r['reasons'][:120]}\n     {r['url']}")
    pick = input("\nPrepare which? (numbers separated by commas, Enter to skip) > ").strip()
    ids = [rows[int(x) - 1]["id"] for x in re.findall(r"\d+", pick) if 0 < int(x) <= len(rows)]
    for jid in ids:
        set_status(jid, "scored", score=60)
    if ids:
        ensure_ollama()
        cmd_prepare()
        print(f"{len(ids)} stretch posting(s) added to your queue (python jobbot.py apply).")


def brainport_full_text(r):
    """Brainport's list holds only the duties of a job; the requirements (years of experience, Dutch, degree) are on the posting page.
    Returns the page text, 'gone' if the page was removed (404/410), or None when it cannot be read (aggregators such as Indeed or Adzuna block programs).
    """
    try:
        x = requests.get(r["url"], headers={"User-Agent": "jobbot personal job search"}, timeout=30)
    except Exception:
        return None
    if x.status_code in (404, 410):
        return "gone"
    if x.status_code != 200:
        return None
    try:
        if "pdf" in x.headers.get("content-type", "").lower() or r["url"].lower().split("?")[0].endswith(".pdf"):
            import pymupdf

            txt = "\n".join(pg.get_text() for pg in pymupdf.open(stream=x.content, filetype="pdf"))
        else:
            txt = strip_html(x.text)
    except Exception:
        return None
    return txt if len(txt) > 300 else None


PLATSBANKEN_RE = re.compile(r"arbetsformedlingen\.se/platsbanken/annonser/(\d+)", re.I)


def platsbanken_extra(r):
    """-> ('gone', None) if the employer removed the ad; (None, (required_text, merit_note)) otherwise; (None, None) if the ad cannot be read.
    Required experience is written as 'N years of experience' so the normal seniority check counts it; a merit is written in Swedish ('N ar') so it is NOT counted, only shown.
    """
    m = PLATSBANKEN_RE.search(r["url"] or "")
    if not m:
        return None, None
    try:
        x = requests.get(
            f"https://jobsearch.api.jobtechdev.se/ad/{m.group(1)}",
            headers={"User-Agent": "jobbot personal job search", "accept": "application/json"},
            timeout=30,
        )
        if x.status_code == 404:
            return "gone", None
        if x.status_code != 200:
            return None, None
        d = x.json()
    except Exception:
        return None, None
    if d.get("removed"):
        return "gone", None
    req, merit = [], []
    for e in (d.get("must_have") or {}).get("work_experiences") or []:
        if (e.get("weight") or 0) >= 1:
            req.append(f"Required work experience (Platsbanken): {e.get('label')}, {e['weight']} years of experience or more.")
    for e in (d.get("nice_to_have") or {}).get("work_experiences") or []:
        if (e.get("weight") or 0) >= 3:
            merit.append(f"MERIT (meriterande, not required): {e.get('label')}, {e['weight']} ar eller mer")
    return None, ("\n".join(req), "; ".join(merit))


def cmd_score():
    rows = db.execute("SELECT * FROM jobs WHERE status='new'").fetchall()
    applied = {c.lower() for (c,) in db.execute("SELECT company FROM jobs WHERE status='applied'")}
    for r in rows:
        if (r["source"] or "") == "brainport" and "[full posting]" not in (r["description"] or ""):  # read the requirements too, not only the duties
            full = brainport_full_text(r)
            if full == "gone":
                set_status(r["id"], "rejected", score=0, reasons="posting page is gone (HTTP 404/410)")
                continue
            if full:
                db.execute("UPDATE jobs SET description=? WHERE id=?", ((r["description"] or "") + "\n\n[full posting]\n" + full[:12000], r["id"]))
                r = db.execute("SELECT * FROM jobs WHERE id=?", (r["id"],)).fetchone()
        merit_note = ""
        if PLATSBANKEN_RE.search(r["url"] or "") and "[platsbanken]" not in (
            r["description"] or ""
        ):  # Swedish ads: read the structured experience field and the 'removed' flag
            gone, extra = platsbanken_extra(r)
            if gone:
                set_status(r["id"], "rejected", score=0, reasons="the employer removed the ad on Platsbanken")
                continue
            if extra:
                req_text, merit_note = extra
                db.execute(
                    "UPDATE jobs SET description=? WHERE id=?",
                    ((r["description"] or "") + "\n\n[platsbanken]\n" + req_text + ("\n" + merit_note if merit_note else ""), r["id"]),
                )
                r = db.execute("SELECT * FROM jobs WHERE id=?", (r["id"],)).fetchone()
        elif "MERIT (meriterande" in (r["description"] or ""):
            merit_note = re.search(r"MERIT \(meriterande[^\n]*", r["description"]).group(0)
        if (
            known_employer(r["company"]) and (r["company"] or "").lower() in applied
        ):  # same employer as an application you already sent: the job is still scored and shown, with a note
            merit_note = (merit_note + "; " if merit_note else "") + "NOTE: you already applied to another role at this company"
        loc = (r["location"] or "").lower()
        if loc and not (location_ok(loc) or remote_europe_with_help(r) or remote_open(r)):
            set_status(r["id"], "rejected", score=0, reasons=f"location outside target: {r['location']}")
            continue
        if (
            CFG["search"].get("remote_entry_only")
            and not (location_ok(loc) or remote_europe_with_help(r))
            and remote_open(r)
            and not entry_level_signal(r)
        ):
            set_status(r["id"], "rejected", score=0, reasons="remote job: entry-level not confirmed (config: entry-level only for remote roles)")
            continue
        if (
            is_uk(loc)
            and not any(k in loc for k in ("germany", "france", "netherlands", "ireland", "sweden", "finland", "belgium"))
            and r["visa_signal"] != "offered"
            and UK_SPONSOR_MARK.strip() not in (r["description"] or "")
        ):
            set_status(
                r["id"], "rejected", score=0, reasons="UK role: the employer is not a licensed visa sponsor and the posting offers no sponsorship"
            )
            continue
        # fmt: off
        european = ("germany", "france", "netherlands", "ireland", "sweden", "finland", "belgium", "spain", "portugal", "poland", "italy",
            "austria", "denmark", "norway", "switzerland")
        # fmt: on
        if is_na(loc) and not is_uk(loc) and not any(k in loc for k in european) and r["visa_signal"] != "offered" and not remote_open(r):
            set_status(
                r["id"],
                "rejected",
                score=0,
                reasons="US/Canada role: the posting mentions no visa sponsorship or relocation help, so a candidate who needs a visa cannot be hired",
            )
            continue
        if is_au(loc) and not remote_open(r):
            au_text = (r["title"] or "") + " " + (r["description"] or "")[:8000]
            if AU_CITIZEN_ONLY.search(au_text):
                set_status(r["id"], "rejected", score=0, reasons="Australia role limited to citizens / permanent residents / cleared staff")
                continue
            if r["visa_signal"] != "offered":
                set_status(
                    r["id"],
                    "rejected",
                    score=0,
                    reasons="Australia role: the posting mentions no visa sponsorship or relocation help, so a candidate who needs a visa cannot be hired",
                )
                continue
        if is_gulf(loc) and GULF_NATIONALS.search((r["title"] or "") + " " + (r["description"] or "")[:6000]):
            set_status(r["id"], "rejected", score=0, reasons="Gulf role limited to nationals (Saudization / citizens only)")
            continue
        why = precheck(r)
        if why:  # the deterministic rules already decide this one: no need to wait for the model
            set_status(r["id"], "stretch" if (why.startswith("asks about 2") and stretch_ok(r)) else "rejected", score=0, reasons=why)
            continue
        try:
            score, reasons, family = evaluate(r)
            if merit_note:
                reasons += " | " + merit_note
            ok = pass_bar(r, score)
            if ok and (r["source"] or "") in (
                "freehire",
                "tyomarkkinatori",
            ):  # freehire's own 'open' flag lags behind the employer: positive proof before a CV and letter are prepared
                st = posting_state(r["url"])
                if st != "open":
                    ok, reasons = False, (
                        "posting no longer open (freshness check)"
                        if st == "closed"
                        else "could not confirm the posting is still open (employer page unreadable)"
                    )
            if (
                ok and (r["source"] or "") == "workablesearch"
            ):  # Workable: the posting must be in the company's CURRENT openings; use the real application page
                m = re.search(r"\[workable-account:([\w\-]+)\]", r["description"] or "")
                listing = workable_account_jobs(m.group(1)) if m else None
                if listing is not None:
                    code = listing.get((r["title"] or "").strip().lower())
                    if not code:
                        ok, reasons = False, "not in the company's current Workable openings (probably filled)"
                    else:
                        db.execute("UPDATE jobs SET url=? WHERE id=?", (f"https://apply.workable.com/{m.group(1)}/j/{code}/", r["id"]))
            if ok and (
                (r["source"] or "") == "eures" or "europa.eu/eures" in (r["url"] or "")
            ):  # EURES (also when freehire found it): confirm it is still open, not an apprenticeship, and use the employer's real application route
                info = eures_detail(r["url"])
                if info and info.get("gone"):
                    ok, reasons = False, "posting no longer listed on EURES"
                elif info and info.get("offering") in EURES_BAD_OFFERING:
                    ok, reasons = False, f"contract type: {info['offering']}"
                elif info and (info.get("apply_url") or info.get("email")):
                    db.execute(
                        "UPDATE jobs SET url=COALESCE(?, url), contact_email=COALESCE(?, contact_email) WHERE id=?",
                        (info.get("apply_url"), info.get("email"), r["id"]),
                    )
                    if info.get("apply_url") and FRANCE_TRAVAIL.search(info["apply_url"]) and not info.get("email"):
                        if not francetravail_open(info["apply_url"]):
                            ok, reasons = False, "France Travail offer already closed"
                        elif not CFG.get("france_travail_account"):  # with your own France Travail account these are kept and applied to there
                            set_status(r["id"], "parked", score=score, reasons=reasons + " | PARKED: apply only through a France Travail account")
                            print(f"[score] {score:3d}  [{family}] PARKED (France Travail only) {r['title'][:40]} @ {r['company'][:22]}")
                            continue
            if (
                ok and WORKDAY_URL.search(r["url"] or "") and score < WORKDAY_MIN_SCORE
            ):  # every Workday employer needs its own new account: only worth it for a strong match
                set_status(
                    r["id"],
                    "parked",
                    score=score,
                    reasons=reasons + f" | PARKED: Workday needs a new account for this employer (kept only when the score is {WORKDAY_MIN_SCORE}+)",
                )
                print(f"[score] {score:3d}  [{family}] PARKED (Workday account) {r['title'][:40]} @ {r['company'][:22]}")
                continue
            set_status(r["id"], "scored" if ok else "rejected", score=score, reasons=reasons)
            print(f"[score] {score:3d}  [{family}] {r['title'][:46]} @ {r['company'][:22]}")
        except Exception as e:
            print(f"[score] error on {r['id']}: {e}")


def cmd_rescore():
    """Re-judge applications still waiting for review under the current rules. Letters and CVs are left untouched."""
    for r in db.execute(
        "SELECT * FROM jobs WHERE status LIKE 'prepared%' AND source != 'manual'"
    ).fetchall():  # jobs you added yourself are never dropped
        try:
            score, reasons, family = evaluate(r)
            if pass_bar(r, score):
                set_status(r["id"], r["status"], score=score, reasons=reasons)
                print(f"[rescore] keep  {score:3d} [{family}] {r['title'].strip()[:46]} @ {r['company'][:22]}")
            else:
                set_status(r["id"], "rejected", score=score, reasons=f"[{family}] {reasons}")
                print(f"[rescore] DROP  {score:3d} [{family}] {r['title'].strip()[:46]} @ {r['company'][:22]}")
        except Exception as e:
            print(f"[rescore] error on {r['id']}: {e}")
