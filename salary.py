"""Salary expectation for one posting.
1. If the posting states a salary (a range, or a single figure next to 'salary'), ask for a figure in the lower-middle of that range, in the posting's own currency and period.
2. Otherwise use the typical junior pay of the job's country (answers.yaml: salary_base), adjusted for the role (frontend / backend / devops / data ...) and for graduate programmes.
Usage as a check: python salary.py"""

import re

# fmt: off
CUR_WORDS = {"€": "EUR", "eur": "EUR", "euro": "EUR", "euros": "EUR", "£": "GBP", "gbp": "GBP", "chf": "CHF", "fr.": "CHF", "sek": "SEK",
    "nok": "NOK", "dkk": "DKK", "pln": "PLN", "zł": "PLN", "zl": "PLN", "czk": "CZK", "kč": "CZK", "usd": "USD", "$": "USD", "aed": "AED",
    "qar": "QAR", "sar": "SAR", "aud": "AUD", "a$": "AUD", "au$": "AUD"}
# fmt: on
CUR = r"(a\$|au\$|\baud|€|£|\$|eur(?:os?)?|gbp|chf|sek|nok|dkk|pln|zł|czk|kč|\baed|\bqar|\bsar\b)"
NUM = r"(\d{1,3}(?:[.,'  ]\d{3})+|\d+(?:[.,]\d+)?)\s?(k)?"
SEP = r"\s*(?:-|–|—|to|bis|à|a|up to)\s*"
RANGE_A = re.compile(CUR + r"\s?" + NUM + SEP + r"(?:" + CUR + r"\s?)?" + NUM, re.I)  # €45,000 - €55,000
RANGE_B = re.compile(NUM + SEP + NUM + r"\s?" + CUR, re.I)  # 45.000 - 55.000 €
SINGLE_A = re.compile(CUR + r"\s?" + NUM, re.I)
SINGLE_B = re.compile(NUM + r"\s?" + CUR, re.I)
SALARY_CONTEXT = re.compile(
    r"salary|salär|gehalt|brutto|compensation|remuneration|pay\b|per (?:year|annum|month)|p\.?a\.?\b|annual|monthly|/ ?(?:year|month|yr|mo)|a year|a month|rémunération|salaire|retribuci|ral\b|lön|wynagrodzenie|plat\b",
    re.I,
)
NOT_SALARY = re.compile(
    r"bonus|signing|equity|stock|relocation|budget|funding|raised|revenue|turnover|per hour|hourly|/ ?h\b|per day|daily|allowance|stipend|voucher|referral|fee|capital|valuation|million|\bm\b|bn\b",
    re.I,
)
MONTH = re.compile(r"month|monat|mois|mensu|månad|mes\b|miesi|/ ?mo\b", re.I)
YEAR = re.compile(r"year|annum|annual|jahr|\ban\b|année|år|rok|p\.a|yr\b|/ ?y\b", re.I)


GULF_CUR = ("AED", "QAR", "SAR")


def _num(txt, k):
    t = txt.replace(" ", " ").strip()
    if re.fullmatch(r"\d{1,3}(?:[.,' ]\d{3})+", t):
        v = float(re.sub(r"[.,' ]", "", t))
    else:
        v = float(t.replace(",", "."))
    return v * 1000 if k and v < 1000 else v


def _norm(cur, amount, window):
    """-> (currency, period) with the period guessed from the wording, or from the size of the number."""
    if MONTH.search(window):
        per = "month"
    elif YEAR.search(window):
        per = "year"
    elif cur in ("EUR", "GBP", "CHF", "USD", "AUD"):
        per = "year" if amount >= 15000 else "month"
    elif cur == "PLN":
        per = "month" if amount < 40000 else "year"
    elif cur in GULF_CUR:
        per = "month" if amount < 60000 else "year"
    else:
        per = "month" if amount < 150000 else "year"  # SEK / NOK / DKK / CZK
    return per


