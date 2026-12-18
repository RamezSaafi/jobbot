"""The rules: title and language filters, visa wording, seniority, and evaluate(), where hard limits overrule the model's score."""

import re

import cvmatch
from llm import llm_json
from places import FOCUS_PLACES, GULF_LOCAL_ONLY, location_ok
from settings import CFG, PROFILE

MIN_CV_MATCH = CFG["search"].get(
    "min_cv_match", 60
)  # a posting must mention at least this % of "your skills vs. missing skills" to reach the review queue
# "no ... sponsor" must stay inside one sentence: "No experience needed. Visa sponsorship available." is good news
NEG_VISA = re.compile(
    r"\b(no|not|unable to|cannot|can't|won't|will not|do not|don't|doesn't|without)(?:[^\w.!?]|\.(?=(?-i:[a-z]))|(?<=\b\w)\.)+(?:\w+(?:[^\w.!?]|\.(?=(?-i:[a-z]))|(?<=\b\w)\.)+){0,8}?(sponsor|visa support)|(unable|cannot|can't|not able|won't be able) to (?:obtain|get|secure|proceed)\W+(?:\w+\W+){0,8}?(visa|work permit)|(cannot|can't|unable to|do not|don't|will not)\W+(?:assist|help|support|provide|offer)\W+(?:\w+\W+){0,5}?(visa|work permit|relocation)|(must|need to|should)\W+(?:\w+\W+){0,3}?(have|hold|possess)\W+(?:\w+\W+){0,6}?(right to work|work (permit|authori[sz]ation)|eligib)|(?<!non[- ‑–])(?<!non[- ‑–]eu[/ ,-])(?<!non[- ‑–]eu or )\b(eu|eea|swiss)\W+(citizen|national)|\b(?:not|cannot|can't|unable to|won't)[^\w.!?]+(?:\w+[^\w.!?]+){0,6}?non[- ‑–]?(?:eu|eea)\b|already\W+(?:\w+\W+){0,3}?(authori[sz]ed|eligible) to work|(europäische|eu)[- ]staatsangeh|arbeitserlaubnis (erforderlich|vorausgesetzt)|living in the (?:eu|eea|efta|european)|(?:live|reside|be based|be located|residing|based) in the (?:eu|eea|efta)(?: or (?:efta|eea))? (?:is )?(?:required|mandatory|a must)|must (?:currently )?(?:live|reside|be (?:based|located|resident)) in the (?:eu|eea|european)",
    re.I,
)
# the other word order: "sponsorship is not available". Not matched: "sponsorship is available, but relocation is not", "sponsorship is not guaranteed"
NEG_VISA_AFTER = re.compile(
    r"\b(?:sponsorship|sponsoring|visa support)\b(?!\s+(?:details|information|policy))"
    r"(?:(?!\b(?:available|offered|provided|possible|but)\b)(?:[^.!?\n]|(?<=\b\w)\.)){0,80}?"
    r"(?:\b(?:is|are|will|can)\s+(?:\w+\s+)?not|\b(?:isn|aren|won|can)['’]t|\bcannot)\s+(?:be\s+)?(?:\w+\s+){0,2}?(?:available|offered|provided|possible|supported|considered|an option)\b"
    r"|\b(?:sponsorship|visa support)\s+(?:visa\s+)?not\s+(?:available|offered|provided|possible)\b"
    r"|\b(?:sponsorship|visa support)\s*(?:is\s+)?(?:unavailable|[:–-]\s*(?:not (?:available|offered|provided|possible)|none\b|no\b(?!\s+(?:problem|worries|issue))))",
    re.I,
)
POS_VISA = re.compile(
    r"visa\W+sponsor|sponsor\w*\W+(?:\w+\W+){0,3}?visa|visa\W+support|work\W+permit\W+(support|assist|sponsor)|(help|support|assist)\w*\W+(?:\w+\W+){0,8}?(relocat|visa|work permit)|relocation\W+(support|assistance|package|bonus|budget|allowance|help|benefit)|relocation\W+(?:\w+\W+){0,3}?(offered|provided|available)|blue\W+card|umzugs|visa\W+(?:\w+\W+){0,3}?(assist|handled)|immigration\W+(support|assist)|kennismigrant|highly skilled migrant",
    re.I,
)


def visa_signal(text):
    """'blocked' = posting rules out candidates needing a permit, 'offered' = sponsorship/relocation help mentioned, None = silent."""
    if NEG_VISA.search(text or "") or NEG_VISA_AFTER.search(text or "") or GULF_LOCAL_ONLY.search(text or ""):
        return "blocked"
    return "offered" if POS_VISA.search(text or "") else None


