"""Tailored CV and cover letter: picks bullets and skills for a posting, writes the LaTeX, makes the PDF."""

import datetime as dt
import os
import re
import shutil
import subprocess

import cvcompose
import letterpdf
from duplicates import AGGREGATOR, clean_title, known_employer
from llm import ensure_ollama, llm_json, llm_text
from places import remote_scope
from rules import looks_french
from settings import CV_NAME, HOME, LETTER_NAME, OUT, PROFILE, PROFILE_FR
from store import db, folder_of, set_status

TAILOR_SYS = """You tailor a CV for one job using ONLY the candidate data given. Never invent skills, employers, dates or achievements.
Return JSON:
{"headline":"short title matching the job, e.g. 'Full-Stack Developer'",
 "summary":"2-3 sentences, English, grounded in the candidate data, emphasizing what this job needs",
 "experience":[{"id":"<experience id>","bullets":["<bullet id>", ...]}],   // include every experience, most relevant first; keep 2-4 bullets for relevant ones, 1-2 for others
 "skills":{"<category>":["<skill>", ...]}}                                 // reorder, put job-relevant skills first; only skills from the candidate list"""


def job_lang(r):
    """'fr' when the POSTING is written in French (then the CV and letter are made in French), else 'en'."""
    return "fr" if PROFILE_FR and looks_french((r["title"] or "") + " " + (r["title"] or "") + " " + (r["description"] or "")) else "en"


def french_letter(folder):
    try:
        return bool(re.match(r"\s*(madame|monsieur|messieurs|bonjour|chère|cher)\b", (folder / "letter.txt").read_text(encoding="utf-8"), re.I))
    except Exception:
        return False


def profile_view(lang="en"):
    """The profile in the requested language (same facts, same ids)."""
    if lang != "fr" or not PROFILE_FR:
        return PROFILE
    F = PROFILE_FR
    exps = []
    for e in PROFILE["experience"]:
        fe = F["experience"][e["id"]]
        exps.append(
            {
                **e,
                "title": fe["title"],
                "org": fe["org"],
                "dates": fe["dates"],
                "blurb": fe["blurb"],
                "bullets": [{"id": b["id"], "text": fe["bullets"].get(b["id"], b["text"])} for b in e["bullets"]],
            }
        )
    return {
        **PROFILE,
        "headline": F["headline"],
        "location": F["location"],
        "base_summary": F["base_summary"],
        "work_authorization": F["work_authorization"],
        "relocation": F["relocation"],
        "languages": F["languages"],
        "certifications": F["certifications"],
        "experience": exps,
        "education": F["education"],
        "skills": {F["skill_categories"].get(k, k): v for k, v in PROFILE["skills"].items()},
    }


def cmd_french():
    """Re-make the CV and letter IN FRENCH for waiting applications whose posting is in French (anything already sent or applied is not touched)."""
    n = 0
    for r in db.execute("SELECT * FROM jobs WHERE status IN ('prepared','prepared_nopdf')").fetchall():
        if job_lang(r) != "fr" or (r["folder"] and french_letter(OUT / r["folder"])):
            continue
        set_status(r["id"], "scored")
        n += 1
    print(f"[french] {n} waiting application(s) reset to be re-made in French")
    ensure_ollama()
    cmd_prepare()


def facts(lang="en"):
    p = profile_view(lang)
    lines = [f"Summary: {p['base_summary'].strip()}", "Skills: " + "; ".join(f"{k}: {', '.join(v)}" for k, v in p["skills"].items())]
    for e in p["experience"]:
        lines.append(
            f"EXPERIENCE [{e['title']} at {e['org']}, {e['dates']}] {e['blurb']} Stack used: {e['stack']}. Work: "
            + " ".join(b["text"] + "." for b in e["bullets"])
        )
    lines += [f"EDUCATION: {d['degree']}, {d['school']}, {d['dates']}" for d in p["education"]]
    lines.append(f"Relocation: {p['relocation']}")
    lines.append(f"Work authorization: {p['work_authorization'].strip()}")
    lines.append("Languages: " + ", ".join(f"{k} {v}" for k, v in p["languages"].items()))
    return "\n".join(lines)


