"""Prefill mode: open an application form, fill what answers.yaml covers, highlight the rest, and STOP before Submit.

Safety rules built in:
  - never ticks consent / privacy / terms checkboxes (your decision)
  - answers age, gender, date of birth and nationality from answers.yaml; never fills ethnicity, disability, veteran status, religion or orientation
  - free-text questions ("why us", "tell us about a project") get a DRAFT built only from your CV facts and the posting, shown in blue for you to read and edit;
    drafts that fail the fact-check are left empty and highlighted red
  - never touches a CAPTCHA and never clicks Submit; you do that
"""

import re
from pathlib import Path

from settings import ANSWERS as ANS, PROFILE

# fmt: off
COUNTRY_HINTS = {"australia": ("australia", "sydney", "melbourne", "brisbane", "adelaide", "canberra", "perth, wa", "gold coast"), "germany": (
    "germany", "deutschland", "berlin", "munich", "münchen", "hamburg", "frankfurt", "köln", "cologne", "stuttgart", "düsseldorf",
    "freiburg", "bonn", "leipzig", "dresden", "hannover", "karlsruhe"), "netherlands": ("netherlands", "amsterdam", "rotterdam", "utrecht",
    "eindhoven", "the hague"), "france": ("france", "paris", "lyon", "toulouse", "marseille", "bordeaux", "nantes", "lille"), "finland": (
    "finland", "helsinki", "espoo", "tampere"), "belgium": ("belgium", "brussels", "antwerp", "ghent", "leuven"), "sweden": ("sweden",
    "stockholm", "gothenburg", "göteborg", "malmö", "uppsala"), "uk": ("united kingdom", "england", "scotland", "wales", "london",
    "manchester", "oxford", "cambridge", "edinburgh", "bristol", "leeds", "birmingham", "glasgow", ", gb", ", uk"), "ireland": ("ireland",
    "dublin", "cork", "galway", "limerick"), "spain": ("spain", "españa", "madrid", "barcelona", "valencia", "sevilla"), "italy": ("italy",
    "italia", "milano", "milan", "roma", "rome", "torino", "bologna"), "portugal": ("portugal", "lisbon", "lisboa", "porto"), "poland": (
    "poland", "polska", "warsaw", "warszawa", "krakow", "kraków", "wroclaw", "wrocław", "gdansk"), "luxembourg": ("luxembourg", "luxemburg",
    "windhof"), "austria": ("austria", "österreich", "vienna", "wien", "graz", "salzburg", "linz"), "switzerland": ("switzerland", "schweiz",
    "suisse", "zurich", "zürich", "geneva", "genève", "lausanne", "basel", "bern", "zug", "genf"), "norway": ("norway", "norge", "oslo",
    "bergen", "trondheim", "stavanger"), "denmark": ("denmark", "danmark", "copenhagen", "københavn", "aarhus", "odense"), "czechia": (
    "czech", "česk", "prague", "praha", "brno", "olomouc", "ostrava"), "qatar": ("qatar", "doha", "lusail", "al wakrah"), "saudi arabia": (
    "saudi", "riyadh", "jeddah", "dammam", "khobar", "neom", "ksa"), "uae": ("united arab emirates", "dubai", "abu dhabi", "sharjah",
    "ajman", ", ae", " uae", "uae "), }
# fmt: on
HEARD_WORDS = {
    "company_board": ("career", "company website", "website", "directly", "company"),
    "arbeitnow": ("job board", "arbeitnow", "other"),
    "jobtech": ("job board", "other", "arbetsförmedlingen", "platsbanken"),
    "landing": ("job board", "landing", "other"),
}