UK_SPONSOR_MARK = " [uk-licensed-sponsor]"  # the employer is on the Home Office register of licensed sponsors: it CAN sponsor, but that says nothing about this role


def visa_tag(r):
    """Label for the register-only case: a UK licensed sponsor whose posting itself says nothing about sponsorship."""
    if UK_SPONSOR_MARK.strip() in (r["description"] or "") and r["visa_signal"] != "offered":
        return "possible: licensed UK sponsor, NOT confirmed for this role"
    return None


EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
JUNK_EMAIL = ("noreply", "no-reply", "example.", "sentry", ".png", ".jpg")


def strip_html(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or "")).strip()


# fmt: off
BAD_LOCALPART = ("accommodat", "privacy", "dpo", "legal", "press", "support", "abuse", "security", "compliance", "unsubscribe", "billing",
    "gdpr", "accessib", "media", "sales", "candidate.exp", "experience", "noreply", "donotreply", "feedback", "complaint")
# fmt: on
APPLY_CUES = ("apply", "application", "bewerb", "candidat", "send your", "send us", "cv", "resume", "résumé", "lebenslauf", "postuler", "motivation")


def find_email(text):
    """Only return an address the posting explicitly tells candidates to apply to."""
    text = text or ""
    for m in EMAIL_RE.finditer(text):
        addr = m.group(0).rstrip(".,;:)")
        if any(j in addr.lower() for j in JUNK_EMAIL) or any(b in addr.lower().split("@")[0] for b in BAD_LOCALPART):
            continue
        context = text[max(0, m.start() - 120) : m.end() + 40].lower()
        if any(c in context for c in APPLY_CUES):
            return addr
    return None


_EXCLUDE_RE = None


def title_excluded(t):
    """True if the (lower-cased) title contains an excluded WORD: 'intern' does not match 'Internal', 'sales' not 'Salesforce', 'architect' not 'Architecture' (plurals do match)."""
    global _EXCLUDE_RE
    if _EXCLUDE_RE is None:
        words = sorted(CFG["search"]["title_exclude"], key=len, reverse=True)
        _EXCLUDE_RE = re.compile(r"(?<![a-zà-ÿ])(?:" + "|".join(re.escape(w.lower()) for w in words) + r")(?:s|es)?(?![a-zà-ÿ])")
    return bool(_EXCLUDE_RE.search((t or "").lower()))


def title_wanted(title, company=""):
    """The cheap title filter, applied before a fetcher spends a request on a posting's detail page."""
    s, t = CFG["search"], (title or "").lower()
    return any(k in t for k in s["title_include"]) and not title_excluded(t) and not any(w in (company or "").lower() for w in STAFFING)


# fmt: off
STOPWORDS = {"en": (" the ", " and ", " with ", " you ", " our ", " for ", " will ", " are "), "fr": (" le ", " la ", " les ", " des ",
    " et ", " pour ", " vous ", " nous ", " est "), "de": (" und ", " der ", " die ", " das ", " wir ", " sie ", " mit ", " für ", " ist ",
    " zu "), "sv": (" och ", " att ", " som ", " vi ", " för ", " med ", " är ", " du ", " inte "), "nl": (" het ", " een ", " van ",
    " voor ", " wij ", " met ", " je ", " ons "), "it": (" il ", " della ", " nel ", " sono ", " una ", " che ", " con ", " per ", " delle ",
    " siamo ", " nostro ", " lavoro ", " esperienza ", " sviluppatore "), "es": (" los ", " las ", " para ", " del ", " una ", " que ",
    " con ", " nuestro ", " buscamos ", " experiencia ", " trabajo ", " desarrollador ", " empresa "), "pt": (" os ", " uma ", " para ",
    " com ", " não ", " você ", " nosso ", " vaga ", " experiência ", " trabalho ", " empresa ", " desenvolvedor "), "pl": (" się ",
    " oraz ", " jest ", " dla ", " będzie ", " naszym ", " doświadczenie ", " praca ", " firma ", " programista ", " wymagania "), "cs": (
    " se ", " pro ", " že ", " nám ", " tě ", " jsme ", " naše ", " práce ", " zkušenosti ", " vývoj ", " hledáme ", " nabízíme "), "da": (
    " og ", " til ", " ikke ", " vi ", " som ", " du ", " vores ", " erfaring ", " stilling ", " virksomhed "), "ro": (" și ", " pentru ",
    " cu ", " noi ", " experiență ", " postul ", " dezvoltator ", " echipa "), "fi": (" ja ", " että ", " sinä ", " meidän ", " työ",
    " olla ", " tai "), }
# fmt: on


