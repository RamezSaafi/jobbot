"""Deterministic, posting-driven headline and summary for the tailored CV (English and French).

Nothing here is invented: every clause comes from `evidence` in profile.yaml, where each one restates a bullet, every technology is one of the profile's skills, and the choice of
WHAT to show is driven by the posting (job title weighs most), so two different postings give two different headlines and summaries. No LLM is involved,
so there is nothing to hallucinate and nothing to fact-check."""

import re

from settings import HOME, PROFILE

# ------------------------------------------------------------------ role family, from the JOB TITLE only
_FS = r"full[\s-]?stack|fullstack"
_MOB = r"mobile|android|\bios\b|flutter|react[\s-]native|app developer|application mobile|mobil"
_FRONT = r"front[\s-]?end|frontend|angular|\breact(?:\.?js)?\b(?![\s-]*native)|\bvue|\bui developer|web ?developer|développeu\w* web|integrat\w+ web|web ?entwickler|webentwickler"
_JAVA = r"\bjava\b(?!\s*script)"
_PY = r"\bpython\b|django"
_BACK = r"back[\s-]?end|backend|\bapi\b|\bnode(?:\.?js)?\b|\bphp\b|symfony|\.net\b|microservice|spring"
_JUNIOR = r"\bjunior\b|\bjr\b\.?|graduate|entry[\s-]level|trainee|early[\s-]career|new[\s-]grad|recent graduate|débutant|debutant|\bberufseinsteiger|\bnachwuchs|absolvent|\bnewcomer"
_ENGINEER = r"engineer|ingénieur|ingenieur|ingénieure"


def _low(s):
    return (s or "").lower().replace("\xa0", " ")


def family(title):
    """fullstack | frontend | backend | mobile | java | python | generic"""
    t = _low(title)
    f, b = bool(re.search(_FRONT, t)), bool(re.search(_BACK + "|" + _JAVA + "|" + _PY, t))
    if re.search(_FS, t) or (f and b):
        return "fullstack"
    if re.search(_MOB, t):
        return "mobile"
    if f:
        return "frontend"
    if re.search(_JAVA, t):
        return "java"
    if re.search(_PY, t):
        return "python"
    if re.search(_BACK, t):
        return "backend"
    return "generic"


# ------------------------------------------------------------------ which of the candidate's skills to name
# (skill, weight): a low weight means "only mention it when nothing better matches"
# fmt: off
WEIGHT = {"Git": 0.2, "HTML5": 0.3, "CSS3": 0.3, "Bootstrap": 0.4, "Tailwind CSS": 0.5, "JavaScript": 0.6, "Oracle SQL": 0.5, "i18n": 0.4,
    "JWT": 0.5, "RBAC": 0.5, "Nginx": 0.5, "Docker": 0.7, "Express.js": 0.6, "Nx": 0.3, "Authentik (SSO)": 0.5, "Celery": 0.6, "Node.js": 0.8,
    "Redis": 0.7, "EMQX": 0.5, "Supabase": 0.5, "Prisma": 0.7, "Cytoscape.js": 0.6}
# fmt: on
SHOW = {"Oracle SQL": "SQL", "Authentik (SSO)": "SSO"}
DEFAULT_SKILLS = PROFILE["default_skills"]


def ranked_skills(title, posting, all_skills, skill_re):
    """The candidate's skills the posting asks for, best first (mentioned in the title > mentioned often > mentioned once)."""
    t, p = _low(title), _low(posting)
    out = []
    for s in all_skills:
        pat = skill_re.get(s) or re.escape(s.lower())
        n = len(re.findall(pat, p))
        if not n:
            continue
        out.append((WEIGHT.get(s, 1.0) * (1 + 0.3 * min(n, 5) + (3 if re.search(pat, t) else 0)), s))
    out.sort(key=lambda x: -x[0])
    return [s for _, s in out]


def _join(items, lang):
    items = list(items)
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + (" et " if lang == "fr" else " and ") + items[-1]


# ------------------------------------------------------------------ the evidence the summary and the letter may cite
# id -> {project, tags, bonus, summary: {en, fr}, letter: {en, fr}}. tags: words in the posting that make it relevant; bonus: points per role family.
EVIDENCE = {e["id"]: e for e in PROFILE["evidence"]}


def pick_evidence(title, posting, fam):
    """The two achievements that fit the posting best, from two different projects when possible."""
    t, p = _low(title), _low(posting)
    scored = []
    for i, (k, e) in enumerate(EVIDENCE.items()):
        s = 0.0
        for tag in e["tags"].split("|"):
            try:
                if re.search(tag, p):
                    s += 1
                if re.search(tag, t):
                    s += 2
            except re.error:
                pass
        s += (e.get("bonus") or {}).get(fam, 0)
        scored.append((s, -i, k, e["project"]))
    scored.sort(reverse=True)
    first = scored[0]
    second = next((x for x in scored[1:] if x[3] != first[3]), scored[1])
    return [first[2], second[2]]


