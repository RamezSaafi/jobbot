"""Apply to ONE job from the dashboard: the same steps as `python jobbot.py apply`, with the dashboard's buttons answering instead of the keyboard.

    python webapply.py <job id> <state file>      answers arrive on stdin, one per line

Nothing here decides for you: a form is filled and left for YOU to submit, and an email is only sent after you press the send button for that email.
"""

import json, os, queue, sys, threading
from pathlib import Path

ARGS, sys.argv = sys.argv[1:], [sys.argv[0]]
import applyflow, prefill, store

JOB, STATE = ARGS[0], Path(ARGS[1])
ANSWERS = queue.Queue()
state = {"job": JOB, "seq": 0, "step": "working", "question": "", "email": None, "report": None, "outcome": ""}


def save(step=None, **more):
    state.update(more)
    if step:
        state.update(step=step, seq=state["seq"] + 1)
    tmp = Path(str(STATE) + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    tmp.replace(STATE)


def read_answers():
    for line in sys.stdin:
        ANSWERS.put(line.rstrip("\r\n"))
    os._exit(0)  # the dashboard was closed: stop waiting for it (the browser and your form stay open)


def ask(prompt=""):
    """Stands in for input(): show the question in the dashboard and wait for the button."""
    print(prompt, flush=True)
    if prompt.startswith("[p]refill"):
        return "p"  # you already pressed Apply
    step = (
        "email"
        if "[y] send" in prompt
        else (
            "subject"
            if "New subject" in prompt
            else "submitted" if prompt.startswith("After you have submitted") else "captcha" if "when the form is visible" in prompt else "continue"
        )
    )
    save(step, question=prompt.strip())
    answer = ANSWERS.get()
    save("working", question="")
    return answer


def stop_waiting():
    if ANSWERS.empty():
        return False
    ANSWERS.get()
    return True


def watching(ctx, seconds=180, log=print):
    save("watching")
    try:
        return original_wait(ctx, seconds, log)
    finally:
        save("working")


def summary(report):
    original_summary(report)
    rows = lambda kind: [
        dict(
            label=str(label)[:90],
            text=str(detail[0] if isinstance(detail, tuple) else detail)[:600],
            warning=str(detail[1]) if isinstance(detail, tuple) and len(detail) > 1 and detail[1] else "",
        )
        for k, label, detail in report
        if k == kind
    ]
    save(report=dict(filled=len(rows("filled")), drafts=rows("draft"), flags=rows("flag")))


def built_email(r, subject=None):
    m = original_build(r, subject)
    save(
        email=dict(
            to=str(m["To"]), subject=str(m["Subject"]), body=m.get_body().get_content()[:5000], files=[a.get_filename() for a in m.iter_attachments()]
        )
    )
    return m


original_wait, original_summary, original_build = prefill.wait_for_form, prefill.summarize, applyflow.build_email
applyflow.input = ask  # jobbot's questions come here
applyflow.build_email = built_email
prefill.wait_for_form, prefill.summarize, prefill.enter_pressed = watching, summary, stop_waiting


def main():
    save()
    threading.Thread(target=read_answers, daemon=True).start()
    problem = ""
    try:
        applyflow.cmd_apply(only=JOB)
    except SystemExit as e:
        problem = str(e) if e.code not in (None, 0) else ""
    except Exception as e:
        problem = f"{type(e).__name__}: {str(e)[:200]}"
        print(f"[apply] {problem}")
    r = store.db.execute("SELECT status FROM jobs WHERE id=?", (JOB,)).fetchone()
    status = (r["status"] if r else "") or ""
    outcome = (
        "Marked as applied."
        if status in ("applied", "sent")
        else "Removed from your queue." if status == "rejected" else f"It did not work: {problem}" if problem else "Left in your queue."
    )
    save("finished", outcome=outcome)
    sys.stdout.flush()
    os._exit(0)  # the answer-reading thread would otherwise keep the process alive


if __name__ == "__main__":
    main()