def language_ok(text):
    """The candidate reads English and French. Reject postings clearly written in another language (German, Swedish, Dutch, Finnish)."""
    sample = " " + re.sub(r"\s+", " ", (text or "")[:2000].lower()) + " "
    if len(sample) < 300:
        return True
    counts = {lang: sum(sample.count(w) for w in words) for lang, words in STOPWORDS.items()}
    best = max(counts, key=counts.get)
    return counts[best] == 0 or best in ("en", "fr")


ENGLISH_ENOUGH = re.compile(
    r"(?:working|company|business|team|office|corporate|work) language (?:is|will be|:)? ?english|english (?:is|as) (?:the |our )?(?:working|company|business|corporate|team|official) language|"
    r"english[- ]speaking (?:team|environment|company|workplace|office)|(?:no|without) (?:german|dutch|swedish|italian|spanish|polish|czech|danish|portuguese)(?: language)?(?: skills| knowledge)? (?:is |are )?(?:required|needed|necessary)|"
    r"(?:german|dutch|swedish|italian|spanish|polish|czech|danish|portuguese)(?: language)?(?: skills| knowledge)? (?:is |are )?(?:not required|not needed|a plus|an advantage|nice to have|a bonus|optional)|"
    r"unternehmenssprache (?:ist )?(?:englisch|english)|arbeitssprache (?:ist )?(?:englisch|english)|(?:keine|ohne) deutschkenntnisse|deutsch(?:kenntnisse)? (?:ist|sind) (?:ein )?(?:plus|vorteil|nicht erforderlich|w[uü]nschenswert)|englischsprachig|"
    r"lingua di lavoro (?:è |e' )?(?:l')?inglese|(?:ambiente|team) internazionale .{0,40}inglese|ingl[eé]s (?:como )?idioma de trabajo|(?:no )?(?:es )?necesario (?:el )?espa[ñn]ol|"
    r"werktaal is engels|engelstalig|(?:arbetsspr[aå]k|f[oö]retagsspr[aå]k) (?:[aä]r )?engelska|(?:engelska|english) (?:[aä]r )?(?:v[aå]rt |our )?(?:arbetsspr[aå]k|working language)|jednacím jazykem je angličtina|j[eę]zykiem roboczym jest angielski",
    re.I,
)


def english_ok(text):
    """A posting written in another language may still be open to you when it says English is the working language or that the local language is not required."""
    return bool(ENGLISH_ENOUGH.search(text or ""))


OTHER_LANGS = r"(german|swedish|dutch|finnish|danish|norwegian|italian|spanish|portuguese|polish|czech|hungarian|romanian|greek)"
LANG_REQUIRED = re.compile(
    r"(fluen\w*|proficien\w*|native|business[- ]level|good command|excellent command|strong command|knowledge)\W+(?:\w+\W+){0,3}?"
    + OTHER_LANGS
    + r"|"
    + OTHER_LANGS
    + r"\W+(?:\w+\W+){0,3}?(is required|required|mandatory|is a must|a must|essential|is necessary|fluent|native|speaker)",
    re.I,
)
LANG_OPTIONAL = re.compile(
    r"(plus|nice to have|bonus|advantage|desirable|preferred|not required|no need|don't need|do not need|asset|optional|welcome|beneficial|helpful|appreciated|valued|favou?rable|useful|ideal|not essential|not necessary|not mandatory|not a requirement|would be great|is good)",
    re.I,
)


TITLE_LANG = re.compile(
    r"\b(?:with|mit|in|fluent)\s+" + OTHER_LANGS + r"\b|" + OTHER_LANGS + r"[- ](?:speak\w*|language)\b|\(\s*" + OTHER_LANGS + r"\s*\)", re.I
)


def title_needs_language(title):
    """'Java Developer with German', 'Java Engineer (German speaking)'. A title that also names English or French is left to the text."""
    return bool(TITLE_LANG.search(title or "")) and not re.search(r"english|french|anglais|français", title, re.I)


def requires_other_language(text):
    """True if the posting says it needs a language you do not speak (German, Swedish, Dutch, ...). 'is a plus' and 'no need' do not count."""
    for m in LANG_REQUIRED.finditer(text or ""):
        around = (text or "")[max(0, m.start() - 60) : m.end() + 60]
        if not LANG_OPTIONAL.search(around):
            return True
    return False


GRAD_RE = re.compile(r"\b(graduate|new[- ]?grad|early[- ]careers?|campus|rotational|trainee programme|graduate programme|grad programme)\b", re.I)
JUNIOR_RE = re.compile(r"\b(junior|jr\.?|entry[- ]level|associate (?:software|developer|engineer))\b", re.I)
TECH_TITLE = re.compile(
    r"(software|developer|engineer|engineering|programmer|technolog|full[- ]?stack|back[- ]?end|front[- ]?end|\bweb\b|mobile|devops|platform|\bswe\b|\bsde\b|coder)",
    re.I,
)
INTERN_TITLE = re.compile(r"\b(intern|internship|stage|alternance|werkstudent|working student|praktikum|apprentice)\b", re.I)