# ------------------------------------------------------------------ country (only Europe is named in the relocation sentence)
COUNTRIES = {  # key: (patterns in the location text, English "to ...", French "en/au/aux ...", french-speaking)
    "Australia": (
        ("australia", "sydney", "melbourne", "brisbane", "adelaide", "canberra", "perth, wa", "perth, australia", "gold coast"),
        "Australia",
        "en Australie",
        False,
    ),
    "France": (
        (
            "france",
            "paris",
            "lyon",
            "toulouse",
            "marseille",
            "bordeaux",
            "nantes",
            "lille",
            "rennes",
            "grenoble",
            "strasbourg",
            "montpellier",
            "nice",
            "sophia antipolis",
            "île-de-france",
            "ile-de-france",
        ),
        "France",
        "en France",
        True,
    ),
    "Germany": (
        (
            "germany",
            "deutschland",
            "allemagne",
            "berlin",
            "münchen",
            "munich",
            "hamburg",
            "frankfurt",
            "köln",
            "cologne",
            "stuttgart",
            "düsseldorf",
            "dresden",
            "leipzig",
            "nürnberg",
            "hannover",
            "bremen",
        ),
        "Germany",
        "en Allemagne",
        False,
    ),
    "Netherlands": (
        ("netherlands", "nederland", "amsterdam", "rotterdam", "the hague", "den haag", "utrecht", "eindhoven", "pays-bas", "delft"),
        "the Netherlands",
        "aux Pays-Bas",
        False,
    ),
    "Sweden": (
        ("sweden", "sverige", "stockholm", "göteborg", "gothenburg", "malmö", "malmo", "uppsala", "linköping", "suède"),
        "Sweden",
        "en Suède",
        False,
    ),
    "Finland": (("finland", "helsinki", "espoo", "tampere", "oulu", "finlande"), "Finland", "en Finlande", False),
    "Denmark": (("denmark", "copenhagen", "københavn", "aarhus", "danemark"), "Denmark", "au Danemark", False),
    "Norway": (("norway", "oslo", "bergen", "norvège"), "Norway", "en Norvège", False),
    "Belgium": (("belgium", "belgique", "brussels", "bruxelles", "antwerp", "ghent", "leuven", "liège"), "Belgium", "en Belgique", True),
    "Luxembourg": (("luxembourg",), "Luxembourg", "au Luxembourg", True),
    "Switzerland": (("switzerland", "suisse", "zurich", "zürich", "geneva", "genève", "lausanne", "basel", "bern"), "Switzerland", "en Suisse", True),
    "Austria": (("austria", "vienna", "wien", "graz", "autriche", "linz"), "Austria", "en Autriche", False),
    "Ireland": (("ireland", "dublin", "cork", "galway", "irlande"), "Ireland", "en Irlande", False),
    "Portugal": (("portugal", "lisbon", "lisboa", "porto", "braga"), "Portugal", "au Portugal", False),
    "Spain": (
        ("spain", "españa", "madrid", "barcelona", "valencia", "león", "leon", "sevilla", "espagne", "bilbao", "málaga"),
        "Spain",
        "en Espagne",
        False,
    ),
    "Italy": (("italy", "italia", "milano", "milan", "roma", "rome", "torino", "turin", "lombardia", "italie"), "Italy", "en Italie", False),
    "Poland": (
        ("poland", "polska", "warsaw", "warszawa", "kraków", "krakow", "wrocław", "wroclaw", "gdańsk", "gdansk", "poznań", "poznan", "pologne"),
        "Poland",
        "en Pologne",
        False,
    ),
    "Greece": (("greece", "athens", "thessaloniki", "attica", "grèce", "ελλάδα"), "Greece", "en Grèce", False),
    "Bulgaria": (("bulgaria", "sofia", "plovdiv", "varna", "bulgarie"), "Bulgaria", "en Bulgarie", False),
    "Czechia": (("czech", "prague", "praha", "brno", "tchéquie"), "Czechia", "en Tchéquie", False),
    "Estonia": (("estonia", "tallinn", "tartu", "estonie"), "Estonia", "en Estonie", False),
    "Latvia": (("latvia", "riga", "lettonie"), "Latvia", "en Lettonie", False),
    "Lithuania": (("lithuania", "vilnius", "kaunas", "lituanie"), "Lithuania", "en Lituanie", False),
    "Romania": (("romania", "bucharest", "cluj", "roumanie", "timișoara", "timisoara"), "Romania", "en Roumanie", False),
    "Hungary": (("hungary", "budapest", "hongrie"), "Hungary", "en Hongrie", False),
    "Croatia": (("croatia", "zagreb", "croatie"), "Croatia", "en Croatie", False),
    "Slovenia": (("slovenia", "ljubljana", "slovénie"), "Slovenia", "en Slovénie", False),
    "Slovakia": (("slovakia", "bratislava", "slovaquie"), "Slovakia", "en Slovaquie", False),
    "Malta": (("malta", "malte"), "Malta", "à Malte", False),
    "Cyprus": (("cyprus", "nicosia", "limassol", "chypre"), "Cyprus", "à Chypre", False),
    "UK": (
        ("united kingdom", "england", "scotland", "wales", "london", "manchester", "edinburgh", "birmingham", "bristol", "royaume-uni", " uk"),
        "the UK",
        "au Royaume-Uni",
        False,
    ),
}