VERIFY_SYS = """You fact-check text written about a candidate against FACTS. Return JSON {"unsupported":["short quote of each unsupported claim", ...]}.
Flag: technologies attributed to the wrong employer or project; project descriptions that differ from the facts (e.g. calling a logistics app 'data-driven'); invented achievements, metrics,
responsibilities, years of experience or skills. Do not flag statements about the job or company, or plain enthusiasm. Return an empty list if everything is supported."""
SUMMARY_SYS = """Write a 2-3 sentence CV summary in English for this candidate, tailored to the job. Use ONLY the FACTS: attribute each technology only to the project it is listed under,
describe projects exactly as in the facts, no metrics, no filler adjectives ('proven', 'passionate'). Open with a role-specific line that reflects THIS job (for example 'Full-stack developer with Angular and Django experience'), NOT a generic 'graduate from ...' opener; mention at most 3 technologies, choosing from MATCHED SKILLS when given. Keep 'Available for full-time opportunities'. Output only the summary."""


def visa_note(r):
    if cvcompose.home_city(r["location"]):
        return "The job is near the candidate's home.  Do not mention relocation, visas or work authorization."
    if remote_scope(r) in ("worldwide", "unspecified"):
        return (
            f"This is a REMOTE role. Include one short sentence saying the candidate is based in {HOME['country']} ({HOME['timezone']}), can work fully remotely, "
            "and is also open to relocating. Do not say that a visa is needed for a remote role."
        )
    if r["visa_signal"] == "offered":
        return "The posting mentions visa/relocation support. Include one sentence saying the candidate is willing to relocate and would need work-permit sponsorship."
    return "Include one short sentence saying the candidate is willing to relocate. Do not mention visas."


def feedback(bad):
    return f"\n\nThe previous draft contained unsupported claims. Remove or correct them: {bad}" if bad else ""


def grounded(gen, lang="en"):
    text = gen([])
    bad = llm_json(VERIFY_SYS, f"FACTS:\n{facts(lang)}\n\nTEXT (may be in French, like the facts):\n{text}").get("unsupported") or []
    if bad:
        text = gen(bad)
        bad = llm_json(VERIFY_SYS, f"FACTS:\n{facts(lang)}\n\nTEXT (may be in French, like the facts):\n{text}").get("unsupported") or []
    return text, bad


# fmt: off
SKILL_RE = {"React.js": r"react(?:\.?js)?(?!\s*native)", "Next.js": r"next\.?js", "Node.js": r"node(?:\.?js)?\b", "Express.js": r"express\.?js|express (?:framework|server|api)",
    "Tailwind CSS": r"tailwind", "HTML5": r"\bhtml5?\b", "CSS3": r"\bcss3?\b", "Spring Boot": r"spring\s*boot|spring\s+(?:framework|mvc|cloud|security|data)|\bjava\b.{0,40}\bspring\b|\bspring\b.{0,40}\bjava\b",
    "PostgreSQL": r"postgres", "C/C++": r"c\+\+|\bc\s*/\s*c\+\+|\bc programming|\bc language|\bembedded c\b", "Authentik (SSO)": r"authentik|\bsso\b",
    "Cytoscape.js": r"cytoscape", "ROS2": r"\bros2?\b", "Oracle SQL": r"oracle|\bsql\b", "MongoDB": r"mongo", "Nx": r"\bnx\b", "NestJS": r"nest\.?js",
    "Socket.io": r"socket\.io|websockets?", "Java": r"\bjava\b", "Git": r"\bgit\b|github|gitlab", "Flutter": r"flutter|\bdart\b",
    "React Native": r"react[\s-]native", "Angular": r"angular", "JWT": r"\bjwt\b|oauth", "RBAC": r"\brbac\b|role[- ]based", "i18n": r"i18n|internationali[sz]ation",
    "MQTT": r"\bmqtt\b", "EMQX": r"emqx", "Supabase": r"supabase", "Redis": r"\bredis\b", "Nginx": r"nginx", "Docker": r"docker", "Django": r"django",
    "Python": r"python", "TypeScript": r"typescript", "JavaScript": r"javascript|ecmascript", "PHP": r"\bphp\b", "Symfony": r"symfony",
    "Prisma": r"prisma", "Celery": r"celery", "Bootstrap": r"bootstrap"}