def track_of(title):
    """'graduate' for graduate/early-careers programmes, 'junior' for junior/entry-level roles, else None."""
    if GRAD_RE.search(title or ""):
        return "graduate"
    if JUNIOR_RE.search(title or ""):
        return "junior"
    return None


def passes_graduate_filters(j):
    """Filter for the graduate search: any graduate/junior/early-careers tech role; no internships, no staffing agencies, only English/French postings."""
    t = j["title"] or ""
    if not track_of(t) or not TECH_TITLE.search(t) or INTERN_TITLE.search(t) or SENIOR_TITLE.search(t):
        return False
    if re.search(
        r"business develop|sales|marketing|account (?:exec|manag)|recruit|talent|\bhr\b|people|finance|legal|customer|support|content|partner|operations|hardware|mechanical|electrical|civil|chemical|scientist|analyst",
        t,
        re.I,
    ):
        return False
    if any(w in (j["company"] or "").lower() for w in STAFFING):
        return False
    return language_ok(j["description"]) and not requires_other_language(j["description"]) and not title_needs_language(t)


def student_only(text):
    """Programmes that seem to want a current student or a specific graduation year: flagged on screen (not rejected)."""
    m = re.search(
        r"((?:final|last|penultimate|ultimate)\s+year|currently\s+(?:enrolled|studying|pursuing)|expected\s+graduation|graduating\s+(?:in|by|between)|before\s+graduating|graduat\w+\s+(?:in|by|between)\s+(?:\w+\s+)?20\d\d)",
        text or "",
        re.I,
    )
    return re.sub(r"\s+", " ", (text or "")[max(0, m.start() - 20) : m.end() + 70]).strip() if m else None


def passes_filters(j):
    s = CFG["search"]
    t = j["title"].lower()
    if not any(k in t for k in s["title_include"]) or title_excluded(t) or title_needs_language(t):
        return False
    if any(w in (j["company"] or "").lower() for w in STAFFING):
        return False  # agencies rarely sponsor visas
    return (language_ok(j["description"]) or english_ok(j["description"])) and not requires_other_language(
        j["description"]
    )  # location/visa are judged elsewhere


SCORE_SYS = """You screen job postings for a candidate who wants WEB, MOBILE or BACKEND software development roles (full-stack, frontend, backend, API, mobile apps). Return JSON:
{"role_family":"web_fullstack|frontend|backend|mobile|devops|data|ml|security|consulting|support|sales|other","seniority_ok":bool,"visa_blocked":bool,"score":0-100,"reasons":"2 short sentences"}
- role_family: what the day-to-day work really is, judged from the responsibilities and not just the title. Examples: building web apps, UIs or APIs = web_fullstack/frontend/backend; apps for phones = mobile;
  infrastructure/CI/cloud/SRE = devops; analytics, data pipelines, BI, data engineering or data science = data; model research or training = ml; security engineering = security;
  customer-facing implementation, solutions or pre-sales engineering = consulting; developer relations, technical support, QA/testing = support; anything not software development = other.
- seniority_ok: the candidate is at the start of their career (internships, no permanent job yet). true for graduate, junior, entry-level and early-career roles, and for any range whose lower bound is 0, 1 or 2 years (e.g. "1-4 years"). false ONLY if the posting requires a minimum of 3 or more years, or the role is senior/lead/staff/principal.
- visa_blocked: true ONLY if the posting explicitly says candidates must already hold EU/local work authorization, be an EU/EEA citizen, or that no sponsorship is offered. Silence about visas is NOT a block: answer false.
- score: how well the candidate's skills and experience match the role. Reward roles where the core work is building web/mobile products with the technologies in the candidate's skills.
  Judge fit only. Ignore visa and location: the location is already checked and accepted, so never lower the score for it and never mention it.
  If the main language of the job is one the candidate does not have at all (for example C#/.NET, Go, Ruby or Kotlin), the score is at most 55. A language or framework that appears anywhere in the candidate's skills or experience counts as known: do not apply this limit then, even if the candidate knows other technologies better.
  80+ strong match (web/mobile/backend development with clear stack overlap), 65-79 good match, 40-64 partial, below 40 poor.
- Never mention visas or sponsorship in reasons unless visa_blocked is true."""
# role types that are not what the candidate is looking for: score cannot reach the review bar
OFF_TARGET = {"data": 50, "ml": 45, "security": 50, "consulting": 45, "support": 40, "sales": 30, "other": 35, "devops": 55}


