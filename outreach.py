"""LinkedIn outreach pack: who to contact at each company in your queue, search links to find them, and message drafts.

Nothing is sent and LinkedIn is never scraped: the tool builds search links (you click them, you pick the person) and
message texts with the name left blank. Open outreach.html, type the person's first name, copy, paste into LinkedIn.
"""

import json, re
from urllib.parse import quote

from settings import HOME, PROFILE

NOTE_LIMIT = 200  # connection-request note: 200 characters on a free account (300 on Premium); drafts stay under 200
NAME_PAD = " Maximilian"  # the longest first name a draft must still fit with
SIGN = PROFILE["name"].split()[0]
SCHOOL, COUNTRY, NATIONALITY = PROFILE["school"], HOME["country"], HOME["nationality"]

NAME_IN_POSTING = re.compile(
    r"(?:contact|reach out to|questions (?:to|for)|hiring manager[:,]?|recruiter[:,]?|talent partner[:,]?)\s+([A-Z][\w'\-]+\s+[A-Z][\w'\-]+)"
)


def pretty_company(c):
    c = (c or "").strip()
    return re.sub(r"[-_]+", " ", c).title() if re.fullmatch(r"[a-z0-9_\-]+", c) else c


def short_title(t):
    t = re.sub(r"\s*[\(\[].*?[\)\]]", "", t or "")
    t = re.split(r"\s+[-|/]\s+|,", t)[0].strip()
    return t[:60]


def place_of(loc):
    p = re.sub(r"\bremote\b", "", loc or "", flags=re.I)
    m = re.search(r"\(([^)]+)\)", p)
    p = m.group(1) if m else p
    p = p.strip(" ,-/")
    if len(re.split(r"\s*(?:,|/|;|\bor\b)\s*", p)) > 2:
        return "wherever the role is based"  # multi-site posting
    return p or "wherever the role is based"


def country_of(loc):
    p = place_of(loc)
    return "the role's location" if p == "wherever the role is based" else (p.split(",")[-1].strip() or p)


def fit(options):
    """First candidate that is still within the note limit with a long first name filled in; else the shortest."""
    for o in options:
        if len(o.replace("{N}", NAME_PAD)) <= NOTE_LIMIT:
            return o
    return options[-1]


def li_people(company, kw):
    return "https://www.linkedin.com/search/results/people/?origin=GLOBAL_SEARCH_HEADER&keywords=" + quote(f"{company} {kw}")


def google_xray(company, kw):
    return "https://www.google.com/search?q=" + quote(f'site:linkedin.com/in "{company}" {kw}')