# fmt: on
THEMES = [
    (r"real[- ]?time|temps réel|websocket|mqtt|streaming", r"real[- ]?time|websocket|mqtt|gps"),
    (r"auth|jwt|rbac|sso|oauth|security|sécurit|permission", r"auth|jwt|rbac|sso"),
    (r"deploy|déploi|nginx|docker|ci/cd|devops|infrastructure", r"deploy|nginx|docker|production"),
    (r"test|qualité|quality|qa\b", r"test"),
    (r"responsive|\bui\b|\bux\b|front|interface|angular|react|vue", r"responsive|angular|front|dashboard|interface|i18n|cytoscape|visuali"),
    (r"\bapi\b|rest|database|base de données|sql|backend|back-end|server|microservice", r"api|database|backend|jwt|rbac|email|upload|document"),
    (r"architect|scalab|modular|clean code|refactor|maintain", r"architect|modular|scalab|clean code|refactor"),
    (r"mobile|android|\bios\b", r"mobile|app"),
    (r"robot|iot|embedded|embarqu", r"robot|ros2|mqtt"),
]


def skill_hit(skill, low):
    """Does the (lower-cased) posting mention this skill of yours?"""
    return bool(re.search(SKILL_RE.get(skill) or re.escape(skill.lower()), low or ""))


BULLET_FAMILY = {
    b["id"]: b.get("family") or {} for e in PROFILE["experience"] for b in e["bullets"]
}  # how much a bullet matters per kind of job (profile.yaml)


def bullet_score(text, low, bid=None, fam=None):
    s = sum(1 for k in SKILL_RE if skill_hit(k, low) and skill_hit(k, (text or "").lower()))
    s += 0.5 * sum(1 for pj, pb in THEMES if re.search(pj, low or "") and re.search(pb, (text or "").lower()))
    return s + BULLET_FAMILY.get(bid, {}).get(fam, 0)


def order_stack(stack, low):
    groups = [g.strip() for g in (stack or "").split(", ")]
    sc = lambda g: sum(1 for k in SKILL_RE if skill_hit(k, low) and skill_hit(k, g.lower()))
    return ", ".join(sorted(groups, key=lambda g: -sc(g))) if low else stack


def tailor_by_posting(t, posting, fam=None):
    """Make the CV differ with the posting WITHOUT inventing anything: skills the posting asks for come first (and are bold), categories and bullets are ordered by relevance
    (the page-fitting step then drops the least relevant bullets first), stack lines list the matching technologies first."""
    low = (posting or "").lower()[:8000]
    t["_posting"] = low
    cats = []
    for ci, (cat, vals) in enumerate(PROFILE["skills"].items()):
        vs = sorted(enumerate(vals), key=lambda iv: (-skill_hit(iv[1], low), iv[0]))
        cats.append(
            (
                -sum(skill_hit(v, low) * cvcompose.WEIGHT.get(v, 1.0) for v in vals) * (0.5 if cat.startswith("DevOps") else 1),
                ci,
                cat,
                [v for _, v in vs],
            )
        )  # tools count half: a Java job leads with Back-End, not DevOps
    t["skills"] = {cat: vals for _, _, cat, vals in sorted(cats)}
    t["experience"] = [
        {"id": e["id"], "bullets": [b["id"] for b in sorted(e["bullets"], key=lambda b: -bullet_score(b["text"], low, b["id"], fam))]}
        for e in PROFILE["experience"]
    ]
    return [s for vals in PROFILE["skills"].values() for s in vals if skill_hit(s, low)]


def _skills_cell(vals, low):
    return ", ".join(("\\textbf{%s}" % tex_esc(s)) if low and skill_hit(s, low) else tex_esc(s) for s in vals)