# --------------------------------------------------------------------------- field discovery (runs inside the page)
COLLECT_JS = r"""() => {
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const visible = el => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el); return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden'; };
  const labelOf = el => {
    if (el.getAttribute('aria-label')) return el.getAttribute('aria-label');
    if (el.id) { const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]'); if (l) return l.innerText; }
    const lb = el.getAttribute('aria-labelledby');
    if (lb) { const t = lb.split(' ').map(i => (document.getElementById(i) || {}).innerText || '').join(' '); if (t.trim()) return t; }
    let p = el.closest('label'); if (p) return p.innerText;
    p = el.closest('fieldset'); if (p && p.querySelector('legend')) return p.querySelector('legend').innerText;
    let n = el;
    for (let i = 0; i < 5 && n; i++) { n = n.parentElement; if (n) { const l = n.querySelector('label, legend, [class*=label]'); if (l && clean(l.innerText)) return l.innerText; } }
    return '';
  };
  const ctxOf = el => { let t = [], p = el; for (let i = 0; i < 4 && p; i++) { p = p.parentElement; if (p) t.push(clean(p.innerText).slice(0, 100)); } return t.join(' | '); };
  let n = 0; const out = []; const seenRadio = new Set();
  document.querySelectorAll('[data-jb]').forEach(e => e.removeAttribute('data-jb'));
  const DLG = location.hostname.includes('linkedin.com') ? document.querySelector('[role=dialog]') : null;   // LinkedIn Easy Apply is a pop-up: ignore the search box and everything behind it
  document.querySelectorAll('input, textarea, select').forEach(el => {
    const type = (el.type || '').toLowerCase();
    if (['hidden', 'submit', 'button', 'image', 'reset'].includes(type)) return;
    if (DLG && !DLG.contains(el)) return;
    if (type !== 'file' && !visible(el)) return;
    const required = el.required || el.getAttribute('aria-required') === 'true';
    if (type === 'radio') {
      if (seenRadio.has(el.name)) return; seenRadio.add(el.name);
      const group = [...document.querySelectorAll('input[type=radio]')].filter(r => r.name === el.name);
      const opts = group.map(r => { const id = ++n; r.setAttribute('data-jb', id); return {id, text: clean(labelOf(r)) || r.value}; });
      const fs = el.closest('fieldset');
      let q = fs && fs.querySelector('legend') ? clean(fs.querySelector('legend').innerText) : '';
      if (q.length < 5) {
        let anc = el; while (anc && !group.every(r => anc.contains(r))) anc = anc.parentElement;
        for (let i = 0; i < 3 && anc; i++, anc = anc.parentElement) {
          let t = clean(anc.innerText); opts.forEach(o => { t = t.split(o.text).join(' '); }); t = clean(t);
          if (t.length >= 5) { q = t.slice(0, 250); break; }
        }
      }
      out.push({kind: 'radio', label: q || clean(labelOf(el)), required, options: opts, ctx: ''});
      return;
    }
    const id = ++n; el.setAttribute('data-jb', id);
    if (type === 'file') {   // file inputs: use only the NEAREST text (a wrapper like "Resume/CV *"), never the whole form
      let fl = el.getAttribute('aria-label') || '';
      if (!fl && el.id) { const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]'); if (l) fl = l.innerText; }
      if (!fl && el.closest('label')) fl = el.closest('label').innerText;
      if (!clean(fl) || !/resume|cv\b|cover|lebenslauf|curriculum|autofill/i.test(fl)) {
        let first = '', p = el;
        for (let i = 0; i < 6 && p; i++) {
          p = p.parentElement; if (!p) break;
          const t = clean(p.innerText);
          if (t.length > 2 && t.length < 220) { if (!first) first = t; if (/resume|cv\b|cover|lebenslauf|curriculum|autofill/i.test(t)) { fl = t; break; } }
        }
        if (!clean(fl)) fl = first;
      }
      out.push({kind: 'file', id, type, label: clean(fl), required, options: [], ctx: '', value: ''});
      return;
    }
    let kind = 'text';
    if (type === 'file') kind = 'file';
    else if (type === 'checkbox') kind = 'checkbox';
    else if (el.tagName === 'SELECT') kind = 'select';
    else if (el.tagName === 'TEXTAREA') kind = 'textarea';
    else if (el.getAttribute('role') === 'combobox' || /select__input/.test(el.className || '') || el.getAttribute('aria-haspopup') === 'listbox') kind = 'combobox';
    const options = kind === 'select' ? [...el.options].map(o => clean(o.text)) : [];
    out.push({kind, id, type, label: clean(labelOf(el)), required, options, ctx: ctxOf(el), value: el.value || '', maxlength: el.maxLength > 0 ? el.maxLength : 0});
  });
  // Yes/No toggle buttons (Ashby style): a parent holding exactly a Yes and a No button
  const pairs = [];
  document.querySelectorAll('button').forEach(b => {
    if (!/^(yes|no)$/i.test(clean(b.innerText))) return;
    const par = b.parentElement; if (!par || pairs.includes(par)) return;
    const bs = [...par.querySelectorAll(':scope > button')].map(x => clean(x.innerText).toLowerCase());
    if (bs.includes('yes') && bs.includes('no')) pairs.push(par);
  });
  pairs.forEach(par => {
    const id = ++n; par.setAttribute('data-jb', id);
    let best = par, p = par.parentElement;
    while (p && p !== document.body) {
      const otherPairs = pairs.filter(x => x !== par && p.contains(x)).length;
      const controls = p.querySelectorAll('input:not([type=hidden]):not([type=checkbox]):not([type=radio]), textarea, select').length;
      if (otherPairs > 0 || controls > 0) break;
      best = p; p = p.parentElement;
    }
    out.push({kind: 'yesno', id, label: clean(best.innerText).replace(/\b(yes|no)\b/gi, '').replace(/\s+/g, ' ').trim().slice(0, 300), required: true, options: ['Yes', 'No'], ctx: ''});
  });
  return out;
}"""

MARK_JS = r"""(marks) => {
  const colors = {filled: '#16a34a', draft: '#2563eb', draft_check: '#f59e0b', flag_required: '#dc2626', flag_optional: '#f59e0b'};
  marks.forEach(m => { const el = document.querySelector('[data-jb="' + m.id + '"]'); if (!el) return;
    const t = el.type === 'file' || el.type === 'checkbox' || el.type === 'radio' ? (el.closest('label, div') || el) : el;
    t.style.outline = '3px solid ' + colors[m.state]; t.style.outlineOffset = '2px'; });
  let b = document.getElementById('jobbot-banner');
  if (!b) { b = document.createElement('div'); b.id = 'jobbot-banner'; document.body.appendChild(b); }
  b.style.cssText = 'position:fixed;top:0;left:0;right:0;z-index:2147483647;background:#111827;color:#fff;font:14px/1.4 system-ui;padding:8px 14px;pointer-events:none;';
  b.innerText = 'jobbot prefilled the green fields. BLUE = a draft answer, read and edit it. RED = needs you. Read every answer, tick consent boxes yourself, solve any captcha, then click Submit.';
}"""


# --------------------------------------------------------------------------- answers
def country_of(location):
    loc = (location or "").lower()
    for country, words in COUNTRY_HINTS.items():
        if any(w in loc for w in words):
            return country
    return None


def resolve(token, job):
    """Turn a rule value into the actual text for this job."""
    if token == "__salary__":
        import salary  # the posting's own figure if it states one, else the country's junior pay adjusted for the role

        base = (ANS.get("salary_base") or {}).get(country_of(job["location"]))
        return salary.expectation(job, tuple(base) if base else None, ANS["salary"]["default"])
    if token == "__headline__":  # the same headline the tailored CV shows for THIS posting (set by cmd_apply), not one fixed line
        return (job.get("_headline") if hasattr(job, "get") else None) or ANS["applicant"]["headline"]
    if token == "__today__":  # available now: today's date in the ISO form a date picker accepts
        import datetime

        return datetime.date.today().isoformat()
    if token == "__stacks__":  # 'Which technology stacks have you worked with?': listed from the CV, per employer, no model involved
        return ". ".join(f"{e.get('short') or e['id']}: {e['stack']}" for e in PROFILE.get("experience", [])) + "."
    if token == "__how_heard__":
        src = (job["source"] or "").split(":")[0]
        key = src if src in ANS["how_heard"] and src not in ("company_board", "default") else "company_board"
        return ANS["how_heard"].get(key, ANS["how_heard"]["default"])
    if token.startswith("edu_"):
        idx = job.get("_edu_idx", 0)
        entries = ANS["education"]
        return entries[idx].get(token[4:]) if idx < len(entries) else None
    if token in ANS["applicant"]:
        return ANS["applicant"][token]
    return ANS.get(token, token)