def profile_brief():
    sk = "; ".join(f"{k}: {', '.join(v)}" for k, v in PROFILE["skills"].items())
    ex = "\n".join(f"- {e['title']} @ {e['org']} ({e['dates']}): {e['stack']}" for e in PROFILE["experience"])
    return f"Candidate: early-career software developer.\nSkills - {sk}\nExperience:\n{ex}"


STAFFING = tuple(w.lower() for w in CFG["search"].get("staffing_words") or [])  # recruiters and staffing agencies (they rarely sponsor visas)
BLOCKED_COMPANIES = tuple(w.lower() for w in CFG["search"].get("blocked_companies") or [])  # companies you never want to see
# fmt: off
NUMWORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "un": 1, "deux": 2,
    "trois": 3, "quatre": 4, "cinq": 5, "six": 6, "sept": 7, "huit": 8, "dix": 10}
# fmt: on
_NUM = r"(\d{1,2}|" + "|".join(NUMWORDS) + r")"
YEARS_RE = re.compile(
    r"(?<!\d)(?<!\d[.,])" + _NUM + r"(?:[.,]\d+)?\s*(?:\+|plus)?\s*(?:(?:-|–|to|à|or|et)\s*" + _NUM + r")?\s*\+?\s*(?:years?|yrs?|ans?|années?)\b",
    re.I,
)
EXP_CUE = re.compile(
    r"(experience|experienced|expérience|expérimenté|professional|working|industry|commercial|hands-on|background|in a similar|in software|in a role|as a|track record|min(?:imum)?|at least|au moins|minimum de)",
    re.I,
)
NOT_EXP = re.compile(
    r"(years? old|since|founded|ago|anniversary|(?:over )?the (?:last|past|previous) (?:\w+ )?years|(?:company|career|bank|firm|team|market leader)\b[^.]{0,40}(?:years?|ans)|in (?:business|existence)|growth|history|warranty|contract|term|lifespan|visa|permit|residence|years? of (?:study|studies))",
    re.I,
)
SENIOR_TITLE = re.compile(
    r"\b(senior|sr\.?|lead|principal|staff|head of|manager|director|architect|intermediate|mid[- ]?level|mid|experienced|expert|confirm(?:[ée]e?|ed)|exp[ée]riment[ée]e?|chef d[eu]|responsable|iii|ii)\b|\b(level|l)\s?[3-6]\b|\b(?:engineer|developer|swe|sde|programmer)\s+(?:iv|v|[2-6])\b",
    re.I,
)


def _n(x):
    x = (x or "").lower()
    return int(x) if x.isdigit() else NUMWORDS.get(x)


SENIOR_SIGNALS = re.compile(
    r"\b(solid (?:hands-on )?experience|strong experience|proven (?:track record|ability|experience)|demonstrated (?:track record|experience)|extensive experience|"
    r"deep (?:understanding|expertise|knowledge|comfort|familiarity|experience)|exceptional|expert[- ]level|"
    r"shape (?:the )?(?:technical|architecture)|technical (?:direction|leadership|strategy)|take ownership of technical|"
    r"mentor(?:ing)? (?:junior|other|less experienced)|coaching and mentoring|high[- ]ownership|end-to-end ownership|led work across|"
    r"worked with and deployed|owns? (?:the )?architecture)\b",
    re.I,
)


def senior_signals(text):
    return sorted({m.group(0).lower() for m in SENIOR_SIGNALS.finditer(text or "")})


def company_age(text, m, lo):
    """'We have 60 years of experience': that is the age of the company. 12 years or more only counts as a requirement next to words like 'at least' or 'required'."""
    if lo < 12:
        return False
    before, after = text[max(0, m.start() - 30) : m.start()], text[m.end() : m.end() + 40]
    if re.search(r"(?:min(?:imum)?|at least|au moins|requires?|must have|you have|mindestens)\W+(?:\w+\W+){0,2}$", before, re.I):
        return False
    if re.search(r"^[^.;]{0,30}\b(?:required|minimum|exigée?s?)", after, re.I):
        return False
    return not ("+" in m.group(0) and not re.search(r"\b(?:with|over|has|have|our|we|nearly|than|de|of|bring\w*)\W*$", before, re.I))


