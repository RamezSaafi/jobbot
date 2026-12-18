"""How close is a job posting to the CV? Counts the CV's real skills the posting mentions, and the technologies it asks for that are NOT on the CV."""

import re

from settings import PROFILE

# Technologies this tool knows, each with the spellings postings use. weight 1 = a real skill; 0.5 = generic.
# Which ones are YOURS comes from `match_skills` in profile.yaml.
# fmt: off
KNOWN = {"Angular": (r"angular(?:js)?", 1), "React": (r"react(?:\.?js)?(?!\s*native)", 1), "React Native": (r"react[\s-]native", 1),
    "Next.js": (r"next\.?js", 1), "TypeScript": (r"typescript", 1), "JavaScript": (r"javascript|ecmascript", 1), "HTML/CSS": (
    r"\bhtml5?\b|\bcss3?\b|\bscss\b", 0.5), "Tailwind": (r"tailwind", 0.5), "Node.js": (r"node(?:\.?js)?\b", 1), "NestJS": (r"nest\.?js", 1),
    "Express": (r"express\.?js", 0.5), "Django": (r"django", 1), "Python": (r"python", 1), "Java": (r"\bjava\b", 1), "Spring Boot": (
    r"spring(?:\s*boot)?\b", 1), "PHP": (r"\bphp\b", 1), "Symfony": (r"symfony", 1), "Flutter": (r"flutter|\bdart\b", 1), "PostgreSQL": (
    r"postgres(?:ql)?", 1), "SQL": (r"\bsql\b|mysql|oracle", 0.5), "MongoDB": (r"mongo(?:db)?", 1), "Redis": (r"redis", 1), "Docker": (
    r"docker", 1), "Nginx": (r"nginx", 0.5), "Git": (r"\bgit\b|github|gitlab", 0.5), "Celery": (r"celery", 1), "WebSockets": (
    r"websockets?|socket\.io", 1), "MQTT": (r"\bmqtt\b", 1), "ROS": (r"\bros2?\b", 1), "REST APIs": (r"\brest(?:ful)?\b", 0.5), "Supabase": (
    r"supabase", 1), "Prisma": (r"prisma", 1), "JWT/Auth": (r"\bjwt\b|oauth|\bsso\b", 0.5), "CI/CD": (r"ci/cd|\bci\b", 0.5), "i18n": (
    r"i18n|internationali[sz]ation", 0.5), "C/C++": (r"c\+\+", 1), }
# fmt: on
# More technologies, only looked for to notice what a posting wants and you do not have.
# fmt: off
MORE = {"Go": r"golang|\bgo\s+(?:developer|engineer|programming|language)|written in go\b|\bgo\s*[,/(]", "Rust": r"\brust\b", "Kotlin": r"kotlin",
    "Swift": r"\bswift(?:ui)?\b|objective-c", "C#/.NET": r"c#|\.net\b|asp\.net|dotnet", "Scala": r"\bscala\b", "Ruby": r"\bruby\b|\brails\b",
    "Elixir": r"elixir|erlang", "Vue": r"\bvue(?:\.?js)?\b|nuxt", "Kubernetes": r"kubernetes|\bk8s\b", "Terraform": r"terraform", "AWS": r"\baws\b|amazon web services",
    "Azure": r"\bazure\b", "GCP": r"\bgcp\b|google cloud", "Kafka": r"kafka", "Spark": r"\bspark\b", "ML": r"pytorch|tensorflow|machine learning|\bllms?\b",
    "Unity/Unreal": r"unity3d|unreal", "SAP": r"\bsap\b", "Android native": r"android sdk|jetpack", }
# fmt: on
# fmt: off
HEAVY_IN_TITLE = {"Go", "Rust", "Kotlin", "Swift", "C#/.NET", "Scala", "Ruby", "Elixir", "Vue", "Unity/Unreal", "SAP", "Android native",
    "Java", "PHP", "Flutter", "C/C++"}
# fmt: on

MINE = set(PROFILE["match_skills"])
unknown = MINE - set(KNOWN) - set(MORE)
if unknown:
    raise SystemExit(f"profile.yaml match_skills: names not in cvmatch.py: {', '.join(sorted(unknown))}")
CV_SKILLS = {n: v for n, v in {**KNOWN, **{n: (p, 1) for n, p in MORE.items()}}.items() if n in MINE}
# A posting that leans on these is not "close". Generic half-weight entries (Git, i18n ...) are never counted against it.
NOT_CV = {n: p for n, p in {**{n: p for n, (p, w) in KNOWN.items() if w == 1}, **MORE}.items() if n not in MINE}


def analyse(title, text):
    """-> dict(pct, matched [skills], missing [not on CV], ...). pct is 0-100."""
    blob = f"{title}\n{text or ''}"
    low, tlow = blob.lower(), (title or "").lower()
    matched, mweight = [], 0.0
    for name, (pat, w) in CV_SKILLS.items():
        if re.search(pat, low, re.I):
            matched.append(name)
            mweight += w
    missing = []
    for name, pat in NOT_CV.items():
        hits = len(re.findall(pat, low, re.I))
        in_title = bool(re.search(pat, tlow, re.I))
        if in_title or hits >= 2:
            missing.append(name + (" (in title)" if in_title and name in HEAVY_IN_TITLE else ""))
    penalty = sum(1.5 if "(in title)" in m else 0.7 for m in missing)
    denom = mweight + penalty
    base = mweight / denom if denom else 0
    junior = re.search(r"\b(junior|graduate|entry[- ]level|new grad|early careers?|trainee|débutante?)\b", tlow)
    need = 2.0 if junior and not missing else 5.0  # points of your skills for full credit: junior postings name few technologies
    coverage = min(1.0, mweight / need)
    pct = round(100 * base * coverage)
    unclear = mweight == 0 and not missing  # the posting names no technologies at all: cannot be judged
    return {"pct": pct, "matched": matched, "missing": missing, "unclear": unclear}


def label(a):
    m = ", ".join(a["matched"][:7]) or "none of your listed skills"
    x = ", ".join(a["missing"][:4])
    if a.get("unclear"):
        return "unclear - the posting names no technologies, so it cannot be compared with your CV"
    return f"{a['pct']}%  | matches: {m}" + (f"  | not on your CV: {x}" if x else "")