# --------------------------------------------------------------------------- years of experience (computed from profile.yaml dates, never guessed)
# fmt: off
MONTHS = {m: i + 1 for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
    "november", "december"])}
# fmt: on
# skill -> regexes that count as experience with it, per qualifier ('any' when the question names no side)
SKILL_ALIASES = {
    "react": {"any": [r"react(?!\s*native)", r"next\.js"], "frontend": [r"react(?!\s*native)", r"next\.js"]},
    "react native": {"any": [r"react\s*native"]},
    "typescript": {"any": [r"typescript", r"nestjs"], "backend": [r"nestjs"], "frontend": [r"next\.js\s*\+\s*typescript", r"angular"]},
    "javascript": {"any": [r"javascript", r"node\.js", r"nestjs", r"next\.js", r"react", r"angular"]},
    "python": {"any": [r"python", r"django", r"celery"]},
    "django": {"any": [r"django"]},
    "angular": {"any": [r"angular"]},
    "nestjs": {"any": [r"nestjs"]},
    "next.js": {"any": [r"next\.js"]},
    "java": {"any": [r"java(?!script)", r"spring boot"]},
    "spring": {"any": [r"spring boot"]},
    "flutter": {"any": [r"flutter"]},
    "node": {"any": [r"node\.js", r"nestjs", r"express"]},
    "node.js": {"any": [r"node\.js", r"nestjs", r"express"]},
    "postgresql": {"any": [r"postgres"]},
    "sql": {"any": [r"postgres", r"sql"]},
    "docker": {"any": [r"docker"]},
    "redis": {"any": [r"redis"]},
    "nginx": {"any": [r"nginx"]},
    "mqtt": {"any": [r"mqtt", r"emqx"]},
    "ros2": {"any": [r"ros2"]},
}
TOTAL_WORDS = re.compile(
    r"total|overall|software industry|in the industry|in software|in it\b|in tech|of (?:professional )?experience\??\s*$|software (?:engineering|development)|programming experience",
    re.I,
)
YEARS_Q = re.compile(
    r"(?:total )?years? of (?:professional |commercial |hands-on |relevant |work )*experience|how many years|years of (?:professional |commercial )?\w+ experience",
    re.I,
)


def _month_index(text):
    m = re.search(r"([A-Za-z]+)\s+(\d{4})", text or "")
    return int(m.group(2)) * 12 + MONTHS.get(m.group(1).lower(), 1) if m else None


def _spans():
    """[(start_month, end_month, evidence_text)] per professional experience, end inclusive."""
    out = []
    for e in PROFILE.get("experience", []):
        parts = [x for x in re.split(r"\s*--\s*|\s+-\s+|\s+to\s+", e.get("dates", "")) if x]
        a = _month_index(parts[0]) if parts else None
        b = _month_index(parts[-1]) if parts else None
        if a and b:
            out.append((a, b, (e.get("stack", "") + " " + " ".join(x["text"] for x in e.get("bullets", []))).lower()))
    return out


def years_answer(question, kind="text"):
    """The honest number of years for a 'years of experience (with X)' question, from the CV dates; None if the question is not of that kind."""
    q = (question or "").strip()
    if not YEARS_Q.search(q):
        return None
    qualifier = "backend" if re.search(r"back-?end|server", q, re.I) else "frontend" if re.search(r"front-?end|ui\b", q, re.I) else "any"
    m = re.search(
        r"(?:with|in|using|of)\s+([A-Za-z][\w.+#]*(?:\s+(?:Native|\.js|Boot))?)\s*[?.*]*\s*(?:\(.*\))?\s*$", re.sub(r"\*", "", q).strip(), re.I
    )
    skill = m.group(1).lower() if m else ""
    spans = _spans()
    if (
        not skill
        or skill in ("industry", "software", "it", "tech", "engineering", "development")
        or (TOTAL_WORDS.search(q) and skill not in SKILL_ALIASES)
    ):
        months = sum(b - a + 1 for a, b, _ in spans)
    else:
        al = SKILL_ALIASES.get(skill, {}).get(qualifier) or SKILL_ALIASES.get(skill, {}).get("any") or [re.escape(skill)]
        months = sum(b - a + 1 for a, b, ev in spans if any(re.search(p, ev) for p in al))
    years = round(months / 12, 1)
    num = str(int(years)) if years == int(years) else str(years)
    if kind == "textarea":
        return (
            f"{num} years (about {months} months, professional, during internships)"
            if months
            else "0 years of professional experience; I have not used it in a job yet"
        )
    return num


# A question asking for a GitHub link gets the link, even when its wording also mentions projects ('tell us' / 'describe' questions still need your own words).
GITHUB_LINK = re.compile(r"^(?!\s*(?:tell|describe|why|how|what)\b).*?(?:(?:link|url)\b[^.?]{0,40}git ?hub|git ?hub (?:profile|link|url)\b)", re.I)


def birth_date(iso, field):
    """Date of birth in the format the field asks for: a date picker takes year-month-day, a text box day/month/year unless its label says otherwise."""
    y, m, d = iso.split("-")
    label = (field.get("label") or "").lower()
    if field.get("type") == "date" or re.search(r"(?:yyyy|aaaa|jjjj)\W(?:mm)\W", label):
        return iso
    if re.search(r"mm\W?dd\W?yy", label):
        return f"{m}/{d}/{y}"
    sep = re.search(r"(?:dd|jj|tt)([./-])mm", label)
    return (sep.group(1) if sep else "/").join((d, m, y))