def targets(company, title, loc, hook, stack, visa_offered):
    t, co, place, country = short_title(title), company, place_of(loc), country_of(loc)
    stack_s = ", ".join(stack[:3]) if stack else "full-stack web development"
    hook = (hook.strip() + " ") if hook else ""
    visa = " I understand the role comes with visa and relocation support, which I would need." if visa_offered else ""
    nudge = f"Hi{{N}}, just a short follow-up on my message about the {t} role at {co}. Happy to send anything that helps. Thanks, {SIGN}"
    rec_note = fit(
        [
            f"Hi{{N}}, I just applied for the {t} role at {co} (software engineer, {SCHOOL}, relocating to {country}). Happy to share anything that helps. Thanks, {SIGN}",
            f"Hi{{N}}, I just applied for the {t} role at {co}. Happy to share anything that helps your process. Thanks, {SIGN}",
            f"Hi{{N}}, I just applied for a software role at {co}. Happy to share anything that helps. Thanks, {SIGN}",
        ]
    )
    mgr_note = fit(
        [
            f"Hi{{N}}, I'm a software engineer ({SCHOOL}) and applied for the {t} role at {co}. I work with {stack_s}. I'd value your view on what the team looks for. Thanks, {SIGN}",
            f"Hi{{N}}, I applied for the {t} role at {co}. I'd value your view on what the team looks for in candidates. Thanks, {SIGN}",
            f"Hi{{N}}, I applied for a software role at {co} and would value your advice. Thanks, {SIGN}",
        ]
    )
    co_note = fit(
        [
            f"Hi{{N}}, fellow {NATIONALITY} here, applying for the {t} role at {co}. Could you share a quick view on the team, or point me to the right person? Thanks, {SIGN}",
            f"Hi{{N}}, fellow {NATIONALITY} here, applying for a software role at {co}. Could you point me to the right person? Thanks, {SIGN}",
        ]
    )
    al_note = fit(
        [
            f"Hi{{N}}, I'm from {SCHOOL} too (software engineering) and applied for the {t} role at {co}. Could I ask you a couple of quick questions about the team? Thanks, {SIGN}",
            f"Hi{{N}}, I'm from {SCHOOL} too and applied at {co}. Could I ask you a couple of quick questions about the team? Thanks, {SIGN}",
        ]
    )
    return [
        {
            "key": "recruiter",
            "label": "Recruiter / talent acquisition",
            "why": "Owns the pipeline, so the most direct route. Best first message after you have applied.",
            "li": li_people(co, f'recruiter OR "talent acquisition" {country}'),
            "gg": google_xray(co, 'recruiter OR "talent acquisition"'),
            "note": rec_note,
            "nudge": nudge,
            "follow": f"Hi{{N}}, thanks for connecting. I applied for the {t} role at {co} and attached my CV and cover letter to the application. "
            f"I'm a software engineer from {SCHOOL} ({COUNTRY}){'' if hook else ' with full-stack experience in ' + stack_s}. {hook}"
            f"I'm willing to relocate to {place}.{visa} Could you tell me where the application stands, or whether there is anything I should add? Thank you, {SIGN}",
        },
        {
            "key": "manager",
            "label": "Engineering manager / team lead",
            "why": "Decides who gets interviewed. Ask for advice, not for a job. Startups: search founder or CTO instead.",
            "li": li_people(co, '"engineering manager" OR "head of engineering" OR CTO'),
            "gg": google_xray(co, '"engineering manager" OR "head of engineering" OR CTO'),
            "note": mgr_note,
            "nudge": nudge,
            "follow": f"Hi{{N}}, thanks for connecting. I applied for the {t} role at {co}. {hook}"
            f"I'm a software engineer from {SCHOOL} ({COUNTRY}) and willing to relocate to {place}. "
            f"If you have a minute: what would a strong candidate show in a first interview for this team? Thank you, {SIGN}",
        },
        {
            "key": "compatriot",
            "label": f"{NATIONALITY} engineer at the company",
            "why": f"Warmest route: a referral often skips the CV pile. Use only for people who are actually {NATIONALITY}.",
            "li": li_people(co, f"{COUNTRY} engineer"),
            "gg": google_xray(co, f"{COUNTRY} engineer"),
            "note": co_note,
            "nudge": nudge,
            "follow": f"Hi{{N}}, thanks for connecting. I applied for the {t} role at {co} and hope to relocate to {place}. "
            f"How did you find the team and the move? If you feel comfortable referring me or telling me who to contact, I'd be very grateful; if not, no worries at all. "
            f"My CV is attached to the application and I can send it directly. Thank you, {SIGN}",
        },
        {
            "key": "alumni",
            "label": f"{SCHOOL} alumni at the company",
            "why": f"Same school, so a short reply is likely. Use only for people who really went to {SCHOOL}.",
            "li": li_people(co, SCHOOL),
            "gg": google_xray(co, f'"{SCHOOL}"'),
            "note": al_note,
            "nudge": nudge,
            "follow": f"Hi{{N}}, thanks for connecting. I applied for the {t} role at {co} after my software engineering degree at {SCHOOL}. "
            f"What is it like to work there, and is there anyone I should talk to about the team? Thank you, {SIGN}",
        },
    ]


def make_hook(profile, overlap):
    """One true sentence: the experience on the CV that shares the most technologies with the posting. Built from the profile, no model involved."""
    best = (0, None, [])
    for e in profile["experience"]:
        blob = (e.get("stack", "") + " " + " ".join(b["text"] for b in e["bullets"])).lower()
        hit = [o for o in overlap if re.search(r"(?<![a-z0-9])" + re.escape(o.lower()) + r"(?![a-z0-9])", blob)]
        if len(hit) > best[0]:
            best = (len(hit), e, hit)
    n, e, hit = best
    if n < 2:
        return ""  # one shared technology is too thin to mention
    hit = hit[:3]
    names = hit[0] if len(hit) == 1 else ", ".join(hit[:-1]) + " and " + hit[-1]
    org = e.get("short") or re.split(r"[,|]", e["org"])[0].strip()
    return f"At {org} I worked with {names}, which the posting also asks for."