def cv_for_posting(r, lang="en"):
    """The tailored CV content for one job row: -> (t, matched_skills). Headline and summary come from cvcompose, the rest from tailor_by_posting."""
    posting = (r["title"] or "") + "\n" + (r["description"] or "")
    comp = cvcompose.compose(r["title"], r["description"], lang, r["location"], SKILL_RE, PROFILE["skills"])
    t = {"headline": comp["headline"], "summary": comp["summary"], "_summary_parts": comp["parts"], "_comp": comp}
    hits = tailor_by_posting(t, posting, comp["family"])
    return t, hits


INTRO_SYS = """Write the FIRST paragraph of a cover letter in English: 1 or 2 plain sentences.
Use this pattern: 'I am applying for the <title> position at <company>. The work on <one specific thing taken from the JOB text> interests me.' Say only what the job involves; do NOT claim anything about the candidate's goals, values, interests or skills beyond 'interests me'.
No clichés or filler: never use 'excited', 'passionate', 'thrilled', 'eager', 'I am writing to', 'dedication'. Do not invent anything about the company beyond the JOB text. If the employer is "(employer not named in the posting)", do not name any company.
Plain ASCII punctuation only. Output only the sentences."""
INTRO_SYS_FR = """Rédige le PREMIER paragraphe d'une lettre de motivation en français : 1 ou 2 phrases simples.
Modèle : 'Je postule au poste de <titre> chez <entreprise>. Le travail sur <une chose précise tirée du texte JOB> m'intéresse.' Ne dis que ce que le poste implique ; n'affirme rien sur les objectifs, valeurs ou compétences du candidat.
Pas de clichés ni de remplissage : jamais 'passionné', 'enthousiaste', 'je me permets de', 'motivation'. N'invente rien sur l'entreprise au-delà du texte JOB. Si l'employeur est "(employer not named in the posting)", ne cite aucune entreprise.
Vouvoiement, apostrophes droites. Sortie : uniquement les phrases."""
_CLICHE = re.compile(r"excited|passionate|thrilled|eager|dedication|I am writing|enthousiaste|passionné|je me permets|motivation", re.I)


def letter_for_posting(r, lang, comp, hits, who):
    """-> (letter text, warnings). Only the opening comes from the model; the projects paragraph and the relocation/visa closing are composed from the profile."""
    fr = lang == "fr"
    mode = (
        "local"
        if cvcompose.home_city(r["location"])
        else "remote" if remote_scope(r) in ("worldwide", "unspecified") else ("offered" if r["visa_signal"] == "offered" else "plain")
    )
    para2, para3 = cvcompose.letter_paragraphs(comp["evidence"], hits, lang, r["location"], mode)
    named = known_employer(r["company"]) and not AGGREGATOR.match(r["company"])
    title = clean_title(r["title"])
    job = f"JOB: {title} at {who} ({r['location']})\n{(r['description'] or '')[:3500]}"
    intro = ""
    for _ in range(2):
        try:
            intro = re.sub(r"\s*\n\s*", " ", llm_text(INTRO_SYS_FR if fr else INTRO_SYS, job)).strip().strip('"')
        except Exception:
            intro = ""
        if intro and not _CLICHE.search(intro) and len(intro) < 420:
            break
        intro = ""
    if not intro:
        intro = (
            (f"Je souhaite candidater au poste de {title}" + (f" chez {r['company']}." if named else "."))
            if fr
            else (f"I am applying for the {title} position" + (f" at {r['company']}." if named else "."))
        )
    hello, bye = ("Madame, Monsieur,", "Cordialement,") if fr else ("Dear Hiring Team,", "Best regards,")
    return f"{hello}\n\n{intro}\n\n{para2}\n\n{para3}\n\n{bye}\n{PROFILE['name']}\n", []


def cmd_redo():
    """Re-make the CV and letter of every application still waiting for review (nothing already applied or sent is touched)."""
    n = db.execute("UPDATE jobs SET status='scored' WHERE status IN ('prepared','prepared_nopdf')").rowcount
    db.commit()
    print(f"[redo] {n} waiting application(s) reset to be re-made")
    ensure_ollama()
    cmd_prepare()