def decide(field, job):
    """-> ('fill', text) | ('yesno', 'yes'|'no') | ('flag', reason) | ('skip', reason)"""
    label = (field["label"] or "").lower()
    never, needs = re.compile(ANS["never_fill"], re.I), re.compile(ANS["needs_you"], re.I)
    if field["kind"] == "checkbox":
        return ("skip", "consent/checkbox: yours to tick")
    if field["kind"] in ("text", "textarea") and not never.search(label):
        yrs = years_answer(field["label"] or "", field["kind"])
        if yrs is not None:
            return ("fill", yrs)
        if re.search(
            r"technology stacks?|tech stacks?|which (?:technologies|programming languages|languages and frameworks|frameworks) (?:have you|do you)",
            field["label"] or "",
            re.I,
        ):
            return ("fill", resolve("__stacks__", job))  # listed from the CV, not written by the model
    if never.search(label):
        return ("skip", "personal/consent question: yours")
    if field["kind"] in ("text", "textarea") and GITHUB_LINK.search(label):
        return ("fill", ANS["applicant"]["github"])
    if needs.search(label) and field["kind"] in ("textarea", "text", "combobox"):
        return ("flag", "needs your own words")
    # Match the rules against the question sentence only: the explanatory text under a question often mentions other topics
    # (e.g. an 'authorized to work' question that talks about sponsorship in its small print).
    q = label.split("?")[0] + "?" if "?" in label[:300] else label[:200]
    for rule in ANS["rules"]:
        if re.search(rule["when"], q, re.I):
            if "yesno" in rule:
                return ("yesno", rule["yesno"])
            val = resolve(rule["value"], job)
            if rule["value"] == "__today__" and field.get("type") != "date":
                val = ANS["notice_period"]  # a date picker gets today's date; a text box gets 'Immediately available'
            if val in (None, ""):
                return ("flag", "no answer on file (see answers.yaml)")
            if rule["value"] == "__dob__":
                val = birth_date(ANS["applicant"]["date_of_birth"], field)
            return ("fill", str(val))
    return ("flag", "no rule for this question")


def pick_age(texts, age):
    """The option whose range holds the age: '20-29', '18 to 24', 'Under 25', '25+', '55 and over'. Narrowest range wins; None if nothing fits."""
    best, best_width = None, 10**6
    for t in texts:
        s = t.lower().replace("–", "-").replace("—", "-")
        m = re.search(r"(\d{2})\s*(?:-|to|and)\s*(\d{2})", s)
        lo = hi = None
        if m:
            lo, hi = int(m.group(1)), int(m.group(2))
        else:
            m = re.search(r"(?:under|below|less than|younger than|up to|<)\s*(\d{2})", s)
            if m:
                lo, hi = 0, int(m.group(1)) - 1
            else:
                m = re.search(
                    r"(\d{2})\s*\+|(?:over|above|older than|more than|>)\s*(\d{2})|(\d{2}).{0,12}(?:or older|and over|and above|or more)", s
                )
                if m:
                    lo, hi = int(next(g for g in m.groups() if g)), 150
        if lo is not None and lo <= age <= hi and hi - lo < best_width:
            best, best_width = t, hi - lo
    return best


def pick_option(options, wanted):
    """Best option text for the wanted answer, or None."""
    w = wanted.lower().strip()
    texts = [o if isinstance(o, str) else o["text"] for o in options]
    for t in texts:
        if t.lower().strip() == w:
            return t
    if w == "need_permit":  # multiple-choice work-permit question: pick the option that says 'I need a permit / sponsorship'
        need = re.compile(r"ben[öo]tige|brauche|need|require|besoin|n[ée]cessite|sponsor|unterst[üu]tz|support", re.I)
        has = re.compile(
            r"uneingeschr|unbefristet|unrestricted|no restriction|citizen|staatsb[üu]rger|befristet|arbeitgebergebunden|employer[- ]?(?:bound|specific|tied)|sans restriction|citoyen|already|bereits|valid|g[üu]ltig",
            re.I,
        )
        for t in texts:
            if need.search(t) and not has.search(t.split("\n")[0]):
                return t
        return None
    if w == "0":  # current salary: only an option that really starts at zero, never any number containing a 0
        return next(
            (t for t in texts if re.match(r"\s*(?:(?:[€$£]|eur|usd|gbp)\s*)?0(?![\d.,])|\s*(?:none\b|not (?:currently )?employed|n/?a\b)", t, re.I)),
            None,
        )
    if w.isdigit() and 10 <= int(w) <= 99:  # an age: choose the range that contains it
        return pick_age(texts, int(w))
    if w == "male":  # never match "Female" / "Woman" by substring
        for t in texts:
            if t.lower().strip() in ("male", "man", "cis man", "cisgender male", "cisgender man"):
                return t
        for t in texts:
            if re.match(r"^(male|man)\b", t.lower().strip()):
                return t
        return None
    if w in ("yes", "no"):
        for t in texts:
            if re.match(rf"^{w}\b", t.lower().strip()):
                return t
        return None
    for t in texts:
        if w in t.lower():
            return t
    if w == ANS["applicant"]["nationality"].lower():  # a nationality list may name the country instead
        return next((t for t in texts if ANS["applicant"]["country"].lower() in t.lower()), None)
    parts = [p.strip() for p in w.split(",") if p.strip()]
    if len(parts) > 1:  # "Dakar, Senegal" vs "Dakar, Dakar Region, Senegal": every part must appear
        for t in texts:
            if all(p in t.lower() for p in parts):
                return t
    for key, words in HEARD_WORDS.items():
        if wanted == ANS["how_heard"].get(key):
            for word in words:
                for t in texts:
                    if word in t.lower():
                        return t
    return None


# --------------------------------------------------------------------------- doing things in the page
def application_url(job):
    url, src = job["url"], (job["source"] or "")
    if src == "arbeitnow" and not url.split("?")[0].rstrip("/").endswith("/apply"):
        return url.split("?")[0].rstrip("/") + "/apply"  # Arbeitnow's /apply redirects straight to the employer's own application page
    if src.startswith("ashby") and "/application" not in url:
        return url.split("?")[0].rstrip("/") + "/application"
    if src.startswith("greenhouse") and "greenhouse.io" not in url:
        # Company-hosted pages (example.com/jobs?gh_jid=...) load the form through a script that often fails in an automated browser.
        # Greenhouse's own embed page holds the same form directly.
        m = re.search(r"gh_jid=(\d+)|/(\d+)(?:/|\?|$)", url)
        if m:
            return f"https://job-boards.greenhouse.io/embed/job_app?for={src.split(':')[1]}&token={m.group(1) or m.group(2)}"
    return url