def seniority_check(title, text):
    """-> (verdict, evidence). verdict: 'too_senior' (needs 3+ years or senior title), 'stretch' (2 years), 'ok' (0-1 years or graduate role), 'unstated'.
    Reads the LOWER bound of ranges ('1-4 years' -> 1) and only counts numbers next to experience wording."""
    if SENIOR_TITLE.search(title or ""):
        return "too_senior", f"title: {title.strip()}"
    text = text or ""
    found = []
    for m in YEARS_RE.finditer(text):
        lo = _n(m.group(1))
        if lo is None or company_age(text, m, lo):
            continue
        if re.search(
            r"(up to|maximum of|max\.?|at most|no more than|not (?:have )?more than|jusqu'à|moins de|pas plus de|less than|under)\s*$",
            text[max(0, m.start() - 25) : m.start()],
            re.I,
        ):
            lo = 0  # 'up to three years' is an upper bound: an entry-level ask, not a requirement of three years
        if re.search(
            r"\b(?:in|within|after|every|next|over the (?:next|past|last)|for the (?:next|past|last)|during the (?:next|past|last))\s*$",
            text[max(0, m.start() - 22) : m.start()],
            re.I,
        ) and not re.match(r"\s*(?:\+|plus)?\s*(?:of|in)\s+(?:\w+\s+){0,2}experience", text[m.end() : m.end() + 40], re.I):
            continue  # 'join in three years', 'within 2 years', 'over the next 5 years': a time span, not a requirement
        around = text[max(0, m.start() - 90) : m.end() + 70]
        if not EXP_CUE.search(around) or NOT_EXP.search(text[max(0, m.start() - 40) : m.end() + 25]):
            continue
        found.append((lo, re.sub(r"\s+", " ", around).strip()))
    vague = re.search(
        r"\b(a few|several|a couple of)\s+years\s+of\s+(?:\w+\s+){0,2}experience|\bmid[- ]?(?:level|senior)\b|\bexperienced (?:engineer|developer)\b",
        text,
        re.I,
    )
    if vague and re.search(
        r"(not|no)\s+(needed|required|necessary|a requirement)|don'?t need|do not need", text[vague.end() : vague.end() + 45], re.I
    ):
        vague = None  # "a few years of experience is not needed"
    if vague and re.search(r"\b(graduate|junior|entry[- ]level|new grad)\b", title or "", re.I):
        vague = None  # a graduate/junior title outweighs a stray phrase in the text
    if not found and vague:
        return "too_senior", re.sub(r"\s+", " ", text[max(0, vague.start() - 50) : vague.end() + 40]).strip()
    sig = senior_signals(text)
    is_grad_title = bool(re.search(r"\b(graduate|junior|entry[- ]level|new grad|early careers?)\b", title or "", re.I))
    if not found and len(sig) >= 2 and not is_grad_title:
        return "senior_wording", "senior-sounding wording: " + ", ".join(sig[:3])
    graduate = bool(
        re.search(r"\b(graduate|new grad|entry[- ]level|early careers?|junior|jeune diplômé|débutant)\b", (title or "") + " " + text[:600], re.I)
    )
    if not found:
        return ("ok", "graduate/junior role") if graduate else ("unstated", "no years of experience stated")
    lo, ev = max(found, key=lambda x: x[0])
    if lo >= 3:
        return "too_senior", ev
    if lo == 2:
        return "stretch", ev
    return "ok", ev


def llm_assess(r):
    """The model's judgment of one job (JSON). Kept separate so the accuracy test can cache it and re-run the rules for free."""
    return llm_json(SCORE_SYS, f"{profile_brief()}\n\nJOB: {r['title']} at {r['company']} ({r['location']})\n{r['description'][:7000]}")


GENERIC_DEV_TITLE = re.compile(
    r"\b(software (?:engineer|developer)|developer|développeur|developpeur|entwickler|programmer|programmeur|desarrollador|sviluppatore)\b", re.I
)
NOT_GENERIC_DEV = re.compile(
    r"\b(ios|android|swift|kotlin|embedded|firmware|c\+\+|unity|unreal|game|security|devops|data|machine|ml|ai|mechanical|electrical|civil|hardware|rf|network|support|test|qa|sap|abap|cloud|forward deployed|solutions?|sales|power bi|sharepoint|wordpress|salesforce|dynamics)\b",
    re.I,
)


def generic_dev_title(title):
    """A plain 'Software Engineer / Developer' title (no niche word): enough to let the model judge a posting that names no technologies."""
    return bool(GENERIC_DEV_TITLE.search(title or "") and not NOT_GENERIC_DEV.search(title or ""))


def priority_bonus(r):
    """Focus countries (config search.focus_countries): +5 for a job there, +5 more when the posting mentions visa or relocation help. Other countries are NOT filtered out, they just get no bonus."""
    loc = (r["location"] or "").lower()
    if not any(k in loc for k in FOCUS_PLACES):
        return 0
    return 5 + (5 if r["visa_signal"] == "offered" else 0)


