"""Try the dashboard with made-up data: no model, no account, no internet needed.

    python demo.py            create data-demo/ and open the dashboard
    python demo.py --seed     only create the data

Every company, person, posting and email below is invented. The real rules run on them: scores go through rules.evaluate (the model's answer is
written by hand here), and the CVs and letters are built by the normal `prepare` command when a LaTeX compiler is installed.
"""

import datetime as dt
import json
import os
import sys
from pathlib import Path

os.environ["JOBBOT_EXAMPLE"] = "1"  # the fictional person, and no key or password is ever read
os.environ["JOBBOT_DATA"] = os.environ.get("JOBBOT_DEMO_DATA") or str(Path(__file__).resolve().parent / "data-demo")  # never your own data/ folder

import documents
import duplicates
import followup
import mailactions
import rules
from store import db

NOW = dt.datetime.now()

# key, title, company, place, the model's score, what the posting says
POSTINGS = [
    (
        "d01",
        "Junior Full-Stack Developer",
        "Maple Byte",
        "Berlin, Germany",
        88,
        "You build web apps with React, TypeScript, Django and PostgreSQL in a team of five. We offer visa sponsorship and a relocation package.",
    ),
    (
        "d02",
        "Frontend Developer (Junior)",
        "Lantern Labs",
        "Lyon, France",
        82,
        "You create a responsive dashboard with React, TypeScript, Tailwind and HTML. Entry level, with a mentor.",
    ),
    (
        "d03",
        "Graduate Software Engineer",
        "Northwind Harbour",
        "Stockholm, Sweden",
        84,
        "Our graduate programme: Python, Django, REST API, Docker and PostgreSQL. No experience needed. Visa sponsorship available.",
    ),
    (
        "d04",
        "Junior Backend Developer",
        "Copper Fern",
        "Utrecht, Netherlands",
        79,
        "You write REST APIs with Node.js, NestJS, PostgreSQL, Redis and Docker.",
    ),
    (
        "d05",
        "Junior Mobile Developer",
        "Pocket Orchard",
        "Munich, Germany",
        77,
        "You work on our booking app with React Native, TypeScript and a REST API.",
    ),
    (
        "d06",
        "Développeur Web Junior",
        "Atelier Pixel Bleu",
        "Nantes, France",
        80,
        "Nous recherchons une personne pour notre équipe. Vous développez des applications web avec React, TypeScript, Django et PostgreSQL. Vous travaillez avec les équipes produit dans une ambiance conviviale.",
    ),
    (
        "d07",
        "Junior Web Developer",
        "Baobab Digital",
        "Dakar, Senegal",
        81,
        "You build websites with React, Node.js and PostgreSQL for clients in Dakar.",
    ),
    (
        "d08",
        "Junior Java Developer",
        "Quiet River Software",
        "Vienna, Austria",
        74,
        "You maintain web services in Java, Spring Boot, Angular and SQL.",
    ),
    # the same opening in a second city: duplicates.dedupe_repeats removes one of the two
    (
        "d09",
        "Junior Full-Stack Developer",
        "Maple Byte",
        "Hamburg, Germany",
        85,
        "You build web apps with React, TypeScript, Django and PostgreSQL in a team of five.",
    ),
    # these stop at the rules, whatever the model says
    ("d10", "Software Developer", "Granite Cloud", "Hamburg, Germany", 90, "You bring 5+ years of experience with React, Django and PostgreSQL."),
    ("d11", "Web Developer", "Old Mill Systems", "Leeds, England", 85, "React and Node.js. You must have the right to work in the UK."),
]
# key, title, company, place, days ago
APPLIED = [
    ("a01", "Junior Python Developer", "Silver Pine", "Hamburg, Germany", 3),
    ("a02", "Graduate Developer", "Tidal Works", "Dublin, Ireland", 5),
    ("a03", "Frontend Developer", "Paper Lantern", "Paris, France", 8),
    ("a04", "Junior Software Engineer", "Blue Otter", "Tallinn, Estonia", 9),
    ("a05", "Full-Stack Developer", "Juniper Desk", "Ghent, Belgium", 12),
    ("a06", "Junior Web Developer", "Cinder Studio", "Cologne, Germany", 16),
]
# key, application, days ago, kind, action, to do, days left, subject, summary
REPLIES = [
    (
        "r1",
        "a01",
        0,
        "interview",
        "interview",
        "Choose a time for the first interview",
        4,
        "Your application at Silver Pine",
        "Silver Pine invites you to a 30-minute video call.",
    ),
    (
        "r2",
        "a02",
        1,
        "interview",
        "interview",
        "Do the online coding test",
        2,
        "Next step: coding test",
        "Tidal Works sends a 60-minute coding test.",
    ),
    (
        "r3",
        "a03",
        2,
        "question",
        "reply",
        "Answer: when can you start?",
        None,
        "A question about your application",
        "Paper Lantern asks for your earliest start date.",
    ),
    ("r4", "a04", 4, "rejection", "none", "", None, "Your application", "Blue Otter chose another candidate."),
    ("r5", "a05", 11, "auto_reply", "none", "", None, "We received your application", "Juniper Desk confirms it received your application."),
]