EXTERNAL_LINK = re.compile(r"extern|external|ansök här|apply (?:on|via|at) |hae (?:paikkaa|työpaikkaa)|siirry hakemaan|työnantajan", re.I)
# links that job boards (Duunitori, Arbeitnow, Jooble, Reed, ...) use to hand you over to the employer's own application page carry the board's name in a tracking parameter
BOARD_REF = re.compile(
    r"[?&](?:utm_source|ref|source|utm_medium)=(?:[^&]*)(?:duunitori|jooble|adzuna|reed|eures|nofluffjobs|relocate|landing|arbeitnow|jobtech|platsbanken|workable|linkedin|indeed|glassdoor)",
    re.I,
)
APPLY_BUTTON = re.compile(
    r"^\s*(?:apply(?: for this (?:job|position|role)| to this (?:job|position|role)| now| here| online)?|ansök(?: nu| här)?|postuler(?: à (?:cette|l'|l’)\w*(?: offre)?| maintenant)?|candidater|je postule|jetzt bewerben|(?:auf|für) diese stelle bewerben|online bewerben|bewerben|solliciteer(?: nu)?|submit (?:your )?application)\s*$",
    re.I,
)
COOKIE_REJECT = re.compile(
    r"^\s*(?:reject(?: all| non-essential)?|decline(?: all)?|deny(?: all)?|refuse(?: all)?|tout refuser|refuser(?: tout)?|continuer sans accepter|only (?:necessary|essential)(?: cookies)?|(?:use )?(?:necessary|essential)(?: cookies)? only|alle ablehnen|ablehnen|nur (?:notwendige|erforderliche|essenzielle)(?: cookies)?|no,? thanks|weigeren|alles weigeren)\s*$",
    re.I,
)


def dismiss_cookies(page):
    """Cookie banners cover the Apply button. Decline non-essential cookies (the privacy-preserving choice) so the page can be used; never accepts."""
    for _ in range(2):
        clicked = False
        for role in ("button", "link"):
            try:
                btn = page.get_by_role(role, name=COOKIE_REJECT).first
                if btn.count() and btn.is_visible():
                    btn.click(timeout=4000)
                    page.wait_for_timeout(700)
                    clicked = True
                    break
            except Exception:
                pass
        if not clicked:
            break