def cmd_prepare(only=None):
    rows = db.execute(
        "SELECT * FROM jobs WHERE status='scored' ORDER BY (track IS NOT NULL) DESC, (track='graduate') DESC, (visa_signal='offered') DESC, score DESC"
    ).fetchall()
    if only:
        rows = [r for r in rows if r["id"] == only]
    taken = {c.lower() for (c,) in db.execute("SELECT company FROM jobs WHERE status IN ('applied') OR status LIKE 'prepared%'")}
    for r in rows:
        same_company = (
            known_employer(r["company"]) and (r["company"] or "").lower() in taken
        )  # kept and shown, with a note (recruiters and aggregators list many different employers under one name)
        taken.add((r["company"] or "").lower())
        folder = OUT / f"{r['id']}_{re.sub(r'[^a-z0-9]+', '-', r['company'].lower())[:30]}"
        folder.mkdir(exist_ok=True)
        try:
            lang = job_lang(r)  # a posting written in French gets a French CV and letter
            who = r["company"] if known_employer(r["company"]) and not AGGREGATOR.match(r["company"]) else "(employer not named in the posting)"
            t, hits = cv_for_posting(
                r, lang
            )  # deterministic: headline, summary, skills, bullets and stack ordered by what THIS posting asks for (no LLM, nothing invented)
            bad_sum = []
            letter, bad_let = letter_for_posting(r, lang, t["_comp"], hits, who)
            pdf_ok = build_cv(t, folder, lang)
            for ext in ("aux", "log", "out"):
                (folder / f"{CV_NAME}.{ext}").unlink(missing_ok=True)  # LaTeX byproducts
            (folder / "letter.txt").write_text(letter, encoding="utf-8")
            letterpdf.build_pdf(letter, folder, LETTER_NAME, PROFILE, r["company"], r["title"])  # PDF version for upload forms
            warn = folder / "warnings.txt"
            problems = [f"summary: {b}" for b in bad_sum] + [f"letter: {b}" for b in bad_let]
            if problems:
                warn.write_text("\n".join(problems), encoding="utf-8")
            elif warn.exists():
                warn.unlink()
            set_status(
                r["id"], "prepared" if pdf_ok else "prepared_nopdf", folder=folder.name, prepared_at=dt.datetime.now().isoformat(timespec="seconds")
            )
            if same_company:
                db.execute(
                    "UPDATE jobs SET reasons=COALESCE(reasons,'') || ' | NOTE: another role at this company is also in your queue or already applied' WHERE id=?",
                    (r["id"],),
                )
                db.commit()
            print(
                f"[prepare] {r['title'][:50]} @ {r['company'][:25]} -> {folder.name} {'(PDF ok)' if pdf_ok else '(no LaTeX compiler: .tex only)'}{' [CHECK: unverified claims]' if problems else ''}"
            )
        except Exception as e:
            print(f"[prepare] error on {r['id']}: {e}")


def tex_esc(s):
    for a, b in [("\\", r"\textbackslash{}"), ("&", r"\&"), ("%", r"\%"), ("$", r"\$"), ("#", r"\#"), ("_", r"\_"), ("{", r"\{"), ("}", r"\}")]:
        s = s.replace(a, b)
    return s


PREAMBLE = r"""\documentclass[a4paper,10pt]{article}
\usepackage[T1]{fontenc}\usepackage[utf8]{inputenc}
\usepackage[top=1.1cm, bottom=1.1cm, left=1.4cm, right=1.4cm]{geometry}
\usepackage{lmodern}\usepackage{enumitem}\usepackage{hyperref}\usepackage{microtype}\usepackage{tabularx}\usepackage{booktabs}
\hypersetup{hidelinks}\pagestyle{empty}
\usepackage[sc]{mathpazo}\linespread{1.04}
\setlength{\parindent}{0pt}\setlength{\parskip}{0pt}
\setlist[itemize,1]{leftmargin=1.4em, itemsep=1.5pt, topsep=2pt, parsep=0pt, label={\small\textbf{--}}}
\newcommand{\cvsection}[1]{\vspace{7pt}{\large\textsc{#1}}\\[-4pt]\rule{\linewidth}{0.6pt}\vspace{2pt}}
\newcommand{\cvjob}[3]{\vspace{4pt}\textbf{#1} \hfill \textit{#3}\\{\small\textit{#2}}\vspace{1pt}}
\newcommand{\cvedu}[3]{\vspace{3pt}\textbf{#1} \hfill \textit{#3}\\{\small #2}}
\begin{document}
"""


