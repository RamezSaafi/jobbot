"""Draft answers to free-text questions in application forms, for you to read and change."""

import hashlib
import json
import re

from documents import cv_for_posting, facts, feedback, grounded, job_lang, visa_note
from llm import llm_text
from store import folder_of

ANSWER_SYS = """You write the candidate's answer to ONE free-text question on a job application form, in first person, in English.
Length: 60-110 words unless the question states a limit; if it states a limit in words or characters, stay clearly under it. Plain ASCII punctuation, no lists, no headings, no greeting or sign-off.
Rules: use ONLY the FACTS. Never say the candidate 'led', 'managed', 'owned' or 'headed' anything: use the verbs the FACTS use (built, migrated, integrated, set up). Mention at most two concrete things (a project, a technology, a degree) and attribute each technology only to the employer/project it is listed under.
Say why the role or programme fits what the candidate has actually done and wants to learn. No metrics, no invented achievements, no clichés or filler adjectives ('passionate', 'dream job', 'scalable', 'robust', 'data-driven', 'cutting-edge').
Do not talk about the company's mission or values; refer only to concrete tasks or technologies named in the JOB text. Describe each project in the plain words the FACTS use. Follow VISA CONTEXT exactly for any relocation or visa wording. Output only the answer text."""
TECH_Q = re.compile(
    r"professional experience (?:developing|in|with|building|working)|years? of (?:professional |commercial |hands-on )?experience|how many years|experience (?:do you have )?(?:with|in|using)|hands-on experience|level of (?:hands-on )?experience|have you (?:used|worked|built|deployed|designed)|which .{0,40}(?:have you used|do you use|did you use)|example of .{0,60}(?:designed|implemented|built|integrated)|describe your (?:hands-on )?experience|proficien|according to you|what does .{0,60} mean|how (?:have|do|would) you (?:worked|work|assess|ensure|achieve|handle|approach)|how have you worked|your experience (?:working|with|in)|experience working",
    re.I,
)
TECH_SYS = """You write the candidate's answer to ONE technical-experience question on a job application, in first person, in English, 40-100 words, plain ASCII, no lists.
Use ONLY the FACTS (employers, dates, stacks, bullets). Be honest about the level: the candidate is a junior, and the FACTS give the real length of each job or internship. If the FACTS do not show a technology or practice,
say plainly that the candidate has limited or no professional experience with it and name the closest thing they HAVE done. Never invent tools, metrics, team sizes, outcomes, responsibilities or years.
For a 'years' question give the real duration from the dates (for example about 6 months of professional use during an internship). Do not mention relocation, visas or work authorization. Never claim code reviews, pull requests, feature branches, CI/CD, unit or integration testing, error handling, monitoring, query optimization, indexing, caching, scalability or uptime unless the FACTS say so. Prefer saying plainly what the candidate has not done. Output only the answer."""
DRAFT_SKIP = re.compile(
    r"something new you learned|new you learned|learned recently|recently learned|what did you learn|role models?|leadership|leader you|who inspires|who inspired|inspire you|hero|mentor you|samtliga kraven|uppfyller|motivera|motivate how you (?:meet|fulfil)|how you (?:meet|fulfil|match) (?:all )?(?:the )?requirements|anything else|additional information|additional comments|optional|other role|another role|list below|^\s*\*?\s*(?:your )?cover letter\s*\*?$|salary|compensation|linkedin|website|portfolio|referr",
    re.I,
)  # a box that is only 'Cover letter' gets the letter text (prefill), not a drafted answer