def no_description(r):
    """The posting arrived without a text (only the title, or the notes this tool adds itself): a score would be a guess."""
    text = re.sub(
        r"Visa sponsorship available \(recognised sponsor of the Dutch IND\)\.|\[uk-licensed-sponsor\]|\[workable-account:[^\]]*\]",
        "",
        r["description"] or "",
    )
    return len(text.strip()) < 60


def evaluate(r, res=None):
    """Score one job row -> (score, reasons, role_family): the model's judgment plus hard rules, so score/rescore agree."""
    res = res or llm_assess(r)
    score = int(res.get("score", 0))
    family = str(res.get("role_family", "other")).lower()
    score = min(100, score + priority_bonus(r)) if score > 0 else score  # boost first: every cap below still applies
    llm_blocked = res.get("visa_blocked") is True and bool(
        re.search(r"authori[sz]|work permit|sponsor|citizen|right to work|eligible to work|visa", r["description"] or "", re.I)
    )  # the model once invented a work-authorization rule for a posting that never mentions one
    if llm_blocked or r["visa_signal"] == "blocked":
        score = 0  # posting requires existing work authorization: skip entirely
    # Location is decided by the exact country/city lists in cmd_score (the model proved unreliable on "hybrid"/"on-site"), so only seniority is taken from the model.
    if res.get("seniority_ok") is False:
        score = min(score, 40)
    verdict, evidence = seniority_check(r["title"], r["description"])  # deterministic check on the posting text
    if verdict == "too_senior":
        score = min(score, 35)
    elif verdict == "stretch":
        score = min(score, 60)
    elif verdict == "senior_wording":
        score = min(score, 50)
    if family in OFF_TARGET:
        score = min(score, OFF_TARGET[family])  # not web/mobile/backend development
    cm = cvmatch.analyse(r["title"], r["description"])  # how many of the CV's real skills the posting asks for
    # Junior/graduate postings name few technologies, so they get a lower bar. The cap (50) sits below every review bar, including the lower one for visa-friendly postings.
    junior = bool(re.search(r"\b(junior|graduate|entry[- ]level|new grad|early careers?)\b", r["title"] or "", re.I))
    webdev_title = bool(
        re.search(r"full[- ]?stack|front[- ]?end|back[- ]?end|web develop|développeur (?:web|full|front|back)", r["title"] or "", re.I)
    ) and not re.search(r"\b(ios|android|swift|kotlin|embedded|firmware|c\+\+|unity|unreal|game|security|devops)\b", r["title"] or "", re.I)
    unclear_ok = cm["unclear"] and (
        webdev_title or generic_dev_title(r["title"])
    )  # the posting names no technologies, but the TITLE is a developer role (esp. junior): let the model judge instead of capping
    if (cm["unclear"] and not unclear_ok) or (not cm["unclear"] and cm["pct"] < (40 if junior else MIN_CV_MATCH)):
        score = min(score, 50)
    if no_description(r):
        score = min(score, 50)
    reasons = f"[CV match {'unclear' if cm['unclear'] else str(cm['pct']) + '%'}] " + res.get("reasons", "")
    return score, reasons, family


def pass_bar(r, score):
    return score >= CFG["search"]["min_score"] - (10 if r["visa_signal"] == "offered" else 0)


ENTRY_RE = re.compile(
    r"\b(?:junior|jr\.?|entry[- ]?level|graduate|new[- ]?grad|fresh(?:er)?s? graduates?|trainee|associate (?:software|developer|engineer)|early[- ]careers?|0\s*(?:-|to)\s*[12] years?|no (?:prior |previous )?experience (?:is )?(?:required|needed)|first (?:job|role))\b",
    re.I,
)


def entry_level_signal(r):
    """The title or text says junior / entry-level / graduate (or Himalayas labelled it Entry-level)."""
    return bool(ENTRY_RE.search((r["title"] or "") + " " + (r["description"] or "")[:4000]))


SCIENCE_DEGREE = re.compile(
    r"\b(?:msc|m\.sc|master'?s?|phd|ph\.d|doctorate|degree)\b[^.;\n]{0,40}?\b(?:in|of)\s+[^.;\n]{0,60}?(?:biolog|bioinformatic|life science|chemi|physics|neuroscien|biochem|medicine|pharma|genomic)[^.;\n]{0,60}",
    re.I,
)  # a required science degree ('MSc or PhD in Biology ...') cannot be met by a CS graduate
_W = r"(?:[\w/&.,-]+\s+)"
INTERN_ROLE_TEXT = re.compile(  # wording that makes THE ROLE an internship even when the title says "Junior ...": "looking for a ... Intern", "As an Intern, you will", "this internship", "internship opportunity"
    r"\b(?:looking for|seeking|hiring|searching for|recruiting)\s+(?:an?\s+)?" + _W + r"{0,5}?intern\b"
    r"|\bas an?\s+" + _W + r"{0,4}?intern\b[^.]{0,25}?,?\s*you(?:'ll|’ll| will| would)\b"
    r"|\bthis (?:is )?(?:an? )?internship\b"
    r"|(?<!or )(?<!the )\binternship (?:position|opportunity|role)\b"
    r"|\binterns? (?:will|can) (?:gain|work|learn)\b",
    re.I,
)


