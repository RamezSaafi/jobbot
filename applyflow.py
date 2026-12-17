"""The apply command: opens each form, fills the standard answers, and waits. You press Submit yourself."""

import datetime as dt
import json
import os
import subprocess
import sys
import webbrowser

import cvmatch
from documents import cv_for_posting, job_lang
from drafts import draft_answer
from duplicates import dedupe_repeats
from llm import ensure_ollama
from mailer import build_email, gmail_password, is_email_apply, sent_today, smtp_send
from places import remote_label, remote_scope
from postings import cmd_check
from review import close_job_folders, open_job_folder, sen_label
from rules import seniority_check, visa_tag
from settings import CFG, CV_NAME, DATA, LETTER_NAME
from store import db, folder_of, set_status

MANUAL_SOURCES = (
    "duunitori",
    "nofluffjobs",
    "reed",
    "jooble",
)  # these sites block automated browsers (Cloudflare / CloudFront): you apply in your own browser


def is_manual_apply(r):
    return (r["source"] or "").split(":")[0] in MANUAL_SOURCES or "linkedin.com" in (r["url"] or "").lower()


def manual_apply(r, f):
    """The posting's site blocks automation: open your files and the posting in YOUR browser; you fill the form and press Submit yourself."""
    webbrowser.open(r["url"])  # the job folder is opened (and the others closed) by cmd_apply
    print(
        f"  This site blocks automated browsers, so it cannot be prefilled. I opened the posting in your browser and the folder with {CV_NAME}.pdf and {LETTER_NAME}.pdf.\n"
        f"  Apply there (the cover letter text is in letter.txt), then press d here."
    )


def email_apply(r, f):
    """Ads that say 'send your CV to <address>' have no web form. Show the email; on your 'y' send it through Gmail (CV + cover letter attached).
    Without a saved Gmail App Password it falls back to a Gmail compose window. Returns True if the email was sent."""
    from urllib.parse import quote

    to, pw = r["contact_email"], gmail_password()
    m = build_email(r)
    atts = [a.get_filename() for a in m.iter_attachments()]
    body = m.get_body().get_content()
    print(
        f"\n  This ad says to apply BY EMAIL (no web form).\n  To:       {to}\n  Subject:  {m['Subject']}\n  Attached: {', '.join(atts) or 'NOTHING (CV missing!)'}\n  ----\n{body.strip()}\n  ----"
    )
    (f / "email.txt").write_text(f"To: {to}\nSubject: {m['Subject']}\nAttach: {', '.join(atts)}\n\n{body}", encoding="utf-8")
    if pw and atts:
        if sent_today() >= CFG["email"]["daily_send_limit"]:
            print("  Daily send limit reached: not sending today.")
        else:
            while True:
                a = input("  [y] send this email now   [e]dit the subject   [m]anual (open Gmail instead)   [n]ot now > ").strip().lower()
                if a == "e":
                    sub = input("  New subject > ").strip()
                    if sub:
                        m = build_email(r, sub)
                        print(f"  Subject: {m['Subject']}")
                elif a == "y":
                    try:
                        smtp_send(m, pw)
                    except Exception as e:
                        print(f"  SEND FAILED: {e}\n  Nothing was sent. Run `python jobbot.py gmail` to check the app password, or use [m]anual.")
                        continue
                    (f / "sent_email.txt").write_text(
                        f"Sent {dt.datetime.now().isoformat(timespec='seconds')}\n" + (f / "email.txt").read_text(encoding="utf-8"), encoding="utf-8"
                    )
                    set_status(r["id"], "applied", sent_at=dt.datetime.now().isoformat())
                    print(f"  SENT to {to}. Marked as applied.")
                    return True
                elif a == "m":
                    break
                elif a == "n":
                    return False
    elif not pw:
        print("  (No Gmail App Password saved, so the tool cannot send. Run `python jobbot.py gmail` once to enable automatic sending.)")
    try:
        subprocess.run(["clip"], input=body.encode("ascii", "replace"), check=True)
    except Exception:
        pass
    webbrowser.open(f"https://mail.google.com/mail/?view=cm&fs=1&to={quote(to)}&su={quote(m['Subject'])}")
    print("  Gmail compose opened; the email text is copied (paste it into the body), attach the PDFs from the folder, and press Send yourself.")
    return False


