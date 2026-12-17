"""Typeset a cover letter (plain text) as a one-page PDF in the same style as the CV."""

import datetime as dt
import re
import shutil
import subprocess
from pathlib import Path

CLOSING = re.compile(
    r"^(best regards|kind regards|sincerely|yours sincerely|regards|best wishes|cordialement|bien cordialement|sincères salutations|respectueusement)\b",
    re.I,
)
FR_GREETING = re.compile(r"^(madame|monsieur|messieurs|bonjour|chère|cher)\b", re.I)
FR_MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
UNKNOWN_EMPLOYER = {"", "?", "unknown", "n/a", "non renseigné", "non renseigne", "confidentiel", "anonyme"}


SAFE_PUNCT = set("–—‘’“”‚„…€£•")


def _tex_safe(s):
    """pdflatex stops on characters its font cannot typeset (a Japanese middle dot in a job title, CJK, emoji ...): turn dots/bullets into ' - ' and drop what is left outside Latin."""
    s = re.sub(r"\s*[・·•●▪‧･]\s*", " - ", (s or "").replace("\u202f", " ").replace("\u00a0", " "))
    return "".join(ch for ch in s if ord(ch) < 0x250 or ch in SAFE_PUNCT)


def tex_esc(s):
    out = []
    for ch in _tex_safe(s):
        out.append(
            {
                "\\": r"\textbackslash{}",
                "&": r"\&",
                "%": r"\%",
                "$": r"\$",
                "#": r"\#",
                "_": r"\_",
                "{": r"\{",
                "}": r"\}",
                "~": r"\textasciitilde{}",
                "^": r"\textasciicircum{}",
            }.get(ch, ch)
        )
    return "".join(out)


def parse_letter(text):
    """-> (greeting, [paragraphs], [closing lines]). Tolerates CRLF and a sign-off glued to the last paragraph."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    blocks = [b.strip() for b in re.split(r"\n\s*\n", text) if b.strip()]
    greeting = ""
    if blocks and re.match(r"^(dear|hello|hi|bonjour|madame|monsieur|messieurs|chère|cher)\b", blocks[0], re.I):
        greeting = blocks.pop(0)
    closing = []
    if blocks and CLOSING.match(blocks[-1]):
        closing = [ln.strip() for ln in blocks.pop().split("\n") if ln.strip()]
    elif blocks:
        m = re.search(r"\s(best regards|kind regards|sincerely|yours sincerely)\s*,?\s*(.*)$", blocks[-1], re.I | re.S)
        if m:  # "... Europe. Best regards,\nName" inside the last paragraph
            blocks[-1] = blocks[-1][: m.start()].strip()
            closing = [m.group(1).capitalize() + ","] + [ln.strip() for ln in m.group(2).split("\n") if ln.strip()]
    paragraphs = [re.sub(r"\s*\n\s*", " ", b) for b in blocks]
    closing = [c.rstrip() for c in closing]
    if closing and not closing[0].endswith(","):
        closing[0] += ","
    return greeting, paragraphs, closing


def render(text, name, contact_lines, company, title, date=None, size="11pt", margin="2.4cm"):
    greeting, paragraphs, closing = parse_letter(text)
    fr = bool(FR_GREETING.match(greeting or ""))  # a French letter gets a French date, label and sign-off
    d = dt.date.today()
    date = date or (f"{d.day} {FR_MONTHS[d.month - 1]} {d.year}" if fr else d.strftime("%d %B %Y").lstrip("0"))
    company = (company or "").strip()
    if company.lower() in UNKNOWN_EMPLOYER:
        company = ""
    if company.islower() or company.isupper():
        company = company.title() if company.islower() else company
    sign = closing or (["Cordialement,", name] if fr else ["Best regards,", name])
    body = "\n\n".join(tex_esc(p) for p in paragraphs)
    contact = r" \enspace\textbar\enspace ".join(tex_esc(c) for c in contact_lines)
    return rf"""\documentclass[a4paper,{size}]{{article}}
\usepackage[T1]{{fontenc}}\usepackage[utf8]{{inputenc}}
\usepackage[top=2.0cm, bottom=2.0cm, left={margin}, right={margin}]{{geometry}}
\usepackage{{lmodern}}\usepackage{{microtype}}\usepackage{{hyperref}}
\hypersetup{{hidelinks}}\pagestyle{{empty}}
\usepackage[sc]{{mathpazo}}\linespread{{1.06}}
\setlength{{\parindent}}{{0pt}}\setlength{{\parskip}}{{0.85em}}
\begin{{document}}
\begin{{center}}
  {{\LARGE\textsc{{{tex_esc(name)}}}}}\\[5pt]
  {{\small {contact}}}
\end{{center}}
\vspace{{-4pt}}\rule{{\linewidth}}{{0.8pt}}
\vspace{{10pt}}

{tex_esc(date)}

\textbf{{{tex_esc(company) if company else ("Service recrutement" if fr else "Hiring Team")}}}\\
{"Candidature : " if fr else "Application: "}{tex_esc(title.strip())}

{tex_esc(greeting) if greeting else ("Madame, Monsieur," if fr else "Dear Hiring Team,")}

{body}

\vspace{{4pt}}
{tex_esc(sign[0])}\\[2pt]
{tex_esc(sign[-1]) if len(sign) > 1 else tex_esc(name)}
\end{{document}}
"""


def _compile(tex_path):
    for cmd in (["tectonic", tex_path.name], ["pdflatex", "-interaction=nonstopmode", "-halt-on-error", tex_path.name]):
        if shutil.which(cmd[0]):
            subprocess.run(cmd, cwd=tex_path.parent, capture_output=True)
            if tex_path.with_suffix(".pdf").exists():
                return True
    return False


def _pages(tex_path):
    log = tex_path.with_suffix(".log")
    m = re.search(r"\((\d+) pages?", log.read_text(encoding="utf-8", errors="ignore")) if log.exists() else None
    return int(m.group(1)) if m else 1


def build_pdf(letter_text, folder, basename, profile, company, title):
    """Write <basename>.pdf next to the letter. Shrinks the type slightly if the letter spills onto a second page. Returns True on success."""
    folder = Path(folder)
    loc = (
        profile.get("location_fr") or profile["location"] if FR_GREETING.match((letter_text or "").strip()) else profile["location"]
    )  # French letter: French country name
    contact = [loc, profile["phone"], profile["email"], profile["linkedin"]]
    tex = folder / f"{basename}.tex"
    ok = False
    for size, margin in (("11pt", "2.4cm"), ("10pt", "2.2cm"), ("10pt", "1.9cm")):
        tex.write_text(render(letter_text, profile["name"], contact, company, title, size=size, margin=margin), encoding="utf-8")
        ok = _compile(tex)
        if not ok or _pages(tex) <= 1:
            break
    for ext in ("aux", "log", "out", "tex"):
        (folder / f"{basename}.{ext}").unlink(missing_ok=True)  # keep the folder to CV, letter.txt and the two PDFs
    return ok