def render_tex(t, lang="en"):
    p, E = profile_view(lang), tex_esc
    # fmt: off
    o = [PREAMBLE,
        "\\begin{center}\n  {\\LARGE\\textsc{%s}}\\\\[4pt]\n  {\\small %s}\\\\[4pt]\n  {\\small %s \\enspace\\textbar\\enspace %s \\enspace\\textbar\\enspace \\href{mailto:%s}{%s} \\enspace\\textbar\\enspace \\href{https://%s}{%s} \\enspace\\textbar\\enspace \\href{https://%s}{%s}}\n\\end{center}\n\\vspace{-2pt}\\rule{\\linewidth}{0.8pt}\\vspace{-4pt}\n" % (
        E(p["name"]), E(t.get("headline") or p["headline"]), E(p["location"]), E(p["phone"]), p["email"], E(p["email"]), p["github"], E(p[
        "github"]), p["linkedin"], E(p["linkedin"]))]
    # fmt: on
    o.append("\\vspace{4pt}\n{\\small %s}\n" % E(t.get("summary") or p["base_summary"].strip()))
    o.append("\\cvsection{Technical Skills}\n\\begin{tabularx}{\\linewidth}{@{}>{\\small\\textit}l@{\\hspace{8pt}}>{\\small}X@{}}")
    skills = {k: v for k, v in (t.get("skills") or {}).items() if v} or p["skills"]
    if lang == "fr" and PROFILE_FR:
        skills = {PROFILE_FR["skill_categories"].get(k, k): v for k, v in skills.items()}
    o.append(" \\\\[1.5pt]\n".join(f"{E(k)} & {_skills_cell(v, t.get('_posting'))}" for k, v in skills.items()) + " \\\\\n\\end{tabularx}")
    o.append("\\cvsection{Professional Experience}")
    by_id = {e["id"]: e for e in p["experience"]}
    chosen = [x for x in t.get("experience", []) if x.get("id") in by_id]
    seen = {x["id"] for x in chosen}
    chosen += [{"id": i, "bullets": [b["id"] for b in by_id[i]["bullets"]]} for i in by_id if i not in seen]
    for x in chosen:
        e = by_id[x["id"]]
        bmap = {b["id"]: b["text"] for b in e["bullets"]}
        bl = [bmap[b] for b in x["bullets"] if b in bmap] or list(bmap.values())
        o.append(
            "\\cvjob{%s}{%s}{%s}\n\n{\\small %s}\n\\begin{itemize}\n  \\item \\textbf{Stack:} %s\n%s\n\\end{itemize}"
            % (
                E(e["title"]),
                E(e["org"]),
                E(e["dates"]),
                E(e["blurb"]),
                E(order_stack(e["stack"], t.get("_posting"))),
                "\n".join(f"  \\item {E(b)}" for b in bl),
            )
        )
    o.append("\\cvsection{Education}")
    o += ["\\cvedu{%s}{%s}{%s}" % (E(d["degree"]), E(d["school"]), E(d["dates"])) for d in p["education"]]
    o.append(
        "\\cvsection{Certifications \\& Languages}\n{\\small %s \\\\ %s}"
        % (E("; ".join(p["certifications"])), E("  |  ".join(f"{k}: {v}" for k, v in p["languages"].items())))
    )
    o.append("\\end{document}")
    s = "\n\n".join(o).replace("\u202f", " ")
    if t.get("_compact"):  # a little tighter, so that nothing has to be cut
        s = (
            s.replace("\\linespread{1.04}", "\\linespread{1.0}")
            .replace("itemsep=1.5pt", "itemsep=0.6pt")
            .replace("\\vspace{7pt}{\\large", "\\vspace{4pt}{\\large")
            .replace("top=1.1cm, bottom=1.1cm", "top=0.9cm, bottom=0.9cm")
        )
    if lang == "fr" and PROFILE_FR:
        L = PROFILE_FR["labels"]
        for en, fr in (
            ("Technical Skills", L["skills"]),
            ("Professional Experience", L["experience"]),
            ("Education", L["education"]),
            ("Certifications \\& Languages", L["cert_lang"]),
        ):
            s = s.replace("\\cvsection{" + en + "}", "\\cvsection{" + fr + "}")
        s = s.replace("\\textbf{Stack:}", "\\textbf{" + L["stack"] + "}")
    return s