def build(rows, folder_of, profile, cvmatch):
    jobs = []
    for r in rows:
        co = pretty_company(r["company"])
        matched = cvmatch.analyse(r["title"], r["description"] or "")["matched"]
        stack = matched
        hook = make_hook(profile, matched)
        m = NAME_IN_POSTING.search(r["description"] or "")
        jobs.append(
            {
                "id": r["id"],
                "company": co,
                "title": r["title"],
                "location": r["location"],
                "url": r["url"],
                "status": r["status"],
                "posting_name": m.group(1) if m else "",
                "targets": targets(co, r["title"], r["location"], hook, stack, r["visa_signal"] == "offered"),
            }
        )
    return jobs


def write_html(jobs, path):
    path.write_text(PAGE.replace("__DATA__", json.dumps(jobs, ensure_ascii=False).replace("</", "<\\/")), encoding="utf-8")


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>LinkedIn outreach</title>
<style>
:root{--bg:#f6f5f2;--card:#fff;--ink:#1d1d1b;--mute:#6b6a65;--line:#e4e2dc;--acc:#0a66c2;--ok:#1a7f4b;--bad:#b3261e}
@media (prefers-color-scheme:dark){:root{--bg:#161615;--card:#1f1f1d;--ink:#ecebe6;--mute:#9b9a93;--line:#34332f;--acc:#6cb0ff;--ok:#5fcf93;--bad:#ff8a80}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,Segoe UI,sans-serif}
main{max-width:860px;margin:0 auto;padding:24px 16px 80px}
h1{font-size:22px;margin:0 0 6px}.lead{color:var(--mute);margin:0 0 16px}
.tips{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 16px;margin-bottom:18px;color:var(--mute);font-size:14px}
.tips b{color:var(--ink)}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px;margin-bottom:16px}
.card h2{font-size:17px;margin:0}.meta{color:var(--mute);font-size:13px;margin:2px 0 10px}
.meta a{color:var(--acc)}
.namebox{display:flex;gap:8px;align-items:center;margin:8px 0 10px;flex-wrap:wrap}
input[type=text]{font:inherit;padding:6px 10px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--ink);width:210px}
details{border-top:1px solid var(--line);padding:8px 0}summary{cursor:pointer;font-weight:600}
.why{color:var(--mute);font-size:13px;margin:6px 0}
.links a,button{font:inherit;font-size:13px;padding:5px 11px;border-radius:8px;border:1px solid var(--line);background:var(--bg);color:var(--ink);text-decoration:none;cursor:pointer;display:inline-block;margin:0 6px 6px 0}
.links a.p{background:var(--acc);border-color:var(--acc);color:#fff}
.msg{margin:8px 0}.msg label{display:flex;justify-content:space-between;font-size:12px;color:var(--mute);text-transform:uppercase;letter-spacing:.04em}
.msg pre{white-space:pre-wrap;word-wrap:break-word;font:inherit;margin:4px 0 4px;padding:10px;background:var(--bg);border:1px solid var(--line);border-radius:8px}
.cnt.bad{color:var(--bad);font-weight:600}.sent{color:var(--ok);font-size:13px}
.due{color:var(--bad);font-size:13px}
</style></head><body><main>
<h1>LinkedIn outreach</h1>
<p class="lead">Apply first, then contact one or two people per company. Nothing here is sent for you.</p>
<div class="tips"><b>How to use it:</b> open a company, click a search button, pick a real person, type their first name in the box, copy the note and paste it into the
"Add a note" box when you connect. When they accept, copy the follow-up. <b>Limits:</b> the note is kept under 200 characters. A free LinkedIn account can cap personalised notes per month;
if the box does not appear, connect without a note and send the follow-up after they accept. Keep it to about 10 requests a day and never copy the same message to a whole list.</div>
<div id="root"></div></main>
<script>
const JOBS = __DATA__;
const store = {get(k){try{return localStorage.getItem(k)}catch(e){return null}}, set(k,v){try{localStorage.setItem(k,v)}catch(e){}}};
const esc = s => String(s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const fill = (t, n) => t.replaceAll('{N}', n ? ' ' + n : '').replace('Hi ,', 'Hi,');
const root = document.getElementById('root');
JOBS.forEach(j => {
  const c = document.createElement('div'); c.className = 'card';
  const hint = j.posting_name ? `<div class="why">Name mentioned in the posting: <b>${esc(j.posting_name)}</b> (check it is a person to contact)</div>` : '';
  c.innerHTML = `<h2>${esc(j.company)} <span style="font-weight:400;color:var(--mute)">/ ${esc(j.title)}</span></h2>
    <div class="meta">${esc(j.location)} | ${esc(j.status === 'applied' ? 'applied' : 'in your queue')} | <a href="${esc(j.url)}" target="_blank" rel="noopener">posting</a></div>${hint}
    <div class="namebox"><span>Their first name:</span><input type="text" placeholder="e.g. Anna (leave empty for no name)"></div>`;
  const inp = c.querySelector('input');
  j.targets.forEach(t => {
    const d = document.createElement('details'); if (t.key === 'recruiter') d.open = true;
    const k = `${j.id}:${t.key}`;
    d.innerHTML = `<summary>${esc(t.label)} <span class="sent" data-sent></span></summary><div class="why">${esc(t.why)}</div>
      <div class="links"><a class="p" href="${esc(t.li)}" target="_blank" rel="noopener">Search on LinkedIn</a><a href="${esc(t.gg)}" target="_blank" rel="noopener">Search via Google</a>
      <button data-mark>Mark note sent</button><button data-reply>Replied</button></div><div class="due" data-due></div>
      <div class="msg"><label><span>Connection note</span><span class="cnt" data-cnt></span></label><pre data-note></pre><button data-copy="note">Copy note</button></div>
      <div class="msg"><label><span>Follow-up after they accept</span></label><pre data-follow></pre><button data-copy="follow">Copy follow-up</button></div>
      <div class="msg"><label><span>One nudge, a week after no answer</span></label><pre data-nudge></pre><button data-copy="nudge">Copy nudge</button></div>`;
    const draw = () => {
      const n = inp.value.trim();
      const note = fill(t.note, n);
      d.querySelector('[data-note]').textContent = note; d.querySelector('[data-follow]').textContent = fill(t.follow, n); d.querySelector('[data-nudge]').textContent = fill(t.nudge, n);
      const cnt = d.querySelector('[data-cnt]'); cnt.textContent = note.length + ' / 200'; cnt.classList.toggle('bad', note.length > 200);
    };
    const status = () => {
      const s = store.get('sent:' + k), r = store.get('reply:' + k), el = d.querySelector('[data-sent]'), due = d.querySelector('[data-due]');
      el.textContent = r ? '(replied)' : s ? '(note sent ' + new Date(+s).toLocaleDateString() + ')' : '';
      const days = s ? (Date.now() - (+s)) / 864e5 : 0;
      due.textContent = (s && !r && days >= 7) ? 'No reply for ' + Math.floor(days) + ' days: send the nudge once, then leave it.' : '';
    };
    d.querySelector('[data-mark]').onclick = () => { store.set('sent:' + k, Date.now()); status(); };
    d.querySelector('[data-reply]').onclick = () => { store.set('reply:' + k, '1'); status(); };
    d.querySelectorAll('[data-copy]').forEach(b => b.onclick = async () => {
      const txt = d.querySelector('[data-' + b.dataset.copy + ']').textContent;
      try { await navigator.clipboard.writeText(txt); const o = b.textContent; b.textContent = 'Copied'; setTimeout(() => b.textContent = o, 1200); }
      catch (e) { const r = document.createRange(); r.selectNodeContents(d.querySelector('[data-' + b.dataset.copy + ']')); getSelection().removeAllRanges(); getSelection().addRange(r); }
    });
    inp.addEventListener('input', () => { draw(); });
    c.appendChild(d); draw(); status();
  });
  root.appendChild(c);
});
// one name box per card drives every message in the card
</script></body></html>
"""