def posted_salary(text):
    """(low, high, currency, period) from the posting, or None. Skips bonuses, hourly pay, budgets and anything implausible."""
    text = text or ""
    cands = []
    for rx, kind in ((RANGE_A, "A"), (RANGE_B, "B")):
        for m in rx.finditer(text):
            g = m.groups()
            if kind == "A":
                c1, n1, k1, c2, n2, k2 = g[0], g[1], g[2], g[3], g[4], g[5]
                cur = c1
            else:
                n1, k1, n2, k2, cur = g[0], g[1], g[2], g[3], g[4]
            try:
                lo, hi = _num(n1, k1 or k2), _num(n2, k2)
            except Exception:
                continue
            win = text[max(0, m.start() - 90) : m.end() + 70]
            if lo > hi or hi < 1000 or not SALARY_CONTEXT.search(win) or NOT_SALARY.search(text[max(0, m.start() - 40) : m.end() + 25]):
                continue
            c = CUR_WORDS.get(cur.lower())
            if not c:
                continue
            cands.append((m.start(), lo, hi, c, _norm(c, hi, win)))
    if not cands:
        for rx, kind in ((SINGLE_A, "A"), (SINGLE_B, "B")):
            for m in rx.finditer(text):
                g = m.groups()
                cur, n, k = (g[0], g[1], g[2]) if kind == "A" else (g[2], g[0], g[1])
                try:
                    v = _num(n, k)
                except Exception:
                    continue
                near = text[max(0, m.start() - 70) : m.end() + 40]
                if v < 1000 or not SALARY_CONTEXT.search(near) or NOT_SALARY.search(text[max(0, m.start() - 40) : m.end() + 25]):
                    continue
                c = CUR_WORDS.get(cur.lower())
                if c:
                    cands.append((m.start(), v, v, c, _norm(c, v, near)))
    for _, lo, hi, c, per in sorted(cands):
        if c in GULF_CUR:
            if (per == "month" and 3000 <= hi <= 60000) or (per == "year" and 36000 <= hi <= 700000):
                return lo, hi, c, per
            continue
        ok = (per == "year" and 12000 <= hi <= 300000) or (
            per == "month" and 800 <= hi <= 30000 if c in ("EUR", "GBP", "CHF", "USD", "PLN", "AUD") else per == "month" and 8000 <= hi <= 150000
        )
        if ok:
            return lo, hi, c, per
    return None


ROLE_FACTORS = [  # (regex on the job title, factor): applied to the country's typical junior pay
    (r"graduate|trainee|apprentice|launchpad|academy|programme|program\b|early career|new grad", 0.93),
    (r"data scien|machine learning|\bml\b|\bai\b|data engineer|mlops", 1.10),
    (r"devops|\bsre\b|cloud|platform|infrastructure|security|cyber", 1.07),
    (r"embedded|firmware|robot", 1.00),
    (r"back[- ]?end|backend|java|python|\.net|golang|\bgo\b|node", 1.00),
    (r"full[- ]?stack|fullstack", 1.00),
    (r"mobile|android|\bios\b|react native|flutter", 1.00),
    (r"front[- ]?end|frontend|web developer|web dev|ui\b|react|angular|vue", 0.96),
    (r"\bqa\b|test|quality", 0.90),
]


def role_factor(title):
    t = (title or "").lower()
    for rx, f in ROLE_FACTORS:
        if re.search(rx, t):
            return f
    return 1.0


def _round(v, per):
    step = 500 if per == "year" else 100
    return int(round(v / step) * step)


def fmt(amount, cur, per):
    s = f"{amount:,}"
    if cur in ("SEK", "NOK", "DKK", "CZK", "PLN", "AED", "QAR", "SAR"):
        s = f"{cur} {s}"
    else:
        s = f"{cur} {s}"
    return s + (" per month" if per == "month" else "")


def expectation(job, base, default):
    """The text to type into a 'salary expectation' box. base = (amount, currency, period) for the job's country or None."""
    p = posted_salary(job.get("description") if isinstance(job, dict) else job["description"])
    title = job.get("title") if isinstance(job, dict) else job["title"]
    if p:
        lo, hi, cur, per = p
        loc = ((job.get("location") if isinstance(job, dict) else job["location"]) or "").lower()
        if cur == "USD" and re.search(r"australia|sydney|melbourne|brisbane|adelaide|canberra|perth, wa", loc):
            cur = "AUD"  # a bare $ in an Australian posting is Australian dollars
        pick = lo if hi == lo else lo + 0.3 * (hi - lo)  # lower-middle of the advertised range
        return fmt(_round(pick, per), cur, per)
    if base:
        amount, cur, per = base[0], base[1], base[2]
        v = amount * role_factor(title)
        if len(base) > 3:
            v = max(v, amount)  # 'floor': a visa pay minimum, never go below it
        return fmt(_round(v, per), cur, per)
    return default


if __name__ == "__main__":
    # fmt: off
    tests = ["Salary: €45,000 - €55,000 per year plus €10k signing bonus", "Gehalt: 48.000 – 56.000 € brutto/Jahr",
        "£30k-£36k depending on experience (salary)", "Salary range SEK 34 000 - 42 000 per month",
        "40000 CZK per month (Initial rate of compensation)", "We raised €50 million. Join us!", "Compensation: up to 52,000 EUR annually",
        "PLN 10 000 - 14 000 / month", "€10k Signing Bonus + visa sponsorship", "Our budget is €2,000,000 this year"]
    # fmt: on
    for t in tests:
        print(posted_salary(t), "<-", t)
    for title in (
        "Junior Frontend Developer",
        "Graduate Software Engineer",
        "Junior DevOps Engineer",
        "Junior Data Engineer",
        "Junior Backend Developer",
    ):
        print(title, "->", expectation({"description": "", "title": title}, (48000, "EUR", "year"), "EUR 40,000"))