def cmd_apply(only=None):
    """Prefill mode: open each prepared application in a browser, fill what answers.yaml covers, highlight the rest. YOU read it and click Submit."""
    import prefill
    from playwright.sync_api import sync_playwright

    if only:  # one job you picked in the dashboard
        rows = db.execute("SELECT * FROM jobs WHERE id=? AND status LIKE 'prepared%'", (only,)).fetchall()
    else:
        try:
            cmd_check(budget=90)  # at most 90 s, with progress; Ctrl+C skips it
        except KeyboardInterrupt:
            print("\n[apply] check skipped (Ctrl+C)")
        g, gone = dedupe_repeats()
        print(f"[apply] {len(gone)} repeated posting(s) hidden (same employer and title as one already in the list)") if gone else None
        rows = db.execute(
            "SELECT * FROM jobs WHERE status LIKE 'prepared%' ORDER BY (source='manual') DESC, (track IS NOT NULL) DESC, (track='graduate') DESC, (visa_signal='offered') DESC, score DESC"
        ).fetchall()
        rows = [r for r in rows if r["source"] == "manual" or seniority_check(r["title"], r["description"])[0] != "too_senior"]
        skip = set((CFG.get("apply") or {}).get("skip_sources") or [])
        if skip:
            n = len(rows)
            rows = [r for r in rows if (r["source"] or "").split(":")[0] not in skip]
            if n != len(rows):
                print(f"[apply] left out {n - len(rows)} job(s) from {', '.join(sorted(skip))} (config apply.skip_sources)")
    if not rows:
        print("Nothing to apply to.")
        return
    print(f"{len(rows)} application(s) ready. A browser window will open; nothing is ever submitted for you.")
    visa_txt = {"offered": "sponsorship/relocation mentioned", "blocked": "REQUIRES EXISTING WORK AUTHORIZATION"}
    drafter = None  # drafts for 'why us / tell us about' questions need the local model
    if not os.environ.get("NO_DRAFTS"):
        try:
            ensure_ollama()
            drafter = draft_answer
        except SystemExit:
            print("[apply] local model not available: 'why' questions will stay empty for you to write.")
    with sync_playwright() as p:
        # Your REAL browser, started the normal way (no automation flags at all) and only ATTACHED to over the debugging port. A browser launched by Playwright itself looks
        # automated to bot detection (Workable's submit hangs even when a human clicks it); a normal Opera/Chrome does not. config.yaml: apply.browser = opera | chrome | edge,
        # apply.real_profile = true uses your everyday profile (logins, history) instead of the tool's own; then Opera/Chrome must be closed first.
        # You still check every field, press Submit and solve any captcha yourself.
        PORT = 9333
        acfg = CFG.get("apply") or {}
        LOCAL, PROGS, PROGS86 = (os.environ.get(k, "") for k in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)"))
        BROWSERS = {
            "opera": (
                [
                    os.path.join(LOCAL, r"Programs\Opera GX\opera.exe"),
                    os.path.join(LOCAL, r"Programs\Opera\opera.exe"),
                    os.path.join(PROGS, r"Opera GX\opera.exe"),
                ],
                os.path.join(os.environ.get("APPDATA", ""), r"Opera Software\Opera GX Stable"),
                "opera.exe",
            ),
            "chrome": (
                [
                    os.path.join(PROGS, r"Google\Chrome\Application\chrome.exe"),
                    os.path.join(PROGS86, r"Google\Chrome\Application\chrome.exe"),
                    os.path.join(LOCAL, r"Google\Chrome\Application\chrome.exe"),
                ],
                os.path.join(LOCAL, r"Google\Chrome\User Data"),
                "chrome.exe",
            ),
            "edge": (
                [os.path.join(PROGS86, r"Microsoft\Edge\Application\msedge.exe"), os.path.join(PROGS, r"Microsoft\Edge\Application\msedge.exe")],
                os.path.join(LOCAL, r"Microsoft\Edge\User Data"),
                "msedge.exe",
            ),
        }

        def port_up():
            import urllib.request

            try:
                urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/version", timeout=1)
                return True
            except Exception:
                return False

        def running(image):
            out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {image}", "/NH"], capture_output=True, text=True).stdout
            return image.lower() in out.lower()

        def start_browser():
            import time

            if not port_up():
                order = [acfg.get("browser", "opera")] + [b for b in ("opera", "chrome", "edge") if b != acfg.get("browser", "opera")]
                started = None
                for name in order:
                    paths, default_profile, image = BROWSERS[name]
                    exe = next((x for x in paths if os.path.exists(x)), None)
                    if not exe:
                        continue
                    profile = default_profile if acfg.get("real_profile") else str(DATA / f"browser_profile_{name}")
                    if acfg.get("real_profile") and running(image):  # an already-running browser would swallow the debugging flag
                        input(f"  Close {name.title()} completely (every window, also in the tray), then press Enter > ")
                        time.sleep(2)
                    subprocess.Popen(
                        [
                            exe,
                            f"--remote-debugging-port={PORT}",
                            f"--user-data-dir={profile}",
                            "--no-first-run",
                            "--no-default-browser-check",
                            "--start-maximized",
                        ],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    for _ in range(60):  # up to 30 s for the browser to open
                        if port_up():
                            break
                        time.sleep(0.5)
                    if port_up():
                        started = name
                        break
                if not started:
                    print("[apply] no browser could be started with a debugging port")
                    return None
                print(f"[apply] browser: {started} (normal window, attached{', your everyday profile' if acfg.get('real_profile') else ''})")
            try:
                return p.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}").contexts[0]
            except Exception as e:
                print(f"[apply] could not attach to the browser: {str(e)[:100]}")
                return None

        def page_ids():
            import urllib.request

            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json", timeout=3) as x:
                    return {t["id"] for t in json.loads(x.read()) if t.get("type") == "page"}
            except Exception:
                return set()

        def close_tab(tid):
            import urllib.request

            try:
                urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/close/{tid}", timeout=3).read()
            except Exception:
                pass

        def disconnect(c):
            """Detach the automation. While YOU press Submit the page sits in a plain browser with no debugger attached: invisible bot checks (Workable's submit hangs)
            can see an attached debugger. The filled page stays exactly as it is."""
            try:
                c.browser.close()
            except Exception:
                pass

        ctx = None
        if not (only and (is_email_apply(rows[0]) or is_manual_apply(rows[0]))):  # one email or by-hand job needs no automated browser
            ctx = start_browser()  # open the browser now so problems show up early; it is re-attached for every job
            if ctx is None:
                sys.exit("No browser could be started.")
            disconnect(ctx)
            ctx = None
        for r in rows:
            print(f"\n{'=' * 70}\n[{r['score']}] {r['title'].strip()} @ {r['company']} - {r['location']}")
            print(
                f"Visa: {visa_tag(r) or visa_txt.get(r['visa_signal'], 'not mentioned')} | Experience asked: {sen_label(r)}\nCV match: {cvmatch.label(cvmatch.analyse(r['title'], r['description']))}\n{r['url']}"
            )
            if remote_scope(r):
                print(f"Remote: {remote_label(r)}")
            while True:
                a = input("[p]refill this job   [s]kip for now   [r]eject   [q]uit > ").strip().lower()
                if a in ("p", "s", "r", "q"):
                    break
            if a == "q":
                break
            if a == "r":
                set_status(r["id"], "rejected")
                continue
            if a == "s":
                continue
            f = folder_of(r)
            r = dict(r)
            r["_headline"] = cv_for_posting(r, job_lang(r))[0]["headline"]  # forms that ask for a headline get this posting's CV headline
            open_job_folder(f)  # this job's folder opens, every other job folder closes
            letter_pdf = f / f"{LETTER_NAME}.pdf"
            paths = {"cv": f / f"{CV_NAME}.pdf", "letter": letter_pdf if letter_pdf.exists() else f / "letter.txt"}
            used_browser, ids_before = False, set()
            if is_email_apply(r):
                if email_apply(r, f):
                    continue  # sent: already marked as applied
            elif is_manual_apply(r):
                manual_apply(r, f)
            else:
                used_browser = True
                if ctx is None:
                    ctx = start_browser()  # re-attach (also starts the browser again if you closed its window)
                if ctx is None:
                    print("  Could not start the browser.")
                    break
                try:
                    ids_before = page_ids()  # tabs that existed before this job; the ones opened for it are closed afterwards
                    page = ctx.new_page()
                except Exception:
                    print("  [apply] the browser was closed, starting it again ...")
                    ctx = start_browser()
                    if ctx is None:
                        print("  Could not restart the browser.")
                        break
                    ids_before = page_ids()
                    page = ctx.new_page()
                try:
                    page = prefill.open_form(page, prefill.application_url(r))  # may be a NEW tab if the apply link opened one
                    prefill.summarize(prefill.prefill(page, r, paths, drafter))
                except Exception as e:
                    try:
                        walled = prefill.challenge_present(ctx)
                    except Exception:
                        walled = False
                    if walled:
                        # DataDome / Cloudflare / PerimeterX wall: only a person can pass it, and it must see a plain browser, so the automation lets go first
                        print(
                            "  This site shows a bot-security check (captcha). I am NOT touching it: I disconnect so the check sees a normal browser."
                        )
                        print("  Solve it in the browser window yourself and wait until you can SEE the application form.")
                        disconnect(ctx)
                        ctx = None
                        input("  Press Enter here when the form is visible > ")
                        ctx = start_browser()
                        try:
                            found = prefill.wait_for_form(ctx, 30) if ctx else None
                            if found:
                                prefill.summarize(prefill.prefill(found, r, paths, drafter))
                            else:
                                print(f"  I still see no form. Apply by hand; the files are in {f}")
                        except Exception as e2:
                            print(f"  Could not prefill ({str(e2)[:80]}). Apply by hand; the files are in {f}")
                    else:
                        print(
                            f"  I could not reach the form by myself ({str(e)[:70]}). Click through to the application yourself in the browser (an Apply button, a login ...):"
                        )
                        print("  I keep watching every tab and fill the form as soon as it appears (up to 3 minutes).")
                        print("  If you applied by hand, or want to stop waiting: press Enter here.")
                        try:
                            found = prefill.wait_for_form(ctx, 180)
                            if found:
                                prefill.summarize(prefill.prefill(found, r, paths, drafter))
                            else:
                                print(f"  Not waiting any more. If you applied, choose [d]one below; the files are in {f}")
                        except Exception as e2:
                            print(f"  Could not prefill ({str(e2)[:80]}). Apply by hand; the files are in {f}")
                if ctx is not None:
                    disconnect(ctx)
                ctx = None
                print("  (automation detached: the form is now an ordinary tab. Check it, then press Submit yourself.)")
            print(f"  Files: {f}")
            while True:
                b = input("After you have submitted:  [d]one, I applied   [s]kip (leave in queue)   [r]eject   [q]uit > ").strip().lower()
                if b in ("d", "s", "r", "q"):
                    break
            if b == "d":
                set_status(r["id"], "applied")
                print("  -> marked as applied")
            elif b == "r":
                set_status(r["id"], "rejected")
            if used_browser and ids_before:
                for tid in page_ids() - ids_before:
                    close_tab(tid)
            if b == "q":
                break
        if ctx is not None:
            disconnect(ctx)
        close_job_folders()