def country_of(location):
    loc = " " + _low(location) + " "
    found = [
        k
        for k, (pats, *_rest) in COUNTRIES.items()
        if any((p in loc if len(p) > 4 or p.startswith(" ") else re.search(r"\b" + re.escape(p) + r"\b", loc)) for p in pats)
    ]
    return found[0] if len(found) == 1 else None  # several countries (or none): no country is named


def home_city(location):
    """The city when the job is in one of your home cities (profile.yaml: home.cities): no relocation and no work permit are involved. Otherwise None."""
    loc = _low(location)
    return next((c for c in HOME["cities"] if re.search(r"\b" + re.escape(c.lower()) + r"\b", loc)), None)


# ------------------------------------------------------------------ headline and summary
ROLE_EN = {
    "fullstack": "full-stack",
    "frontend": "front-end",
    "backend": "back-end",
    "mobile": "mobile",
    "java": "Java",
    "python": "Python",
    "generic": "software",
}
LABEL_EN = {
    "fullstack": "Full-Stack",
    "frontend": "Front-End",
    "backend": "Back-End",
    "mobile": "Mobile",
    "java": "Java",
    "python": "Python",
    "generic": "Software",
}
LABEL_FR = {
    "fullstack": "Full-Stack",
    "frontend": "Front-End",
    "backend": "Back-End",
    "mobile": "Mobile",
    "java": "Java",
    "python": "Python",
    "generic": "logiciel",
}


def compose(title, posting, lang, location, skill_re, profile_skills):
    """-> dict(headline, summary, family, skills, evidence)."""
    fam = family(title)
    all_skills = [s for v in profile_skills.values() for s in v]
    t_low = _low(title)
    junior = bool(re.search(_JUNIOR, t_low))
    engineer = bool(re.search(_ENGINEER, t_low))
    label_skill = {"java": "Java", "python": "Python"}.get(fam)
    hits = [s for s in ranked_skills(title, (title or "") + "\n" + (posting or ""), all_skills, skill_re) if s != label_skill]
    shown = lambda s: SHOW.get(s, s)
    # headline
    top2 = [shown(s) for s in hits[:2] if WEIGHT.get(s, 1.0) >= 0.5]
    if lang == "fr":
        noun = "Ingénieur" if engineer else "Développeur"
        head = f"{noun} {LABEL_FR[fam]}" + (" Junior" if junior else "")
    else:
        noun = "Engineer" if engineer else "Developer"
        head = f"{'Junior ' if junior else ''}{LABEL_EN[fam]} {noun}"
    if top2:
        head += " | " + ", ".join(top2)
    # sentence 1: role + the skills the posting asks for (topped up from the role's usual stack so there are at least two)
    s1 = [s for s in hits if WEIGHT.get(s, 1.0) >= 0.5][:3]
    for d in DEFAULT_SKILLS[fam]:
        if len(s1) >= 2:
            break
        if d not in s1 and d != label_skill:
            s1.append(d)
    s1 = [shown(s) for s in s1]
    # sentence 2: the two internship achievements that best match
    ev = pick_evidence(title, (title or "") + "\n" + (posting or ""), fam)
    clauses = [EVIDENCE[k]["summary"][lang] for k in ev]
    # sentence 3: relocation and availability (a country is named only inside Europe, where the profile says the candidate will relocate)
    c = country_of(location)
    city = home_city(location)
    away = city if city and city != HOME["city"] else None  # a home city that is not the one you live in
    langs = PROFILE["language_line"][lang]
    if lang == "fr":
        role = (
            f"{noun} {LABEL_FR[fam]}{' junior' if junior else ''}".replace("Développeur Full-Stack", "Développeur full-stack")
            .replace("Développeur Front-End", "Développeur front-end")
            .replace("Développeur Back-End", "Développeur back-end")
        )
        sent1 = f"{role} ayant une expérience pratique avec {_join(s1, 'fr')}."
        sent2 = (clauses[0][0].upper() + clauses[0][1:]) + " ; " + clauses[1] + "."
        reloc = f"ouvert à la mobilité {COUNTRIES[c][2]}" if c else "ouvert à la mobilité en Europe"
        sent3 = f"Disponible à temps plein, {reloc} ; {langs}."
        if city:
            sent3 = f"Basé à {HOME['city']}, disponible immédiatement pour un poste à temps plein" + (f" à {away}" if away else "") + f" ; {langs}."
    else:
        role = f"{'Junior ' if junior else ''}{ROLE_EN[fam]} {noun.lower()}"
        role = role[0].upper() + role[1:]
        sent1 = f"{role} with hands-on experience in {_join(s1, 'en')}."
        sent2 = (clauses[0][0].upper() + clauses[0][1:]) + "; " + clauses[1] + "."
        reloc = f"open to relocating to {COUNTRIES[c][1]}" if c else "open to relocation"
        sent3 = f"Available for full-time roles, {reloc}" + (f"; {langs}." if c and COUNTRIES[c][3] else ".")
        if city:
            sent3 = (
                f"Based in {HOME['city']} and available immediately for "
                + (f"a full-time role in {away}" if away else "full-time roles")
                + f"; {langs}."
            )
    short2 = (clauses[0][0].upper() + clauses[0][1:]) + "."
    return {
        "headline": head,
        "summary": " ".join([sent1, sent2, sent3]),
        "parts": (sent1, sent2, short2, sent3),
        "family": fam,
        "skills": hits,
        "evidence": ev,
        "country": c,
    }