def page_count(tex_path):
    log = tex_path.with_suffix(".log")
    m = re.search(r"\((\d+) pages?", log.read_text(encoding="utf-8", errors="ignore")) if log.exists() else None
    return int(m.group(1)) if m else 1


def build_cv(t, folder, lang="en"):
    """Render + compile; if the CV spills past one page, shorten progressively (summary first, then older experiences' bullets)."""
    exps = t.get("experience") or []
    by_id = {e["id"]: e for e in PROFILE["experience"]}
    have = {e.get("id") for e in exps}
    exps += [{"id": i, "bullets": []} for i in by_id if i not in have]
    for e in exps:
        if not e.get("bullets") and e.get("id") in by_id:
            e["bullets"] = [b["id"] for b in by_id[e["id"]]["bullets"]]
    t["experience"] = exps
    parts = t.get("_summary_parts")  # (role sentence, achievements sentence, shorter achievements sentence, availability/relocation sentence)
    steps = [
        lambda: None,
        lambda: t.update(_compact=True),
        lambda: (
            t.update(summary=" ".join([parts[0], parts[2], parts[3]]))
            if parts
            else t.update(summary=" ".join(re.split(r"(?<=[.!?])\s+", t["summary"])[:2]))
        ),
        lambda: t.update(summary=" ".join([parts[0], parts[3]])) if parts else None,
        lambda: [e.update(bullets=e["bullets"][:2]) for e in exps[1:]],
        lambda: [e.update(bullets=e["bullets"][:3]) for e in exps[:1]],
        lambda: [e.update(bullets=e["bullets"][:1]) for e in exps[1:]],
        lambda: [e.update(bullets=e["bullets"][:2]) for e in exps[:1]],
    ]
    for step in steps:
        step()
        (folder / f"{CV_NAME}.tex").write_text(render_tex(t, lang), encoding="utf-8")
        if not compile_tex(folder / f"{CV_NAME}.tex"):
            return False
        if page_count(folder / f"{CV_NAME}.tex") <= 1:
            return True
    return True


def compile_tex(path):
    for cmd in (["tectonic", path.name], ["pdflatex", "-interaction=nonstopmode", path.name]):
        if shutil.which(cmd[0]):
            subprocess.run(cmd, cwd=path.parent, capture_output=True)
            if path.with_suffix(".pdf").exists():
                return True
    return False


def cmd_letters():
    """Create the cover-letter PDF for every application folder that has a letter.txt but no PDF yet (or rebuild all with --force via env LETTERS_FORCE=1)."""
    n = 0
    for r in db.execute("SELECT * FROM jobs WHERE folder IS NOT NULL AND status IN ('prepared','prepared_nopdf','applied','approved')").fetchall():
        f = folder_of(r)
        txt, pdf = f / "letter.txt", f / f"{LETTER_NAME}.pdf"
        if txt.exists() and (not pdf.exists() or os.environ.get("LETTERS_FORCE")):
            ok = letterpdf.build_pdf(txt.read_text(encoding="utf-8"), f, LETTER_NAME, PROFILE, r["company"], r["title"])
            n += ok
            print(f"[letters] {'ok  ' if ok else 'FAIL'} {r['company'][:22]:22s} {r['title'].strip()[:44]}")
    print(f"[letters] {n} cover-letter PDF(s) created")
