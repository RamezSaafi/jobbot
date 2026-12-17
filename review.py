"""What you look at: the review page, job folders, lists and the daily digest."""

import datetime as dt
import os
import subprocess
import webbrowser

import cvmatch
from postings import cmd_check
from rules import WORKDAY_URL, seniority_check, student_only, visa_tag
from settings import DATA, OUT
from store import db, folder_of, set_status


def track_label(r):
    tr = r["track"] if "track" in r.keys() else None
    base = {"graduate": "GRADUATE PROGRAMME", "junior": "junior / entry-level role"}.get(tr, "regular role")
    so = student_only(r["description"])
    return base + (f"  | check eligibility, may want a current student or a graduation year: ...{so}..." if so else "")


def sen_label(r):
    v, ev = seniority_check(r["title"], r["description"])
    return {
        "ok": "OK - " + ev[:110],
        "stretch": "STRETCH (about 2 years) - " + ev[:110],
        "too_senior": "TOO SENIOR - " + ev[:110],
        "unstated": "not stated in the posting (check it yourself)",
        "senior_wording": "SENIOR-SOUNDING - " + ev[:110],
    }[v]


_PS_CLOSE_JOB_FOLDERS = r"""
$sh = New-Object -ComObject Shell.Application
foreach ($w in @($sh.Windows())) {
  try {
    $p = $w.Document.Folder.Self.Path
    if ($p -and $p.ToLower().StartsWith($env:JB_ROOT)) { $w.Quit() }
  } catch {}
}
"""


def close_job_folders():
    """Close the Explorer windows that show a job folder inside out/ (any other Explorer window, and out/ itself, are left alone)."""
    try:
        root = str(OUT.resolve()).lower().rstrip("\\") + "\\"
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS_CLOSE_JOB_FOLDERS],
            env={**os.environ, "JB_ROOT": root},
            capture_output=True,
            timeout=25,
            creationflags=0x08000000,
        )
    except Exception:
        pass


def open_job_folder(folder):
    """Open this job's folder; every other job folder is closed first, so exactly one is open while you apply."""
    close_job_folders()
    try:
        os.startfile(folder)
    except Exception as e:
        print(f"  (could not open the folder: {e})")


def cmd_review():
    cmd_check()  # never show postings that have closed
    rows = db.execute(
        "SELECT * FROM jobs WHERE status LIKE 'prepared%' ORDER BY (track IS NOT NULL) DESC, (track='graduate') DESC, (visa_signal='offered') DESC, score DESC"
    ).fetchall()
    if not rows:
        print("Nothing to review.")
    for r in rows:
        visa = visa_tag(r) or {
            "offered": "SPONSORSHIP/RELOCATION MENTIONED",
            "blocked": "!! REQUIRES EXISTING WORK AUTHORIZATION - probably not for you",
        }.get(r["visa_signal"], "not mentioned")
        print(
            f"\n{'='*70}\n[{r['score']}] {r['title']} @ {r['company']} - {r['location']}\nVisa: {visa}\nTrack: {track_label(r)}\nExperience asked: {sen_label(r)}\nCV match: {cvmatch.label(cvmatch.analyse(r['title'], r['description']))}\n{r['url']}\nFiles: data\\out\\{r['folder']}\nWhy: {r['reasons']}\nContact email: {r['contact_email'] or 'none (apply via link)'}"
            + (
                "\nACCOUNT NEEDED: Workday asks for a new account at this employer (use the browser's password manager)"
                if WORKDAY_URL.search(r["url"] or "")
                else ""
            )
        )
        warn = folder_of(r) / "warnings.txt"
        if warn.exists():
            print("!! UNVERIFIED CLAIMS - fix or reject:\n" + warn.read_text(encoding="utf-8"))
        print("-" * 70 + "\n" + (folder_of(r) / "letter.txt").read_text(encoding="utf-8"))
        opened = False
        while True:
            a = input("\n[o]pen posting+folder   [d]one: I applied   [r]eject   [s]kip for now   [q]uit > ").strip().lower()
            if a == "o":
                open_job_folder(folder_of(r))
                webbrowser.open(r["url"])
                opened = True
            elif a == "d":
                if not opened:
                    print("Open the posting first (o), submit the application, then press d.")
                    continue
                set_status(r["id"], "applied")
                print("-> marked as applied")
                break
            elif a == "r":
                set_status(r["id"], "rejected")
                break
            elif a == "s":
                break
            elif a == "q":
                return


def cmd_list():
    for s, n in db.execute("SELECT status, COUNT(*) FROM jobs GROUP BY status"):
        print(f"{s:16s}{n}")
    print("\nApplications (applied first, then waiting for review):")
    for r in db.execute(
        "SELECT * FROM jobs WHERE status IN ('applied','prepared','prepared_nopdf') ORDER BY status, (visa_signal='offered') DESC, score DESC"
    ):
        print(f"  [{r['status']:8s}] {r['company']:22s} {r['title'].strip()[:48]:48s} -> data\\out\\{r['folder']}")


def write_digest(since):
    rows = db.execute(
        "SELECT * FROM jobs WHERE status LIKE 'prepared%' AND prepared_at >= ? ORDER BY (track IS NOT NULL) DESC, (track='graduate') DESC, (visa_signal='offered') DESC, score DESC",
        (since,),
    ).fetchall()
    pending = db.execute("SELECT COUNT(*) FROM jobs WHERE status LIKE 'prepared%'").fetchone()[0]
    lines = [
        f"# jobbot digest {dt.date.today()}",
        f"{len(rows)} new applications prepared, {pending} waiting for your review (`python jobbot.py review`).",
        "",
    ]
    for r in rows:
        tag = (
            " [sponsorship/relocation mentioned]"
            if r["visa_signal"] == "offered"
            else (" [UK licensed sponsor, not confirmed for this role]" if visa_tag(r) else "")
        )
        lines.append(f"- **{r['score']}** {r['title']} @ {r['company']} ({r['location']}){tag}\n  {r['url']}")
    (DATA / "digests").mkdir(exist_ok=True)
    text = "\n".join(lines) + "\n"
    (DATA / "digests" / f"{dt.date.today()}.md").write_text(text, encoding="utf-8")
    (DATA / "latest_digest.md").write_text(text, encoding="utf-8")
    print(text)
