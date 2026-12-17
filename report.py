"""Builds data/applications.html: every application in one searchable page (web forms, job emails, spontaneous emails, bounces) + data/applications.csv.
Run:  python jobbot.py applications"""

import csv, datetime as dt, html, json, sqlite3
from pathlib import Path

from settings import DATA, OUT

OUTCOME_LABEL = {
    "interview": "INTERVIEW / CALL",
    "positive": "INTERESTED",
    "redirect": "apply elsewhere",
    "question": "QUESTION",
    "rejection": "REFUSED",
    "auto_reply": "auto-reply",
    "other": "replied",
}
ORDER = ["interview", "positive", "question", "redirect", "other", "rejection", "auto_reply"]


def outcomes(db):
    """app_key -> (label, category, summary): the most important reply per application."""
    out = {}
    try:
        for r in db.execute("SELECT app_key, category, summary, received FROM replies WHERE app_key != '' AND category != 'noise' ORDER BY received"):
            cur = out.get(r["app_key"])
            if cur is None or ORDER.index(r["category"]) <= ORDER.index(cur[1]):
                out[r["app_key"]] = (OUTCOME_LABEL.get(r["category"], "replied"), r["category"], r["summary"] or "")
    except sqlite3.OperationalError:
        pass
    return out


def collect(db):
    rows = []
    oc = outcomes(db)
    for r in db.execute("SELECT * FROM jobs WHERE status IN ('applied','sent') ORDER BY COALESCE(sent_at, applied_at, prepared_at) DESC"):
        when = r["sent_at"] or r["applied_at"] or r["prepared_at"] or ""
        folder = (OUT / Path(r["folder"]).name) if r["folder"] else None
        rows.append(
            dict(
                date=when[:16].replace("T", " "),
                company=r["company"],
                role=(r["title"] or "").strip(),
                kind="Job email" if r["sent_at"] else "Job (web form)",
                status="sent" if r["sent_at"] else "applied",
                where=r["location"] or "",
                contact=r["contact_email"] or "",
                link=r["url"] or "",
                folder=folder.as_uri() if folder and folder.exists() else "",
                note="",
                key=r["id"],
            )
        )
    try:
        for r in db.execute("SELECT * FROM spont WHERE status IN ('sent','bounced') ORDER BY sent_at DESC"):
            info = json.loads(r["info"] or "{}")
            folder = DATA / "spontaneous" / "out" / r["folder"] if r["folder"] else None
            rows.append(
                dict(
                    date=(r["sent_at"] or "")[:16].replace("T", " "),
                    company=r["company"],
                    role="Spontaneous application",
                    kind="Spontaneous email",
                    status="BOUNCED" if r["status"] == "bounced" else "sent",
                    where=info.get("country") or r["country"] or "",
                    contact=r["email"],
                    link="https://" + r["domain"],
                    folder=folder.as_uri() if folder and folder.exists() else "",
                    note=(r["reason"] or "")[:90] if r["status"] == "bounced" else "",
                    key=r["email"],
                )
            )
    except sqlite3.OperationalError:
        pass
    for r in rows:
        o = oc.get(r.get("key", ""))
        r["outcome"], r["outcome_cat"], r["outcome_note"] = o if o else ("", "", "")
    rows.sort(key=lambda x: x["date"], reverse=True)
    return rows