def ago(days, hour=9):
    return (NOW - dt.timedelta(days=days)).replace(hour=hour, minute=12, second=0, microsecond=0).isoformat(timespec="seconds")


def insert(table, **row):
    db.execute(f"INSERT INTO {table}({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values()))


def no_model(*args):
    raise RuntimeError("the demo uses no model")  # letters then start with their standard first sentence


def seed():
    mailactions.setup(db)
    followup.setup(db)
    for table in ("jobs", "spont", "replies", "reply_action", "followup"):
        db.execute(f"DELETE FROM {table}")
    for key, title, company, place, score, text in POSTINGS:
        job = dict(id=key, source="demo", title=title, company=company, location=place, url=f"https://example.com/jobs/{key}", description=text)
        insert("jobs", **job, visa_signal=rules.visa_signal(text), track=rules.track_of(title))
        row = db.execute("SELECT * FROM jobs WHERE id=?", (key,)).fetchone()
        stop = rules.precheck(row)
        answer = {
            "role_family": "web_fullstack",
            "location_ok": True,
            "seniority_ok": True,
            "visa_blocked": False,
            "score": score,
            "reasons": "Junior role, close to the CV.",
        }
        final, why = (0, stop) if stop else rules.evaluate(row, answer)[:2]
        status = "scored" if not stop and rules.pass_bar(row, final) else "rejected"
        db.execute("UPDATE jobs SET status=?, score=?, reasons=? WHERE id=?", (status, final, why, key))
        print(f"[demo] {status:8} {final:3}  {title} @ {company}" + (f"  ({why})" if status == "rejected" else ""))
    for key, title, company, place, days in APPLIED:
        insert(
            "jobs",
            id=key,
            source="demo",
            title=title,
            company=company,
            location=place,
            url=f"https://example.com/jobs/{key}",
            description="",
            status="applied",
            score=80,
            prepared_at=ago(days + 1),
            applied_at=ago(days, 14),
        )
    companies = {a[0]: a[2] for a in APPLIED}
    for key, job, days, category, action, todo, left, subject, summary in REPLIES:
        sender = f"jobs@{companies[job].lower().replace(' ', '-')}.example.com"
        insert(
            "replies",
            id=f"{key}@example.com",
            received=ago(days, 10).replace("T", " ")[:16],
            from_addr=sender,
            from_name=companies[job],
            subject=subject,
            company=companies[job],
            app_kind="job",
            app_key=job,
            category=category,
            summary=summary,
            needs_reply=int(action != "none"),
            checked_at=ago(0),
        )
        deadline = (NOW + dt.timedelta(days=left)).date().isoformat() if left else ""
        insert("reply_action", id=f"{key}@example.com", action=action, todo=todo, deadline=deadline, answered="")
    for company, place, days in (("Amber Kiosk", "Germany", 17), ("Velvet Tram", "Sweden", 21)):
        addr = f"hello@{company.lower().replace(' ', '-')}.example.com"
        insert(
            "spont",
            email=addr,
            company=company,
            domain=addr.split("@")[1],
            country=place,
            status="sent",
            info=json.dumps({"country": place}),
            lang="en",
            sent_at=ago(days),
        )
        insert(
            "followup",
            email=addr,
            company=company,
            role="",
            lang="en",
            local=0,
            subject="Spontaneous application - junior full-stack developer - Sam Example",
            message_id=f"<{days}@example.com>",
            sent_at=ago(days),
            state="due",
            why="",
        )
    db.commit()
    documents.llm_text = duplicates.llm_json = no_model
    documents.cmd_prepare()
    groups, removed = duplicates.dedupe_repeats()
    print(f"[demo] {len(removed)} repeat removed")
    spread = [0, 0, 1, 1, 2, 3, 3, 5]  # so that "added" is not the same day for every job
    for (key,), days in zip(db.execute("SELECT id FROM jobs WHERE status LIKE 'prepared%' ORDER BY id").fetchall(), spread):
        db.execute("UPDATE jobs SET prepared_at=? WHERE id=?", (ago(days, 8), key))
    db.commit()


if __name__ == "__main__":
    seed()
    if "--seed" not in sys.argv:
        if "--port" not in sys.argv:
            sys.argv += ["--port", "8766"]  # not 8765, where your own dashboard may be running
        import webapp

        webapp.main()