def precheck(r):
    """Reasons a posting can be rejected WITHOUT the model. Mirrors the caps in evaluate(): each of these ends below the review bar whatever the model says."""
    if r["visa_signal"] == "blocked":
        return "requires existing work authorization"
    if title_needs_language(r["title"]):
        return "the title asks for a language you do not speak"
    im = INTERN_ROLE_TEXT.search(r["description"] or "")
    if im:
        return (
            "internship: the posting text says the role is an internship ("
            + re.sub(r"\s+", " ", (r["description"] or "")[max(0, im.start() - 10) : im.end() + 20]).strip()[:90]
            + ")"
        )
    sci = SCIENCE_DEGREE.search(r["description"] or "")
    if sci and not re.search(r"computer science|software|\bengineering|information technology|\binformatics|\bcs\b|(?-i:\bIT\b)", sci.group(0), re.I):
        return f"needs a science degree: {sci.group(0)[:80]}"
    verdict, evidence = seniority_check(r["title"], r["description"])
    if verdict == "too_senior":
        return f"too senior: {evidence[:100]}"
    if verdict == "senior_wording":
        return f"senior-sounding: {evidence[:100]}"
    if verdict == "stretch" and r["visa_signal"] != "offered":
        return f"asks about 2 years: {evidence[:100]}"
    junior = bool(re.search(r"\b(junior|graduate|entry[- ]level|new grad|early careers?)\b", r["title"] or "", re.I))
    cm = cvmatch.analyse(r["title"], r["description"])
    webdev_title = bool(
        re.search(r"full[- ]?stack|front[- ]?end|back[- ]?end|web develop|développeur (?:web|full|front|back)", r["title"] or "", re.I)
    ) and not re.search(r"\b(ios|android|swift|kotlin|embedded|firmware|c\+\+|unity|unreal|game|security|devops)\b", r["title"] or "", re.I)
    unclear_ok = cm["unclear"] and (webdev_title or generic_dev_title(r["title"]))
    if (cm["unclear"] and not unclear_ok) or (not cm["unclear"] and cm["pct"] < (40 if junior else MIN_CV_MATCH)):
        return f"low CV match ({'unclear' if cm['unclear'] else str(cm['pct']) + '%'})"
    if no_description(r):
        return "no description: only the title is known, so it cannot be judged"
    return None


STRETCH_WEB = re.compile(
    r"full[- ]?stack|front[- ]?end|back[- ]?end|\bweb\b|software (?:engineer|developer)|développeur|developpeur|\bdeveloper\b", re.I
)
STRETCH_OFF = re.compile(
    r"c\+\+|embedded|firmware|mechani|electric|civil|geolog|quality|cyber|security|devops|\bdata\b|\bml\b|\bai\b|robot|\bmobile\b|\bios\b|android|sap |abap|test|consult|hil\b|controls|aocs|computer vision|cloud|freelance",
    re.I,
)


def stretch_ok(r):
    """A web/software developer role that asks for about 2 years, with a strong CV match: worth showing as a separate 'stretch' tier instead of discarding."""
    t = r["title"] or ""
    cm = cvmatch.analyse(t, r["description"])
    return bool(STRETCH_WEB.search(t) and not STRETCH_OFF.search(t) and not cm["unclear"] and cm["pct"] >= 60 and location_ok(r["location"] or ""))


_FR_HINT = re.compile(
    r"\b(vous|nous|notre|votre|pour|avec|dans|des|les|une|est|sont|aux|chez|poste|équipe|mission|expérience|développeur|développeuse|ingénieur|entreprise|nos|vos|être|sur|h/f|f/h|cdi|cdd)\b",
    re.I,
)
_EN_HINT = re.compile(r"\b(the|and|you|your|our|with|for|will|are|team|experience|we|is|of|to|in)\b", re.I)


def looks_french(text):
    s = (text or "")[:3000]
    fr, en = len(_FR_HINT.findall(s)), len(_EN_HINT.findall(s))
    return (fr >= 8 and fr > 1.2 * en) or (len(s) < 900 and fr >= 3 and fr > 2 * en)  # short postings: fewer words to count


WORKDAY_URL = re.compile(r"myworkdayjobs\.com", re.I)
WORKDAY_MIN_SCORE = 75