def build(db):
    rows = collect(db)
    with open(DATA / "applications.csv", "w", newline="", encoding="utf-8-sig") as fh:
        # fmt: off
        w = csv.DictWriter(fh, fieldnames=["date", "company", "role", "kind", "status", "outcome", "outcome_note", "where", "contact",
            "link", "note"], extrasaction="ignore")
        # fmt: on
        w.writeheader()
        w.writerows(rows)
    counts = {}
    for r in rows:
        counts[r["kind"]] = counts.get(r["kind"], 0) + 1
    bounced = sum(r["status"] == "BOUNCED" for r in rows)
    rc = {}
    for r in rows:
        if r["outcome_cat"]:
            rc[r["outcome_cat"]] = rc.get(r["outcome_cat"], 0) + 1
    replies = " | ".join(f"{n} {OUTCOME_LABEL[c].lower()}" for c, n in sorted(rc.items(), key=lambda kv: ORDER.index(kv[0]))) or "no replies yet"
    data = json.dumps(rows, ensure_ascii=False).replace("</", "<\\/")
    summary = " | ".join(f"{n} {k.lower()}" for k, n in counts.items())
    page = (
        PAGE.replace("__DATA__", data)
        .replace("__TOTAL__", str(len(rows)))
        .replace("__SUMMARY__", html.escape(summary))
        .replace("__BOUNCED__", str(bounced))
        .replace("__REPLIES__", html.escape(replies))
        .replace("__WHEN__", dt.datetime.now().strftime("%d %b %Y %H:%M"))
    )
    (DATA / "applications.html").write_text(page, encoding="utf-8")
    return len(rows), counts


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>My applications</title>
<style>
:root{--bg:#f6f5f2;--card:#fff;--ink:#1d1d1b;--mute:#6b6a65;--line:#e4e2dc;--acc:#0a66c2;--ok:#1a7f4b;--bad:#b3261e}
@media (prefers-color-scheme:dark){:root{--bg:#161615;--card:#1f1f1d;--ink:#ecebe6;--mute:#9b9a93;--line:#34332f;--acc:#6cb0ff;--ok:#5fcf93;--bad:#ff8a80}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 system-ui,Segoe UI,sans-serif}
main{max-width:1180px;margin:0 auto;padding:22px 16px 60px}
h1{font-size:22px;margin:0 0 4px}.sub{color:var(--mute);margin:0 0 14px}
.bar{display:flex;gap:8px;flex-wrap:wrap;margin:10px 0 14px}
input,select{font:inherit;padding:7px 10px;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--ink)}input{flex:1;min-width:220px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;overflow:auto}
table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:9px 12px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:12px;text-transform:uppercase;letter-spacing:.04em;color:var(--mute);position:sticky;top:0;background:var(--card)}
tr:last-child td{border-bottom:0}a{color:var(--acc);text-decoration:none}a:hover{text-decoration:underline}
.pill{display:inline-block;padding:1px 8px;border-radius:99px;font-size:12px;border:1px solid var(--line)}
.o-interview,.o-positive{color:var(--ok)}.o-rejection{color:var(--bad)}.o-question,.o-redirect{color:var(--acc)}.sent,.applied{color:var(--ok)}.BOUNCED{color:var(--bad);font-weight:600}.mute{color:var(--mute)}
</style></head><body><main>
<h1>My applications</h1>
<p class="sub"><b>Replies: __REPLIES__.</b> Read the details in latest_replies.md.<br>__TOTAL__ in total (__SUMMARY__). __BOUNCED__ bounced. Updated __WHEN__. Refresh it with <code>python jobbot.py applications</code>.</p>
<div class="bar"><input id="q" placeholder="Search company, role, email ..."><select id="k"><option value="">All types</option></select><select id="s"><option value="">All statuses</option></select></div>
<div class="card"><table><thead><tr><th>Date</th><th>Company</th><th>Role</th><th>Type</th><th>Status</th><th>Outcome</th><th>Contact / link</th><th>Files</th></tr></thead><tbody id="rows"></tbody></table></div>
<script>
const D = __DATA__;
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const kinds = [...new Set(D.map(r => r.kind))], stats = [...new Set(D.map(r => r.status))];
kinds.forEach(k => document.getElementById('k').insertAdjacentHTML('beforeend', `<option>${esc(k)}</option>`));
stats.forEach(k => document.getElementById('s').insertAdjacentHTML('beforeend', `<option>${esc(k)}</option>`));
function draw() {
  const q = document.getElementById('q').value.toLowerCase(), k = document.getElementById('k').value, s = document.getElementById('s').value;
  document.getElementById('rows').innerHTML = D.filter(r => (!k || r.kind === k) && (!s || r.status === s) && (!q || (r.company + ' ' + r.role + ' ' + r.contact + ' ' + r.where + ' ' + r.outcome).toLowerCase().includes(q))).map(r =>
    `<tr><td class="mute">${esc(r.date || '')}</td><td><b>${esc(r.company)}</b><div class="mute">${esc(r.where)}</div></td><td>${esc(r.role)}${r.note ? `<div class="mute">${esc(r.note)}</div>` : ''}</td>
     <td><span class="pill">${esc(r.kind)}</span></td><td class="${esc(r.status)}">${esc(r.status)}</td>
     <td class="o-${esc(r.outcome_cat)}">${r.outcome ? `<b>${esc(r.outcome)}</b><div class="mute">${esc(r.outcome_note)}</div>` : ''}</td>
     <td>${r.contact ? esc(r.contact) : ''}${r.link ? `<div><a href="${esc(r.link)}" target="_blank" rel="noopener">posting / site</a></div>` : ''}</td>
     <td>${r.folder ? `<a href="${esc(r.folder)}">folder</a>` : ''}</td></tr>`).join('');
}
['q', 'k', 's'].forEach(i => document.getElementById(i).addEventListener('input', draw)); draw();
</script></main></body></html>
"""