# ------------------------------------------------------------------ the letter: projects paragraph and closing are composed (the model only writes the opening)
def letter_paragraphs(ev, hits, lang, location, mode):
    """-> (projects paragraph, closing paragraph). mode: 'local' (a home city: no relocation, no permit) | 'remote' | 'offered' (visa/relocation help mentioned) | 'plain'."""
    fr = lang == "fr"
    para = " ".join(EVIDENCE[k]["letter"][lang] for k in ev)
    shown = [SHOW.get(s, s) for s in hits if WEIGHT.get(s, 1.0) >= 0.5][:3]
    if len(shown) >= 2:
        para += (
            f" Parmi les technologies de votre offre, je travaille avec {_join(shown, 'fr')}."
            if fr
            else f" Among the technologies in your posting, I work with {_join(shown, 'en')}."
        )
    thanks = " Je vous remercie de l'attention portée à ma candidature." if fr else " Thank you for considering my application."
    if mode == "local":
        city = home_city(location)
        away = city if city != HOME["city"] else None
        if fr:
            return para, (
                f"J'habite à {HOME['city']}, {HOME['country_fr']}"
                + (f", je suis prêt à travailler à {away}," if away else "")
                + " et je suis disponible immédiatement. "
                f"De nationalité {HOME['nationality_fr']}, je n'ai pas besoin d'autorisation de travail." + thanks
            )
        return para, (
            f"I live in {HOME['city']}, {HOME['country']}" + (f", I am willing to work in {away}," if away else "") + " and I can start immediately. "
            f"As a {HOME['nationality']} citizen, I do not need a work permit." + thanks
        )
    c = country_of(location)
    if fr:
        to = f" {COUNTRIES[c][2]}" if c else ""
        if mode == "remote":
            rel = (
                f"Basé {HOME['country_fr']} ({HOME['timezone']}), je peux travailler entièrement à distance et je suis également ouvert à un déménagement ; "
                "dans ce cas, j'aurai besoin que l'employeur effectue les démarches d'autorisation de travail."
            )
        else:  # stated in every letter, whether or not the posting mentions visas
            rel = f"Je suis prêt à déménager{to}. De nationalité {HOME['nationality_fr']}, j'aurai besoin que l'employeur effectue les démarches d'autorisation de travail."
        return para, rel + thanks
    to = f" to {COUNTRIES[c][1]}" if c else ""
    if mode == "remote":
        rel = f"I am based in {HOME['country']} ({HOME['timezone']}), can work fully remotely, and am also open to relocating with work-permit sponsorship."
    else:
        rel = f"I am willing to relocate{to} and would need work-permit sponsorship."
    return para, rel + thanks