def draft_answer(r, question):
    """Draft for a 'why us / tell us about' question -> (text, warning). The text is always filled in when the model produced one; if the fact-check
    still found claims it could not confirm, they come back as the warning so you can fix them. ('', '') for questions that are not drafted. Cached per job + question.
    """
    if DRAFT_SKIP.search(question):
        return "", ""
    f = folder_of(r) if r["folder"] else None
    cache = (f / "answers_draft.json") if f and f.exists() else None
    key = hashlib.sha1(question.encode()).hexdigest()[:10]
    store = {}
    if cache and cache.exists():
        try:
            store = json.loads(cache.read_text(encoding="utf-8"))
        except Exception:
            store = {}
        if key in store:
            return store[key]["text"], store[key]["warn"]
    if re.match(r"^\s*\*?\s*(?:professional |profile |career |personal )?(?:summary|about (?:you|yourself|me)|bio)\b", question, re.I):
        # a profile-summary box (Workable 'Summary'): the same grounded 2-3 sentence summary as on the tailored CV, not a Q&A answer
        text, bad = cv_for_posting(r, job_lang(r))[0]["summary"], []
        text, warn = re.sub(r"\s*\n\s*", " ", text).strip(), "; ".join(str(x) for x in bad)
        if cache:
            store[key] = {"text": text, "warn": warn}
            cache.write_text(json.dumps(store, ensure_ascii=False, indent=1), encoding="utf-8")
        return text, warn
    if TECH_Q.search(question):
        # Technical-experience questions get an honest junior-level DRAFT (TECH_SYS: only what the FACTS show, plainly says "limited / no experience" otherwise).
        # The earlier model invented tools and responsibilities, so the fact-check warning is kept and the answer is shown in blue/orange for you to read and edit.
        job = f"JOB: {r['title']} at {r['company']} ({r['location']})\n{(r['description'] or '')[:3000]}"
        text, bad = grounded(lambda bad: llm_text(TECH_SYS, f"FACTS:\n{facts()}\n\n{job}\n\nQUESTION: {question[:600]}" + feedback(bad)))
        text, warn = re.sub(r"\s*\n\s*", " ", text).strip(), "; ".join(str(x) for x in bad)
        if cache:
            store[key] = {"text": text, "warn": warn}
            cache.write_text(json.dumps(store, ensure_ascii=False, indent=1), encoding="utf-8")
        return text, warn
    limit = re.search(r"(\d{2,4})\s*(words|characters|chars)", question, re.I)
    job = f"JOB: {r['title']} at {r['company']} ({r['location']})\n{(r['description'] or '')[:4000]}"
    q = f"QUESTION: {question[:600]}" + (f"\nLIMIT STATED IN THE QUESTION: {limit.group(0)}" if limit else "")
    if re.search(r"one line|one sentence|single sentence|elevator|one-liner", question, re.I):
        q += "\nLENGTH: exactly ONE sentence of at most 25 words (ignore the usual 60-110 word length)."
    # the relocation / visa sentence only belongs in answers about the move or about why this company; 'achievement you are proud of' etc. must not get it
    visa_ctx = (
        visa_note(r)
        if re.search(r"relocat|move to|location|\bwhy\b|join|attract|motivat|interest|looking for", question, re.I)
        else "Do not mention relocation, visas or work authorization in this answer."
    )
    text, bad = grounded(lambda bad: llm_text(ANSWER_SYS, f"FACTS:\n{facts()}\n\n{job}\n\n{q}\n\nVISA CONTEXT: {visa_ctx}" + feedback(bad)))
    text = re.sub(r"\s*\n\s*", " ", text).strip()
    text = re.sub(
        r"\b(?:scalable|robust|data-driven|cutting-edge|passionate|state-of-the-art)\s+", "", text, flags=re.I
    )  # filler the model keeps adding
    warn = "; ".join(str(x) for x in bad)
    if re.search(r"one line|one sentence|single sentence|elevator|one-liner", question, re.I):  # 'in just one line': keep the first sentence only
        text = (re.split(r"(?<=[.!?])\s+", text)[0]).strip()
    sent_cap = re.search(
        r"(?:max(?:imum)?|up to|no more than|at most|in|within)\s*(\d)\s*(?:short\s*)?sentences?|(\d)\s*sentences?\s*(?:max|or less|maximum)",
        question,
        re.I,
    )
    if sent_cap:  # 'please be succinct (max 3 sentences)': keep that many
        k = int(next(g for g in sent_cap.groups() if g))
        text = " ".join(re.split(r"(?<=[.!?])\s+", text)[:k]).strip()
    if limit:  # keep the answer inside the box's stated limit (whole sentences first, then words)
        n = int(limit.group(1))
        unit = "words" if limit.group(2).lower().startswith("word") else "chars"
        size = (lambda t: len(t.split())) if unit == "words" else len
        if size(text) > n:
            out = ""
            for sent in re.split(r"(?<=[.!?])\s+", text):
                cand = (out + " " + sent).strip()
                if size(cand) <= n:
                    out = cand
                else:
                    break
            if not out:
                for w in text.split():
                    cand = (out + " " + w).strip()
                    if size(cand) <= n - 1:
                        out = cand
                    else:
                        break
                out = out.rstrip(",;:") + ("" if unit == "words" else ".")
            text = out
            warn = (warn + "; " if warn else "") + f"shortened to fit the {limit.group(0)} limit, read it again"
    if cache:
        store[key] = {"text": text, "warn": warn}
        cache.write_text(json.dumps(store, ensure_ascii=False, indent=1), encoding="utf-8")
    return text, warn
