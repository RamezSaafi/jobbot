"""jobbot - local job pipeline: fetch -> score -> prepare (tailored CV + letter) -> review -> send.

Usage:
  python jobbot.py letters    create cover-letter PDFs for existing applications
  python jobbot.py apply      PREFILL mode: opens each application in a browser, fills it, you click Submit
  python jobbot.py add        add a job you found yourself (LinkedIn etc.): paste it, get CV + letter
  python jobbot.py fetch      collect postings into the DB
  python jobbot.py score      score new postings with the local LLM
  python jobbot.py prepare    tailor CV (PDF) + cover letter for jobs above min_score
  python jobbot.py review     approve/reject prepared applications one by one
  python jobbot.py send       email approved applications that have a contact email
  python jobbot.py list       show pipeline status
  python jobbot.py rescore    re-judge waiting applications under the current rules
  python jobbot.py check      drop prepared postings that are no longer open
  python jobbot.py run        fetch + score + prepare
"""

import argparse
import datetime as dt
import json
import os

import cvmatch
from applyflow import cmd_apply
from documents import cmd_french, cmd_letters, cmd_prepare, cmd_redo
from duplicates import dedupe_repeats
from fetchers import cmd_fetch
from llm import ensure_ollama
from mailer import cmd_gmail, cmd_send, gmail_password
from postings import cmd_add, cmd_check
from review import cmd_list, cmd_review, write_digest
from scoring import cmd_rescore, cmd_score, cmd_stretch
from settings import CFG, DATA, LOGS, PROFILE
from store import db, folder_of


def cmd_outreach():
    """Build outreach.html: per company, who to contact on LinkedIn (search links, nothing scraped) and message drafts. Nothing is sent."""
    import outreach

    rows = db.execute(
        "SELECT * FROM jobs WHERE status IN ('prepared','prepared_nopdf','applied') ORDER BY (status='applied') ASC, (track IS NOT NULL) DESC, (track='graduate') DESC, (visa_signal='offered') DESC, score DESC"
    ).fetchall()
    jobs = outreach.build(rows, folder_of, PROFILE, cvmatch)
    outreach.write_html(jobs, DATA / "outreach.html")
    print(f"[outreach] {len(jobs)} companies -> {DATA / 'outreach.html'}")


def cmd_mail():
    """Read-only inbox check: who replied (interview / interested / refused / question), who bounced. Updates latest_replies.md and the applications page."""
    import mailcheck, report

    try:
        ensure_ollama()
    except SystemExit:
        print("[mail] local model not available: replies cannot be classified now")
    mailcheck.run(db, CFG, gmail_password, DATA)
    report.build(db)
    try:
        import followup

        followup.scan()  # read-only: who has not answered for 2 weeks (nothing is sent from here)
    except (Exception, SystemExit) as e:
        print(f"[followup] check failed: {e}")


def cmd_applications():
    """Build applications.html (+ applications.csv): every application in one searchable page, and open it."""
    import report

    n, counts = report.build(db)
    print(f"[applications] {n} applications ({counts}) -> {DATA / 'applications.html'}")
    try:
        os.startfile(DATA / "applications.html")
    except Exception:
        pass


def run_state(step, started):
    """Tells the dashboard what `run` is doing right now (empty step = finished)."""
    try:
        (LOGS / "run_state.json").write_text(
            json.dumps({"step": step, "pid": os.getpid(), "started": started, "updated": dt.datetime.now().isoformat(timespec="seconds")}),
            encoding="utf-8",
        )
    except OSError:
        pass


def cmd_run():
    since = dt.datetime.now().isoformat(timespec="seconds")
    run_state("mail", since)
    ensure_ollama()
    try:
        cmd_mail()  # first: replies and bounces, so they are known even if scoring takes hours
    except Exception as e:
        print(f"[mail] failed: {e}")
    run_state("fetch", since)
    cmd_fetch()
    run_state("check", since)
    cmd_check()
    run_state("score", since)
    cmd_score()
    run_state("prepare", since)
    cmd_prepare()
    dedupe_repeats()
    run_state("report", since)
    try:
        cmd_outreach()
    except Exception as e:
        print(f"[outreach] failed: {e}")
    try:
        import report

        report.build(db)
    except Exception as e:
        print(f"[applications] failed: {e}")
    write_digest(since)
    run_state("", since)


COMMANDS = {
    "run": cmd_run,
    "fetch": cmd_fetch,
    "check": cmd_check,
    "score": cmd_score,
    "prepare": cmd_prepare,
    "apply": cmd_apply,
    "review": cmd_review,
    "send": cmd_send,
    "add": cmd_add,
    "list": cmd_list,
    "mail": cmd_mail,
    "gmail": cmd_gmail,
    "applications": cmd_applications,
    "outreach": cmd_outreach,
    "rescore": cmd_rescore,
    "stretch": cmd_stretch,
    "letters": cmd_letters,
    "french": cmd_french,
    "redo": cmd_redo,
}

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Local job application pipeline")
    ap.add_argument("cmd", choices=COMMANDS)
    COMMANDS[ap.parse_args().cmd]()