def follow_external(page):
    """Job-board ads (Platsbanken: 'Ansök via extern webbplats') link out to the employer's own application page: go there."""
    for a in page.query_selector_all("a[href]"):
        try:
            txt, href = (a.inner_text() or "").strip(), a.evaluate("e => e.href") or ""
        except Exception:
            continue
        same_site = re.sub(r"^https?://([^/]+).*", r"\1", href) == re.sub(r"^https?://([^/]+).*", r"\1", page.url)
        if (
            (EXTERNAL_LINK.search(txt) or (BOARD_REF.search(href) and not same_site))
            and not href.startswith(("mailto:", "javascript:"))
            and "arbetsformedlingen.se" not in href
        ):
            page.goto(href, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(1500)
            return True
    return False


APPLY_BUTTON = re.compile(
    APPLY_BUTTON.pattern
    + r"|^\s*(?:hae(?:\s+(?:tätä|tähän))?\s*(?:työ)?paikkaa|hae työpaikkaa|hae nyt|hae tästä|siirry hakemaan|aplicar(?:\s+ahora)?|solicitar(?:\s+ahora)?|candidati(?:\s+ora)?)\s*$",
    re.I,
)


FORM_FIELDS = (
    "input[type=email]:visible, input[type=tel]:visible, input[type=text]:visible, input:not([type]):visible, textarea:visible, input[type=file]"
)


def wait_form(page, timeout_ms):
    """Wait until real form fields are on the page. (A plain 'any input' check is fooled by hidden cookie-banner checkboxes.)"""
    waited = 0
    while waited <= timeout_ms:
        try:
            if page.locator(FORM_FIELDS).count() >= 2:
                return
        except Exception:
            pass
        page.wait_for_timeout(500)
        waited += 500
    raise TimeoutError("no application form fields appeared")


CHALLENGE = re.compile(
    r"captcha-delivery|datadome|cdn-cgi/challenge|challenges\.cloudflare|just a moment|performing security verification|verify you are (?:a )?human|px-captcha|perimeterx|are you a robot",
    re.I,
)


def challenge_present(ctx):
    """True if any open tab shows a bot-protection wall (DataDome, Cloudflare, PerimeterX ...). Those must be solved by you, in a browser with nothing attached."""
    for pg in list(ctx.pages):
        try:
            if pg.is_closed():
                continue
            if any(CHALLENGE.search(f.url or "") for f in pg.frames):
                return True
            if CHALLENGE.search(pg.title() or "") or CHALLENGE.search((pg.inner_text("body", timeout=2000) or "")[:500]):
                return True
        except Exception:
            continue
    return False


def enter_pressed():
    """True if Enter was pressed in this terminal since the last check (Windows). Does not block and leaves no stray keystrokes behind."""
    try:
        import msvcrt
    except ImportError:
        return False
    hit = False
    while msvcrt.kbhit():
        if msvcrt.getwch() in (chr(13), chr(10)):
            hit = True
    return hit


def wait_for_form(ctx, seconds=180, log=print):
    """The automatic route to the form failed (a security check, an unknown apply button, a login ...). Keep watching ALL open tabs while you click through by hand and
    return the first tab that shows a real application form, once it has stopped loading. None if nothing appeared."""
    import time

    deadline, announced = time.time() + seconds, False
    while time.time() < deadline:
        for pg in reversed(list(ctx.pages)):
            try:
                if pg.is_closed() or pg.url in ("", "about:blank"):
                    continue
                if pg.locator(FORM_FIELDS).count() >= 2:
                    if not announced:
                        log("  form found, filling it ...")
                        announced = True
                    settle(pg, 8000)
                    if pg.locator(FORM_FIELDS).count() >= 2:
                        return pg
            except Exception:
                continue
        if enter_pressed():
            return None  # you pressed Enter: stop waiting
        time.sleep(1.5)
    return None


def live_page(page):
    """The page itself if it is still open; otherwise the newest open tab of the same browser (redirect tabs sometimes close themselves)."""
    try:
        if not page.is_closed():
            return page
        open_pages = [p for p in page.context.pages if not p.is_closed()]
        return open_pages[-1] if open_pages else page
    except Exception:
        return page


def settle(page, max_ms=12000):
    """Wait until the page has stopped redirecting: network quiet and the URL unchanged for ~2 s."""
    try:
        page.wait_for_load_state("networkidle", timeout=8000)
    except Exception:
        pass
    last, stable, waited = page.url, 0, 0
    while waited < max_ms and stable < 2000:
        page.wait_for_timeout(500)
        waited += 500
        if page.url == last:
            stable += 500
        else:
            last, stable = page.url, 0
    try:
        page.wait_for_load_state("domcontentloaded", timeout=5000)
    except Exception:
        pass


def _click(btn):
    """Click with fallbacks: normal, forced (a transparent overlay may sit on top), then a script click."""
    for kw in ({"timeout": 6000}, {"timeout": 4000, "force": True}):
        try:
            btn.click(**kw)
            return True
        except Exception:
            pass
    try:
        btn.evaluate("e => e.click()")
        return True
    except Exception:
        return False


def click_apply(page):
    """Click an 'Apply' link/button that reveals or opens the form. True if something was clicked."""
    dismiss_cookies(page)
    for role in ("link", "button"):
        btn = page.get_by_role(role, name=APPLY_BUTTON).first
        if btn.count() and _click(btn):
            return True
    btn = page.get_by_text(APPLY_BUTTON).first
    if btn.count() and _click(btn):
        return True
    return False


EASY_APPLY = re.compile(r"^\s*easy apply\b", re.I)
EASY_NEXT = re.compile(r"^\s*(?:next|continue(?: to next step)?)\s*$", re.I)


def linkedin_logged_in(ctx):
    """True once the browser holds a LinkedIn sign-in. Only the cookie's NAME is looked at, never its value."""
    try:
        return any(c["name"] == "li_at" for c in ctx.cookies("https://www.linkedin.com"))
    except Exception:
        return False


def linkedin_open(page, url, log=print):
    """LinkedIn job page. You sign in yourself in this browser window (the tool never sees or types your password; the sign-in is remembered in the tool's browser profile).
    Returns the page if 'Easy Apply' was clicked and its pop-up is open; None if the job applies on the employer's site (the normal route then clicks 'Apply').
    """
    import time

    ctx = page.context
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    if not linkedin_logged_in(ctx):
        log("  LinkedIn needs you signed in: sign in in the browser window now (waiting up to 5 minutes) ...")
        deadline = time.time() + 300
        while time.time() < deadline and not linkedin_logged_in(ctx):
            time.sleep(2)
        if not linkedin_logged_in(ctx):
            raise TimeoutError("not signed in to LinkedIn")
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
    settle(page, 6000)
    for role in ("button", "link"):
        btn = page.get_by_role(role, name=EASY_APPLY).first
        if btn.count() and _click(btn):
            for _ in range(10):
                page.wait_for_timeout(700)
                if page.locator("[role=dialog]").count():
                    return page
            break
    return None


def easy_apply(page, job, paths, drafter=None):
    """Fill the Easy Apply pop-up step by step. Moves on with 'Next' only while every required field was filled; stops at 'Review' / 'Submit application' (never clicked: you check and submit)."""
    report = []
    for _ in range(10):
        page.wait_for_timeout(1500)
        step = _prefill_once(page, job, paths, drafter)
        report += step
        dlg = page.locator("[role=dialog]").first
        nxt = dlg.get_by_role("button", name=EASY_NEXT).first
        if not (nxt.count() and nxt.is_visible()):
            break
        if any(r[0] == "flag" for r in step):
            break  # something here needs you: fill it, then click Next yourself
        if not _click(nxt):
            break
    return report


def open_form(page, url):
    """Open the application page and get to the real form: follows external links, 'Apply' buttons, iframes and links that open a NEW TAB.
    Returns the page that holds the form (not always the one passed in)."""
    ctx = page.context
    opened = []

    def on_page(new):
        opened.append(new)

    ctx.on("page", on_page)
    try:
        if "linkedin.com/jobs/view" in url:
            easy = linkedin_open(page, url)
            if easy:
                return easy  # the Easy Apply pop-up is open on this page
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(1500)
        dismiss_cookies(page)
        found = False
        for hop in range(5):
            page = live_page(page)
            if "arbetsformedlingen.se" in page.url:
                page.wait_for_timeout(2500)
                if follow_external(page):
                    continue
            try:
                wait_form(page, 9000 if hop == 0 else 6000)
                found = True
                break
            except Exception:
                pass
            if hop == 0 and "job-boards.greenhouse.io/embed" in url:  # the board may be hosted in the EU region
                page.goto(url.replace("job-boards.greenhouse.io", "job-boards.eu.greenhouse.io"), wait_until="domcontentloaded", timeout=60000)
                continue
            fr = None
            for _ in range(8):  # the embedded form's iframe can appear a few seconds after the page
                fr = page.query_selector("iframe[src*='greenhouse.io']")
                if fr and fr.get_attribute("src"):
                    break
                page.wait_for_timeout(700)
            if fr and fr.get_attribute("src"):
                page.goto(fr.get_attribute("src"), wait_until="domcontentloaded", timeout=60000)
                continue
            before = len(opened)
            if click_apply(page):
                page.wait_for_timeout(2500)
                if len(opened) > before:  # the click opened a new tab: continue there
                    alive = [p for p in opened[before:] if not p.is_closed()]
                    page = alive[-1] if alive else live_page(page)
                    try:
                        page.wait_for_load_state("domcontentloaded", timeout=30000)
                    except Exception:
                        pass
                    try:
                        page.bring_to_front()
                    except Exception:
                        pass
                else:
                    page = live_page(page)
                continue
            if follow_external(page):
                continue
            break
        if not found:
            wait_form(page, 8000)
        settle(page)  # late redirects (e.g. ?promotion=... links) would wipe anything we type
        wait_form(page, 6000)
        return page
    finally:
        try:
            ctx.remove_listener("page", on_page)
        except Exception:
            pass


COVER_FIELD = re.compile(r"cover letter|motivation letter|lettre de motivation|anschreiben|personligt brev", re.I)
OTHER_OK = re.compile(
    r"school|university|degree|discipline|field of study|\bmajor\b", re.I
)  # education dropdowns where "Other" is the right fallback


def _wait_options(page, tries=9):
    """Visible option texts of the dropdown that is open now. Only VISIBLE options count (a phone country-code list can sit hidden in the same page),
    and async lists (Greenhouse loads schools and cities from a server) get a few seconds to arrive."""
    opts, texts = page.locator("[role=option]:visible"), []
    for i in range(tries):
        page.wait_for_timeout(450)
        texts = [t.strip() for t in opts.all_inner_texts()]
        if texts:
            break
        if i >= 3 and page.locator("text=/^No options$|^No results/").count():
            break  # "nothing matches" is only trusted after ~2 s: an old message can linger while a new search loads
    return opts, texts


def set_combobox(page, loc, want, label_hint=""):
    yn = (
        want.lower() in ("yes", "no", "male", "need_permit") or want.isdigit()
    )  # choose from the full list, no typing (the list may say 'Man' or '20-29')
    loc.click()
    if not yn:
        loc.fill("")
        typed = ANS["applicant"]["country"] if want == ANS["applicant"]["nationality"] else want  # many lists hold the country, not the nationality
        loc.type(typed.split(",")[0].strip()[:30] if "," in typed else typed[:12], delay=30)  # cities: search by the city name only
    opts, texts = _wait_options(page)
    best = pick_option(texts, want)
    if best is None and label_hint and OTHER_OK.search(label_hint):  # school/degree/discipline not in the list: choose "Other"
        loc.fill("")
        page.wait_for_timeout(300)
        loc.type("Other", delay=30)
        opts, texts = _wait_options(page)
        best = next((t for t in texts if t.lower().strip() == "other"), None) or next((t for t in texts if t.lower().startswith("other")), None)
    if best is None:
        page.keyboard.press("Escape")
        return False
    opts.nth(texts.index(best)).click()
    return True


def do_field(page, f, action, value, paths):
    """Perform one fill. Returns True if the field now holds an answer."""
    loc = page.locator(f'[data-jb="{f.get("id")}"]') if f["kind"] not in ("radio",) else None
    if f["kind"] in ("text", "textarea"):
        addr = re.match(r"\s*address", f.get("label") or "", re.I)  # Workable pre-fills the address from the IP location (a wrong city): ours wins
        if loc.input_value().strip() and not addr:
            return True  # never overwrite what the form already has
        if re.fullmatch(r"[\d.,\s]+", value or "") and (
            f.get("type") == "number" or re.search(r"\beur\b|€|betrag|amount|montant|bedrag", f.get("label") or "", re.I)
        ):
            value = re.sub(r"\D", "", value)  # an amount field: digits only ('52,000' -> '52000')
        loc.fill(value.capitalize() if value in ("yes", "no") else value)
        if addr:
            page.wait_for_timeout(900)
            opt = page.locator("[role=option]:visible").first
            if opt.count():
                opt.click()
        return True
    if f["kind"] == "select":
        best = pick_option(f["options"], value)
        if not best and OTHER_OK.search(f.get("label") or ""):  # degree/school/discipline not offered: "Other"
            texts = [o if isinstance(o, str) else o["text"] for o in f["options"]]
            best = next((t for t in texts if t.lower().strip() == "other"), None) or next(
                (t for t in texts if t.lower().strip().startswith("other")), None
            )
        if best:
            loc.select_option(label=best)
            return True
        return False
    if f["kind"] == "combobox":
        return set_combobox(page, loc, value, f["label"])
    if f["kind"] == "radio":
        best = pick_option(f["options"], value)
        if not best:
            return False
        opt = next(o for o in f["options"] if o["text"] == best)
        page.locator(f'[data-jb="{opt["id"]}"]').check(force=True)
        return True
    if f["kind"] == "yesno":
        page.locator(f'[data-jb="{f["id"]}"] > button', has_text=re.compile(rf"^\s*{value}\s*$", re.I)).first.click()
        return True
    return False


def upload(page, f, paths):
    ctx = f["label"].lower()
    if "autofill" in ctx or "auto-fill" in ctx:
        return None  # "upload your resume to autofill" widgets: skip, we fill fields ourselves
    if "cover" in ctx and paths.get("letter"):
        page.locator(f'[data-jb="{f["id"]}"]').set_input_files(str(paths["letter"]))
        return "cover letter"
    if re.search(r"resume|cv\b|curriculum|lebenslauf", ctx) and paths.get("cv"):
        page.locator(f'[data-jb="{f["id"]}"]').set_input_files(str(paths["cv"]))
        return "CV"
    return None


ADD_EDU_JS = r"""() => {
  const labels = [...document.querySelectorAll('label')].filter(l => /^\s*school/i.test(l.innerText));
  if (!labels.length) return -1;
  let n = labels[0];
  for (let i = 0; i < 10 && n; i++) {
    n = n.parentElement; if (!n) break;
    const b = [...n.querySelectorAll('button, a')].find(x => /add (another|more)|^\s*\+?\s*add/i.test(x.innerText || ''));
    if (b) { b.click(); return labels.length; }
  }
  return 0;
}"""


def add_education_blocks(page, wanted):
    """Greenhouse forms hold one education set; click 'Add another' until there is one set per entry in answers.yaml."""
    try:
        for _ in range(max(0, wanted - 1)):
            have = page.evaluate(r"() => [...document.querySelectorAll('label')].filter(l => /^\s*school/i.test(l.innerText)).length")
            if have == 0 or have >= wanted:
                return
            if not page.evaluate(ADD_EDU_JS):
                return
            page.wait_for_timeout(700)
    except Exception:
        pass


def _prefill_once(page, job, paths, drafter=None):
    """Fill the open form. Returns a report: list of (state, label, detail).
    drafter(job, question) -> text | None writes a draft for 'why us / tell us about' questions; drafts are filled in blue and must be read and edited by you.
    """
    add_education_blocks(page, len(ANS.get("education") or []))
    fields = page.evaluate(COLLECT_JS)
    report, marks = [], []
    edu_seen = {}
    cv_done = letter_done = False
    deduped = []
    for f in fields:  # consecutive fields with the same label are one question (dropdown + hidden helper)
        if deduped and f["label"] and f["label"] == deduped[-1]["label"] and f["kind"] != "radio":
            if f.get("type") == "tel" or (f["kind"] == "combobox" and deduped[-1]["kind"] != "combobox" and deduped[-1].get("type") != "tel"):
                deduped[-1] = f
            elif f["kind"] == "text" and deduped[-1]["kind"] == "combobox":
                deduped[-1][
                    "alt"
                ] = f  # e.g. a phone country-code dropdown sharing the label of the real text box: try the text box if the dropdown fails
            continue
        deduped.append(f)
    for f in deduped:
        label = f["label"] or f["ctx"][:50] or f["kind"]
        fid = f.get("id") or (f["options"][0]["id"] if f["kind"] == "radio" else None)
        try:
            if f["kind"] == "file":
                what = upload(page, f, paths)
                if what == "CV" and cv_done and not f["required"]:
                    continue
                if what:
                    cv_done |= what == "CV"
                    letter_done |= what == "cover letter"
                    report.append(("filled", label, f"uploaded {what}"))
                    marks.append({"id": fid, "state": "filled"})
                elif f["required"]:
                    report.append(("flag", label, "required file: upload it yourself"))
                    marks.append({"id": fid, "state": "flag_required"})
                continue
            if (
                f["kind"] == "textarea" and COVER_FIELD.search(f["label"] or "") and paths.get("letter")
            ):  # a text box for the cover letter: paste the letter
                txt = Path(paths["letter"]).parent / "letter.txt"
                loc = page.locator(f'[data-jb="{f["id"]}"]')
                if txt.exists() and not loc.input_value().strip():
                    loc.fill(txt.read_text(encoding="utf-8"))
                    report.append(("filled", label, "cover letter text"))
                    marks.append({"id": fid, "state": "filled"})
                    continue
            key = re.sub(r"[^a-z]", "", (f["label"] or "").lower())
            if re.match(
                r"^(school|degree|discipline|startdate|enddate)", key
            ):  # education fields: the Nth occurrence of a field belongs to the Nth education entry
                job["_edu_idx"] = edu_seen.get(key, 0)
                edu_seen[key] = edu_seen.get(key, 0) + 1
            action, value = decide(f, job)
            if action in ("fill", "yesno"):
                ok = do_field(page, f, action, value, paths)
                if not ok and f.get("alt"):
                    ok = do_field(page, f["alt"], action, value, paths)
                if ok:
                    report.append(("filled", label, value))
                    marks.append({"id": fid, "state": "filled"})
                    continue
                action, value = "flag", f"could not set '{value}'"
            if (
                action == "flag"
                and (
                    value == "needs your own words"
                    or (value == "no rule for this question" and f["kind"] == "textarea" and len(f["label"] or "") > 40)
                )
                and drafter
                and (f["kind"] == "textarea" or (f["kind"] == "text" and len(f["label"] or "") > 35 and f.get("type") != "number"))
            ):
                loc = page.locator(f'[data-jb="{f["id"]}"]')
                if not loc.input_value().strip():
                    draft, warn = drafter(
                        job,
                        (f["label"] or "")
                        + (
                            f" (max {f['maxlength']} characters)"
                            if f.get("maxlength") and not re.search(r"\d+\s*(?:characters|chars|words)", f["label"] or "", re.I)
                            else ""
                        ),
                    )
                    if draft:
                        loc.fill(draft)
                        report.append(("draft", label, (draft, warn) if warn else draft))
                        marks.append({"id": fid, "state": "draft_check" if warn else "draft"})
                        continue
            if action == "flag" or (action == "skip" and f["required"]):
                state = "flag_required" if f["required"] else "flag_optional"
                if f["required"] or action == "flag":
                    report.append(("flag", label, value))
                    marks.append({"id": fid, "state": state})
        except Exception as e:
            report.append(("flag", label, f"error: {str(e)[:60]}"))
            if fid:
                marks.append({"id": fid, "state": "flag_required"})
    page.evaluate(MARK_JS, marks)
    return report


def values_survived(page):
    """False if the page wiped what we typed (a late redirect or re-render): an email box exists and is empty, or no text field holds anything."""
    try:
        fields = page.evaluate(COLLECT_JS)
    except Exception:
        return False  # the page was navigating: certainly not settled
    texts = [f for f in fields if f["kind"] in ("text", "textarea")]
    if not texts:
        return True
    emails = [f for f in texts if f.get("type") == "email"]
    if emails:
        return all(f.get("value") for f in emails)
    return any(f.get("value") for f in texts)


def prefill(page, job, paths, drafter=None):
    """Fill the form, then check that the page kept the values; single-page apps sometimes redirect or re-render a moment later and wipe them. Refills up to 3 times."""
    page = live_page(page)
    if "linkedin.com" in page.url and page.locator("[role=dialog]").count():
        return easy_apply(page, job, paths, drafter)
    report = _prefill_once(page, job, paths, drafter)
    for _ in range(3):
        try:
            page = live_page(page)
            page.wait_for_timeout(3500)
            if values_survived(page):
                break
            settle(page)
            report = _prefill_once(page, job, paths, drafter)
        except Exception as e:  # the tab closed under us: carry on with whichever tab is still open
            if "closed" not in str(e).lower():
                raise
            page = live_page(page)
            if page.is_closed():
                break
    return report


def summarize(report):
    filled = [r for r in report if r[0] == "filled"]
    drafts = [r for r in report if r[0] == "draft"]
    flags = [r for r in report if r[0] == "flag"]
    print(f"  filled {len(filled)} field(s):")
    for _, label, detail in filled:
        print(f"     + {label[:55]:55s} -> {str(detail)[:45]}")
    if drafts:
        print(f"  DRAFTED for you ({len(drafts)}), shown in blue. Read and edit each one before submitting:")
        for _, label, text in drafts:
            warn = ""
            if isinstance(text, tuple):
                text, warn = text
            print(f"     ~ {label[:55]}")
            print(f"         {text[:240]}{'...' if len(text) > 240 else ''}")
            if warn:
                print(f"         !! CHECK THESE CLAIMS, the fact-check could not confirm them: {warn}")
    if flags:
        print(f"  NEEDS YOU ({len(flags)}), shown in red in the browser:")
        for _, label, detail in flags:
            print(f"     ! {label[:55]:55s}    {str(detail)[:45]}")
