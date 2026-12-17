'use strict';
// Everything shown here (job postings, emails) is text written by strangers: it is only ever added as text nodes, never as HTML.
const TOKEN = document.querySelector('meta[name=token]').content;
const $ = (s) => document.querySelector(s);
let D = null;
const ui = { inbox: 'all', iq: '', qq: '', qf: 'all', qd: 'any', qfrom: '', qs: 'score', tq: '', aq: '', ao: '', shown: 40, open: {}, fq: '', pick: new Set(), sure: false, add: { links: '', text: '', title: '', company: '', location: '' } };   // ui.open keeps expanded panels across redraws

function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'class') el.className = v;
    else if (k === 'style') el.style.cssText = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const kid of kids.flat()) if (kid !== null && kid !== undefined && kid !== false) el.append(kid);
  return el;
}

// small line icons, drawn here so nothing is loaded from the internet
const ICONS = {
  overview: 'M3 3h8v10H3zM13 3h8v6h-8zM13 11h8v10h-8zM3 15h8v6H3z', todo: 'M9 11l3 3 8-8M20 12v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2h9',
  add: 'M12 5v14M5 12h14', queue: 'M22 2L11 13M22 2l-7 20-4-9-9-4z', inbox: 'M22 12h-6l-2 3h-4l-2-3H2M5.5 5h13L22 12v6a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2v-6z',
  applications: 'M3 8h18v12H3zM8 8V5h8v3M3 13h18', search: 'M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16zM21 21l-4.3-4.3', out: 'M14 4h6v6M20 4l-9 9M18 14v6H4V6h6',
  file: 'M14 3H6v18h12V7zM14 3v4h4M9 13h6M9 17h6', folder: 'M3 6h6l2 2h10v11H3z', check: 'M5 12l5 5L20 7', star: 'M12 3l2.7 5.6 6.1.8-4.5 4.3 1.1 6.1-5.4-3-5.4 3 1.1-6.1L3.2 9.4l6.1-.8z',
  near: 'M12 21s-7-6.2-7-11a7 7 0 0 1 14 0c0 4.8-7 11-7 11zM12 12a2 2 0 1 0 0-4 2 2 0 0 0 0 4z',
  followup: 'M21 12a9 9 0 1 1-2.6-6.4M21 3v6h-6',
  mail: 'M3 6h18v12H3zM3 7l9 7 9-7', clock: 'M12 7v5l3 3M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z',
};
function icon(name) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('class', 'i');
  svg.setAttribute('aria-hidden', 'true');
  const path = document.createElementNS(ns, 'path');
  path.setAttribute('d', ICONS[name]);
  svg.append(path);
  return svg;
}

const web = (url, label, cls) => /^https?:\/\//i.test(url || '') ? h('a', { class: 'btn ' + (cls || ''), href: url, target: '_blank', rel: 'noopener noreferrer' }, icon('out'), label) : null;
const day = (s) => { const d = new Date((s || '').slice(0, 10) + 'T12:00:00'); return isNaN(d) ? '' : d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' }); };
const clockTime = (s) => (s || '').slice(11, 16);
const when = (s) => { if (!s) return '—'; const today = new Date().toLocaleDateString('sv'); return (s.slice(0, 10) === today ? 'today' : day(s)) + ' ' + clockTime(s); };
const match = (q, ...parts) => !q || parts.join(' ').toLowerCase().includes(q.toLowerCase());
const avatar = (name) => h('span', { class: 'avatar', 'aria-hidden': 'true' }, ((name || '?').match(/[\p{L}\p{N}]/u) || ['?'])[0].toUpperCase());
const badge = (text, tone) => h('span', { class: 'badge ' + (tone || '') }, text);
const empty = (text) => h('div', { class: 'empty' }, text);
const list = (rows, emptyText) => rows.length ? h('div', { class: 'list' }, rows) : empty(emptyText);
// some job boards list every country in the world as the location
function place(where) {
  const parts = (where || '').split(',').map((p) => p.trim()).filter(Boolean);
  return parts.length > 4 ? h('span', { title: where }, `${parts.slice(0, 3).join(', ')} +${parts.length - 3} more`) : h('span', {}, where || '');
}

const CATS = {
  interview: ['Interview', 'good'], positive: ['Interested', 'good'], question: ['Question for you', 'warn'], redirect: ['Something to do', 'warn'],
  rejection: ['Rejected', 'bad'], auto_reply: ['Automatic', ''], other: ['Other', ''], noise: ['Ignored', ''],
};
const catBadge = (cat) => badge((CATS[cat] || CATS.other)[0], (CATS[cat] || CATS.other)[1]);
// What the emails ask of you. 'action' and 'todo' are written by the local model (mailreader.py).
const KINDS = [['interview', 'Invitations and tests', 'good'], ['reply', 'Answer these', 'warn'], ['finish', 'Finish these applications', 'warn'], ['apply', 'Apply on their website', 'info'], ['', 'Not sorted yet', '']];
const rank = (r) => { const i = KINDS.findIndex((k) => k[0] === r.action); return i < 0 ? KINDS.length : i; };
const waiting = (r) => r.needs && !r.done && !r.answered && !r.closed && !['none', 'optional'].includes(r.action);
// several emails from one company asking the same thing are one to-do
function grouped(items) {
  const groups = new Map();
  for (const r of [...items].sort((a, b) => rank(a) - rank(b) || b.received.localeCompare(a.received))) {
    const k = r.company + '|' + r.action;
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push(r);
  }
  return [...groups.values()];
}
const todos = () => grouped(D.replies.filter(waiting));
const gmailLink = (r) => 'https://mail.google.com/mail/u/0/#search/' + encodeURIComponent('in:anywhere rfc822msgid:' + r.id.replace(/^<|>$/g, ''));   // anywhere: spam too

async function api(path, body) {
  const res = await fetch(path, body ? { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Token': TOKEN }, body: JSON.stringify(body) } : {});
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || res.status);
  return data;
}

let toastTimer;
function toast(text, undo) {
  const t = $('#toast');
  t.replaceChildren(h('span', {}, text), undo ? h('button', { type: 'button', onclick: () => { t.hidden = true; undo(); } }, 'Undo') : '');
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, 7000);
}
const guard = (fn) => async (...a) => { try { await fn(...a); } catch (e) { toast(e.message); } };

function tip(el, text) {
  const t = $('#tip');
  el.addEventListener('mousemove', (e) => { t.textContent = text; t.hidden = false; t.style.left = Math.min(e.clientX + 12, innerWidth - t.offsetWidth - 8) + 'px'; t.style.top = (e.clientY + 14) + 'px'; });
  el.addEventListener('mouseleave', () => { t.hidden = true; });
  return el;
}
const button = (label, onclick, cls, ic) => h('button', { type: 'button', class: cls || '', onclick }, ic ? icon(ic) : null, label);

// ── actions ──
const setDone = guard(async (r, done) => {
  await api('/api/reply', { id: r.id, done });
  r.done = done;
  render();
  if (done) toast('Marked as done', () => setDone(r, false));
});
const jobAction = guard(async (job, action) => {
  await api('/api/job', { key: job.key, action });
  await load();
  if (action !== 'undo') toast(action === 'applied' ? `Marked applied: ${job.company}` : `Removed: ${job.company}`, () => jobAction(job, 'undo'));
});
const openFolder = guard(async (kind, key) => { await api('/api/folder', { kind, key }); toast('Folder opened'); });

function fileButtons(kind, key, files) {
  const link = (name, label) => h('a', { class: 'btn ghost', href: `/file?kind=${kind}&key=${encodeURIComponent(key)}&name=${name}`, target: '_blank' }, icon('file'), label);
  return [files.cv && link('cv', 'CV'), files.letter && link('letter', 'Letter'), files.folder && button('Folder', () => openFolder(kind, key), 'ghost', 'folder')];
}

// A button that loads something once and shows or hides it under the item.
function expander(id, label, loader) {
  const box = h('div', {});
  const fill = guard(async () => {
    box.replaceChildren(h('p', { class: 'meta' }, 'Loading…'));
    try { ui.open[id] = ui.open[id] || await loader(); box.replaceChildren(...[ui.open[id]].flat()); }
    catch (e) { delete ui.open[id]; box.replaceChildren(); throw e; }
  });
  if (ui.open[id]) box.replaceChildren(...[ui.open[id]].flat());
  const btn = button(label, () => { if (box.childNodes.length) { delete ui.open[id]; box.replaceChildren(); } else fill(); }, 'ghost');
  return [btn, box];
}

const mailExpander = (r) => expander('mail:' + r.id, 'Read email', async () => {
  const e = await api('/api/email?id=' + encodeURIComponent(r.id));
  if (e.error) throw new Error(e.error);
  return h('pre', {}, e.text || '(empty message)');
});

function deadlineBadge(r) {
  if (!r.deadline) return null;
  const today = new Date().toLocaleDateString('sv');   // yyyy-mm-dd, local time
  if (r.deadline < today) return badge(`Deadline ${day(r.deadline)} passed`, 'bad');
  return badge(r.deadline === today ? 'Deadline today' : `By ${day(r.deadline)}`, 'warn');
}

const setGroupDone = guard(async (items, done) => {
  for (const r of items) { await api('/api/reply', { id: r.id, done }); r.done = done; }
  render();
  if (done) toast('Marked as done', () => setGroupDone(items, false));
});

// Your correction: fixes this email and is remembered for the next one with the same wording.
const CHOICES = [['', 'This is wrong…'], ['interview', 'Interview or test'], ['reply', 'I must answer'], ['finish', 'I must finish the application'], ['apply', 'I must apply on their site'],
  ['optional', 'Optional'], ['rejection', 'A rejection'], ['nothing', 'Nothing to do'], ['unrelated', 'Not about a job']];
const setKind = guard(async (items, kind) => {
  for (const r of items) await api('/api/kind', { id: r.id, kind });
  document.activeElement.blur();
  await load();
  toast('Corrected. jobbot will remember it.');
});
const wrongMenu = (items) => h('select', { class: 'quiet push', 'aria-label': 'This is wrong', onchange: (e) => { if (e.target.value) setKind(items, e.target.value); } },
  CHOICES.map(([value, label]) => h('option', { value }, label)));

function todoItem(items) {
  const r = items[0];
  const [readBtn, box] = mailExpander(r);
  const age = Math.floor((Date.now() - new Date(r.received.slice(0, 10) + 'T12:00:00')) / 864e5);
  return h('article', { class: 'item' }, avatar(r.company), h('div', { class: 'body' },
    h('div', { class: 'line' }, h('span', { class: 'title' }, r.company), r.closed ? badge(`They said no on ${day(r.closed)}`, 'bad') : deadlineBadge(r), items.length > 1 ? badge(`${items.length} emails`) : null,
      h('span', { class: 'right' }, age > 1 ? `${day(r.received)} · ${age} days ago` : day(r.received))),
    h('div', { class: 'todo' }, r.todo || r.summary),
    h('div', { class: 'meta' }, [r.role, r.subject, r.sender].filter(Boolean).join(' · ')),
    h('div', { class: 'actions' }, web(gmailLink(r), 'Open in Gmail'), button('Done', () => setGroupDone(items, true), '', 'check'), readBtn, web(r.url, 'Posting', 'ghost'), wrongMenu(items)),
    box));
}

function replyItem(r) {
  const [readBtn, box] = mailExpander(r);
  return h('article', { class: 'item' + (r.done ? ' done' : '') }, avatar(r.company), h('div', { class: 'body' },
    h('div', { class: 'line' }, h('span', { class: 'title' }, r.company), catBadge(r.category), r.answered ? badge(`You answered ${day(r.answered)}`, 'good') : null, h('span', { class: 'right' }, day(r.received))),
    h('div', {}, r.summary),
    r.needs && r.todo && r.action !== 'none' ? h('div', { class: 'todo' }, '→ ' + r.todo) : null,
    h('div', { class: 'meta' }, [r.role, r.subject, r.sender].filter(Boolean).join(' · ')),
    h('div', { class: 'actions' }, web(gmailLink(r), 'Open in Gmail'), r.needs ? button(r.done ? 'Not done' : 'Done', () => setDone(r, !r.done), '', 'check') : null, readBtn, web(r.url, 'Posting', 'ghost'), wrongMenu([r])),
    box));
}

// ── overview ──
const STEPS = [['mail', 'Reading email'], ['fetch', 'Collecting offers'], ['check', 'Removing closed ones'], ['score', 'Scoring with your model'], ['prepare', 'Writing CVs and letters']];

function searchCard() {
  const s = D.search || {};
  const at = STEPS.findIndex((x) => x[0] === s.step);
  const heading = !s.known ? (s.asked ? 'No automatic search is scheduled' : 'Checking the search status…') : s.running ? 'Searching for new offers now' : 'Not searching right now';
  return h('section', { class: 'card' },
    h('div', { class: 'card-head' }, h('span', { class: 'dot' + (s.running ? ' live' : '') }), h('h2', {}, heading), s.running && s.since ? h('span', { class: 'right mute' }, 'started ' + when(s.since)) : null),
    s.running && s.step ? h('div', { class: 'steps' }, STEPS.map(([key, label], i) => h('div', { class: 'step' + (i < at || s.step === 'report' ? ' past' : i === at ? ' now' : '') }, label))) : null,
    s.running && !s.step && s.known ? h('p', { class: 'mute' }, 'The step it is on is shown from the next search onwards.') : null,
    h('div', { class: 'facts' },
      h('div', {}, h('small', {}, 'Next search'), h('b', {}, when(s.next))), h('div', {}, h('small', {}, 'Last started'), h('b', {}, when(s.last))),
      h('div', {}, h('small', {}, 'New jobs prepared today'), h('b', {}, s.today ?? '—')), h('div', {}, h('small', {}, 'In the last 7 days'), h('b', {}, s.week ?? '—'))));
}

function weeklyChart() {
  const monday = (d) => { const x = new Date(d); x.setDate(x.getDate() - ((x.getDay() + 6) % 7)); x.setHours(12, 0, 0, 0); return x; };
  const weeks = [];
  for (let i = 9; i >= 0; i--) { const d = monday(new Date()); d.setDate(d.getDate() - 7 * i); weeks.push({ at: d.getTime(), job: 0, spont: 0, label: d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' }) }); }
  for (const a of D.applications) {
    if (!a.date) continue;
    const at = monday(new Date(a.date.slice(0, 10) + 'T12:00:00')).getTime();
    const w = weeks.find((x) => Math.abs(x.at - at) < 36e5 * 36);
    if (w) w[a.kind]++;
  }
  const first = weeks.findIndex((w) => w.job + w.spont);
  const shown = weeks.slice(first < 0 ? 0 : first);
  const max = Math.max(1, ...shown.map((w) => w.job + w.spont));
  const seg = (n, cls, cap) => n ? h('div', { class: `seg ${cls}${cap ? ' cap' : ''}`, style: `height:${(n / max) * 145}px` }) : null;
  return h('section', { class: 'card' }, h('div', { class: 'card-head' }, h('h2', {}, 'Applications per week')),
    h('div', { class: 'legend' }, h('span', {}, h('i', { class: 'key s1' }), 'Job applications'), h('span', {}, h('i', { class: 'key s2' }), 'Spontaneous emails')),
    h('div', { class: 'cols' }, shown.map((w) => tip(h('div', { class: 'col' },
      h('span', { class: 'total' }, w.job + w.spont || ''), seg(w.spont, 's2', true), seg(w.job, 's1', !w.spont)),
      `Week of ${w.label}\nJob applications: ${w.job}\nSpontaneous emails: ${w.spont}`))),
    h('div', { class: 'xlabels' }, shown.map((w) => h('span', {}, w.label))),
    h('details', {}, h('summary', {}, 'Show as a table'), h('div', { class: 'scroll' }, h('table', {},
      h('tr', {}, h('th', {}, 'Week of'), h('th', {}, 'Job applications'), h('th', {}, 'Spontaneous emails')),
      shown.map((w) => h('tr', {}, h('td', {}, w.label), h('td', {}, w.job), h('td', {}, w.spont)))))));
}

function outcomeChart() {
  const groups = [['Interview or interest', ['interview', 'positive']], ['Asks something of you', ['question', 'redirect']], ['Rejected', ['rejection']],
    ['Only an automatic reply', ['auto_reply', 'other']], ['Nothing yet', ['']]];
  const counts = groups.map(([label, cats]) => [label, D.applications.filter((a) => cats.includes(a.outcome) && a.status !== 'BOUNCED').length]);
  counts.push(['Email bounced', D.applications.filter((a) => a.status === 'BOUNCED').length]);
  const max = Math.max(1, ...counts.map((c) => c[1]));
  const total = D.applications.length || 1;
  return h('section', { class: 'card' }, h('div', { class: 'card-head' }, h('h2', {}, 'Where your applications stand')),
    counts.map(([label, n]) => tip(h('div', { class: 'hbar' }, h('span', {}, label),
      h('div', { class: 'track' }, n ? h('div', { class: 'fill', style: `width:${(n / max) * 100}%` }) : null), h('span', { class: 'n' }, n)),
      `${label}: ${n} of ${D.applications.length} (${Math.round((100 * n) / total)}%)`)),
    h('p', { class: 'meta' }, 'Based on the emails matched to an application. A match can be wrong or missing.'));
}

const brief = (r, text, extra) => h('article', { class: 'item' }, avatar(r.company), h('div', { class: 'body' },
  h('div', { class: 'line' }, h('span', { class: 'title' }, r.company), extra, h('span', { class: 'right' }, day(r.received))),
  h('div', { class: 'meta clamp' }, text)));

function overview() {
  const need = todos();
  const weekAgo = new Date(Date.now() - 7 * 864e5).toISOString().slice(0, 10);
  const recent = D.replies.filter((r) => r.category !== 'noise');
  const tile = (n, label, ic, href, then) => h('a', { class: 'tile', href, onclick: then }, h('span', {}, icon(ic), label), h('b', {}, n));
  const panel = (title, href, rows, emptyText) => h('section', { class: 'card' }, h('div', { class: 'card-head' }, h('h2', {}, title), h('a', { href }, 'See all')), list(rows, emptyText));
  return [
    h('div', { class: 'tiles' },
      tile(need.length, 'Things to do', 'todo', '#todo'),
      tile(D.replies.filter((r) => ['interview', 'positive'].includes(r.category)).length, 'Interview emails', 'star', '#inbox', () => { ui.inbox = 'good'; }),
      tile(abroad().length, 'Ready to apply', 'queue', '#queue'),
      tile(D.applications.length, 'Applications sent', 'applications', '#applications'),
      tile(D.applications.filter((a) => a.date >= weekAgo).length, 'Sent in 7 days', 'clock', '#applications')),
    searchCard(),
    h('div', { class: 'two' },
      panel('Your to-do list', '#todo', need.slice(0, 5).map(([r]) => brief(r, r.todo || r.summary, deadlineBadge(r))), 'Nothing waiting on you.'),
      panel('Latest replies', '#inbox', recent.slice(0, 5).map((r) => brief(r, r.summary, catBadge(r.category))), 'No replies yet.')),
    h('div', { class: 'two' }, weeklyChart(), outcomeChart()),
  ];
}

// ── lists ──
const searchBox = (key, placeholder) => h('div', { class: 'search' }, icon('search'),
  h('input', { type: 'search', placeholder, value: ui[key], id: 'search', 'aria-label': placeholder, oninput: (e) => { ui[key] = e.target.value; ui.shown = 40; render(); } }));
const segmented = (key, options) => h('div', { class: 'segmented' }, options.map(([value, label]) => button(label, () => { ui[key] = value; ui.shown = 40; render(); }, ui[key] === value ? 'on' : '')));
const more = (total) => total > ui.shown ? h('div', { class: 'more' }, button(`Show more (${total - ui.shown} left)`, () => { ui.shown += 40; render(); })) : null;

function todo() {
  const groups = todos();
  const rest = D.replies.filter((r) => r.needs && !r.done && !waiting(r) && r.action !== 'none');
  return [
    groups.length ? null : empty('Nothing is waiting on you.'),
    KINDS.map(([kind, title, tone]) => {
      const mine = groups.filter((g) => g[0].action === kind);
      return mine.length ? [h('div', { class: 'group' }, h('h2', {}, title), badge(mine.length, tone)), h('div', { class: 'list' }, mine.map(todoItem))] : null;
    }),
    rest.length ? h('details', { open: !!ui.rest, ontoggle: (e) => { if (!!ui.rest !== e.target.open) { ui.rest = e.target.open; render(); } } },
      h('summary', {}, `Optional, answered or closed (${rest.length})`), ui.rest ? h('div', { class: 'list', style: 'margin-top:10px' }, grouped(rest).slice(0, 60).map(todoItem)) : null) : null,
  ];
}

function inbox() {
  const filters = {
    all: ['All', (r) => r.category !== 'noise'], good: ['Interviews', (r) => ['interview', 'positive'].includes(r.category)],
    rejected: ['Rejections', (r) => r.category === 'rejection'], auto: ['Automatic', (r) => r.category === 'auto_reply'], noise: ['Ignored', (r) => r.category === 'noise'],
  };
  const found = D.replies.filter(filters[ui.inbox][1]).filter((r) => match(ui.iq, r.company, r.subject, r.summary, r.sender, r.role));
  return [
    h('div', { class: 'toolbar' }, segmented('inbox', Object.entries(filters).map(([k, [label, f]]) => [k, `${label} ${D.replies.filter(f).length}`])), searchBox('iq', 'Search company, subject, sender')),
    list(found.slice(0, ui.shown).map(replyItem), 'Nothing here.'),
    more(found.length),
  ];
}

function queueItem(j) {
  const [detailBtn, box] = expander('job:' + j.key, 'Details', async () => {
    const d = await api('/api/job?key=' + encodeURIComponent(j.key));
    return [
      h('p', {}, h('strong', {}, 'CV match: '), d.match), h('p', { class: 'meta' }, d.reasons),
      d.warnings ? h('p', {}, badge('Unverified claims', 'warn'), ' ', d.warnings) : '',
      h('details', { open: true }, h('summary', {}, 'Cover letter'), h('pre', {}, d.letter || '(no letter)')),
      h('details', {}, h('summary', {}, 'Job posting'), h('pre', {}, d.description || '(no text stored)')),
    ];
  });
  const tone = j.score >= 75 ? ' high' : j.score >= 55 ? ' mid' : '';
  return h('article', { class: 'item' }, h('span', { class: 'score' + tone, title: 'Fit score out of 100' }, j.score), h('div', { class: 'body' },
    h('div', { class: 'line' }, h('span', { class: 'title' }, j.title), h('span', { class: 'right' }, j.added ? 'added ' + day(j.added) : '')),
    h('div', { class: 'meta' }, h('strong', {}, j.company), ' · ', place(j.where)),
    j.manual || j.visa || j.remote || j.track ? h('div', { class: 'line', style: 'margin-top:6px' }, j.manual ? badge('Added by you', 'info') : null, j.visa ? badge(j.visa, 'good') : null, j.remote ? badge('Says remote: check', 'warn') : null, j.track ? badge(j.track) : null) : null,
    h('div', { class: 'actions' }, button('Apply', () => startApply(j.key), 'primary', 'queue'), web(j.link, 'Posting'), fileButtons('job', j.key, j.files), detailBtn,
      button('I applied', () => jobAction(j, 'applied'), 'ghost push'), button('Not for me', () => jobAction(j, 'skip'), 'ghost')),
    box));
}

// Jobs in your home cities have their own page; "To apply" holds the jobs abroad
const abroad = () => D.queue.filter((j) => !j.near);
const nearby = () => D.queue.filter((j) => j.near);

// the date buttons, the "added since" box and the sort: the same on "To apply" and "Near you"
function dateTools(items) {
  const iso = (n) => new Date(Date.now() - n * 864e5).toLocaleDateString('sv');   // YYYY-MM-DD, local time
  const since = { any: '', today: iso(0), d3: iso(2), d7: iso(6), pick: ui.qfrom }[ui.qd] || '';
  const newer = (from) => items.filter((j) => j.added && j.added >= from).length;
  const picker = h('input', { type: 'date', value: ui.qfrom, max: iso(0), 'aria-label': 'Only offers added on or after this date', title: 'Only offers added on or after this date',
    onchange: (e) => { ui.qfrom = e.target.value; ui.qd = e.target.value ? 'pick' : 'any'; ui.shown = 40; render(); } });
  const bar = h('div', { class: 'toolbar' }, segmented('qd', [['any', 'Any date'], ['today', `Today ${newer(iso(0))}`], ['d3', `Last 3 days ${newer(iso(2))}`], ['d7', `Last 7 days ${newer(iso(6))}`]]),
    h('label', { class: 'datepick' }, 'Added since ', picker), segmented('qs', [['score', 'Best fit first'], ['new', 'Newest first']]));
  const apply = (rows) => {
    const out = rows.filter((j) => !since || (j.added && j.added >= since));
    if (ui.qs === 'new') out.sort((a, b) => (b.added || '').localeCompare(a.added || '') || b.score - a.score);
    return out;
  };
  return { bar, apply };
}

function queue() {
  const all = abroad();
  const f = { all: () => true, visa: (j) => !!j.visa, remote: (j) => j.remote };
  const dt = dateTools(all);
  const found = dt.apply(all.filter(f[ui.qf]).filter((j) => match(ui.qq, j.title, j.company, j.where)));
  return [
    h('div', { class: 'toolbar' }, segmented('qf', [['all', `All ${all.length}`], ['visa', `Visa mentioned ${all.filter(f.visa).length}`], ['remote', `Says remote ${all.filter(f.remote).length}`]]),
      searchBox('qq', 'Search title, company, place')),
    dt.bar,
    list(found.slice(0, ui.shown).map(queueItem), 'Nothing here.'),
    more(found.length),
  ];
}

// LinkedIn searches for entry-level software jobs from the past week; you open them yourself while signed in
const linkedinSearch = (city) => 'https://www.linkedin.com/jobs/search/?keywords=software%20developer&location=' + encodeURIComponent(`${city}, ${D.home.country}`) + '&f_TPR=r604800&f_E=2';

function near() {
  const all = nearby();
  const cities = D.home.cities.join(' and ');
  const dt = dateTools(all);
  const found = dt.apply(all.filter((j) => match(ui.tq, j.title, j.company, j.where)));
  return [
    h('section', { class: 'card' },
      h('h2', {}, `Find jobs in ${cities}`),
      h('p', { class: 'meta' }, 'Open a LinkedIn search yourself, copy the link of a job you like and paste it in Add a job (if a link cannot be read, paste the job text). Its CV and letter then appear below.'),
      h('div', { class: 'actions' }, D.home.cities.map((c) => web(linkedinSearch(c), `LinkedIn: ${c}`)), h('a', { class: 'btn', href: '#add' }, icon('add'), 'Add a job')),
      h('p', { class: 'meta', style: 'margin-top:10px' }, `These letters say you live in ${D.home.city} and can start now. They do not talk about moving or a visa.`)),
    h('div', { class: 'toolbar' }, searchBox('tq', 'Search title or company')),
    dt.bar,
    list(found.slice(0, ui.shown).map(queueItem), all.length ? 'Nothing here.' : 'No jobs near you yet. Add one from LinkedIn.'),
    more(found.length),
  ];
}

// Applications sent by email with no answer for 2 weeks. You tick who to write to; nothing goes out without your confirmation.
function followItem(f) {
  const [btn, box] = expander('fu:' + f.email, 'Message', async () => h('pre', {}, `To: ${f.email}\nSubject: ${f.subject}\n\n${f.body}`));
  const tick = h('input', { type: 'checkbox', class: 'tick', checked: ui.pick.has(f.email), 'aria-label': 'Follow up with ' + f.company,
    onchange: (e) => { if (e.target.checked) ui.pick.add(f.email); else ui.pick.delete(f.email); ui.sure = false; render(); } });
  return h('article', { class: 'item' }, tick, h('div', { class: 'body' },
    h('div', { class: 'line' }, h('span', { class: 'title' }, f.company), badge(`${f.days} days`, f.days >= 28 ? 'warn' : ''), h('span', { class: 'right' }, 'sent ' + day(f.sent))),
    h('div', { class: 'meta' }, `${f.role} · ${f.email}`),
    h('div', { class: 'actions' }, btn, button("Don't follow up", () => skipFollow(f), 'ghost push')),
    box));
}
const skipFollow = guard(async (f) => { await api('/api/followup/skip', { email: f.email }); ui.pick.delete(f.email); ui.sure = false; await load(); });
let following = null;
function watchFollow() {
  if (following) return;
  following = setInterval(guard(async () => {
    D.follow = await api('/api/followup');
    if (!D.follow.running) { clearInterval(following); following = null; ui.pick.clear(); await load(); toast((D.follow.log.trim().split('\n').pop() || 'Finished').replace('[followup] ', '')); }
    else if (current() === 'followup') render();
  }), 4000);
}
const sendFollow = guard(async () => {
  D.follow = await api('/api/followup/send', { emails: [...ui.pick], confirm: true });
  ui.sure = false;
  render();
  watchFollow();
});

function followupView() {
  if (!D.followups) return [empty('Close the dashboard window and open start_dashboard.bat again to use follow-ups.')];
  const due = D.followups.due;
  const here = new Set(due.map((f) => f.email));
  for (const e of [...ui.pick]) if (!here.has(e)) ui.pick.delete(e);
  const found = due.filter((f) => match(ui.fq, f.company, f.email, f.role));
  const choose = (rows) => { ui.pick = new Set(rows.map((f) => f.email)); ui.sure = false; render(); };
  const busy = D.follow.running;
  if (busy) watchFollow();
  const n = ui.pick.size;
  return [
    busy ? h('section', { class: 'card' }, h('h2', {}, 'Sending…'), h('p', { class: 'meta' }, 'There is a short pause between emails. Keep the dashboard window open.'), h('pre', {}, D.follow.log)) : null,
    h('div', { class: 'toolbar' }, button('Tick the 20 oldest', () => choose(found.slice(0, 20))), button(`Tick all ${found.length}`, () => choose(found)), button('Clear', () => choose([]), 'ghost'),
      busy || !n ? null : ui.sure
        ? [button(`Yes, send ${n} now`, sendFollow, 'primary', 'mail'), button('Cancel', () => { ui.sure = false; render(); }, 'ghost')]
        : button(`Send ${n} follow-up${n > 1 ? 's' : ''}`, () => { ui.sure = true; render(); }, 'primary', 'mail'),
      searchBox('fq', 'Search company or email')),
    h('p', { class: 'meta' }, `${due.length} with no answer for 2 weeks or more, oldest first. ${D.followups.sent} followed up so far. Each company gets one follow-up, in the same thread, with your CV. Sending a few dozen a day is safer for your Gmail account than all at once.`),
    list(found.slice(0, ui.shown).map(followItem), 'Nobody is due.'),
    more(found.length),
  ];
}

function appItem(a) {
  return h('article', { class: 'item' }, avatar(a.company), h('div', { class: 'body' },
    h('div', { class: 'line' }, h('span', { class: 'title' }, a.company), a.outcome ? catBadge(a.outcome) : badge(a.status === 'BOUNCED' ? 'Bounced' : 'No reply yet', a.status === 'BOUNCED' ? 'bad' : ''),
      h('span', { class: 'right' }, day(a.date))),
    h('div', {}, a.role),
    a.note ? h('div', { class: 'meta' }, a.note) : null,
    h('div', { class: 'meta' }, [a.type, a.contact].filter(Boolean).join(' · '), a.where ? [' · ', place(a.where)] : null),
    h('div', { class: 'actions' }, web(a.link, a.kind === 'spont' ? 'Company site' : 'Posting'), a.key ? fileButtons(a.kind, a.key, a.files) : null)));
}

function apps() {
  const f = {
    '': () => true, reply: (a) => ['interview', 'positive', 'question', 'redirect'].includes(a.outcome), rejection: (a) => a.outcome === 'rejection',
    none: (a) => !a.outcome && a.status !== 'BOUNCED', bounced: (a) => a.status === 'BOUNCED',
  };
  const labels = { '': 'All', reply: 'Positive or asking', rejection: 'Rejected', none: 'Nothing yet', bounced: 'Bounced' };
  const found = D.applications.filter(f[ui.ao]).filter((a) => match(ui.aq, a.company, a.role, a.where, a.contact));
  return [
    h('div', { class: 'toolbar' }, segmented('ao', Object.keys(f).map((k) => [k, `${labels[k]} ${D.applications.filter(f[k]).length}`])), searchBox('aq', 'Search company, role, place, email')),
    list(found.slice(0, ui.shown).map(appItem), 'Nothing here.'),
    more(found.length),
  ];
}

// ── add a job ──
let A = null;            // progress of the last "add" run
let addTimer = null;

function addResults() {
  if (!A || !A.items.length) return [];
  const label = { waiting: ['Waiting', ''], working: ['Working…', 'warn'], done: ['Ready', 'good'], already: ['Already applied', 'warn'], error: ['Could not do it', 'bad'] };
  return [h('div', { class: 'group' }, h('h2', {}, A.running ? 'Working on it (a few minutes per job)' : 'Last run')), h('div', { class: 'list' }, A.items.map((i) => {
    const job = D.queue.find((j) => j.key === i.key);
    const [text, tone] = label[i.state] || label.waiting;
    return h('article', { class: 'item' }, avatar(i.company || '?'), h('div', { class: 'body' },
      h('div', { class: 'line' }, h('span', { class: 'title' }, i.title || i.input), i.company ? h('span', {}, i.company) : null, badge(text, tone)),
      h('div', {}, i.message),
      i.state === 'done' ? h('div', { class: 'meta' }, [i.location, i.score != null ? `fit score ${i.score}` : '', i.match, i.language ? `written in ${i.language}` : ''].filter(Boolean).join(' · ')) : null,
      (i.warnings || []).map((w) => h('div', { style: 'margin-top:4px' }, badge('Check', 'warn'), ' ', w)),
      job ? h('div', { class: 'actions' }, button('Apply', () => startApply(job.key), 'primary', 'queue'), web(job.link, 'Posting'), fileButtons('job', job.key, job.files)) : null));
  }))];
}

function drawAdd() {
  const box = $('#add-status');
  if (!box) return;
  box.replaceChildren(...addResults().flat().filter(Boolean));
  $('#add-btn').disabled = !!(A && A.running);
}

const pollAdd = guard(async () => {
  const was = A && A.running;
  A = await api('/api/add');
  if (A.running) { if (!addTimer) addTimer = setInterval(pollAdd, 3000); drawAdd(); return; }
  clearInterval(addTimer);
  addTimer = null;
  if (was) {
    if (A.items.every((i) => i.state === 'done' || i.state === 'already')) ui.add = { links: '', text: '', title: '', company: '', location: '' };
    await load();
    toast('Finished: see the result below');
  } else drawAdd();
});

const submitAdd = guard(async () => {
  $('#add-btn').disabled = true;
  try { A = await api('/api/add', ui.add); } finally { $('#add-btn').disabled = false; }
  drawAdd();
  if (!addTimer) addTimer = setInterval(pollAdd, 3000);
});

function addView() {
  const bind = (key) => (e) => { ui.add[key] = e.target.value; };
  const area = (key, label, rows, placeholder) => h('label', {}, label, h('textarea', { id: 'add-' + key, rows, placeholder, oninput: bind(key) }, ui.add[key]));
  const line = (key, label) => h('label', {}, label, h('input', { id: 'add-' + key, value: ui.add[key], oninput: bind(key) }));
  const mine = D.queue.filter((j) => j.manual);
  if (A === null) { A = { running: false, items: [] }; setTimeout(pollAdd, 0); }
  setTimeout(drawAdd, 0);
  return [
    h('section', { class: 'card' },
      area('links', 'Job links, one per line', 3, 'https://www.linkedin.com/jobs/view/…'),
      area('text', 'Or paste the job description, if a link cannot be read', 7, 'Paste the whole description here. One job at a time.'),
      h('details', { open: !!(ui.add.title || ui.add.company || ui.add.location) || !!ui.fields, ontoggle: (e) => { ui.fields = e.target.open; } },
        h('summary', {}, 'Title, company or place read wrong? Type them'),
        h('div', { class: 'fields' }, line('title', 'Job title'), line('company', 'Company'), line('location', 'City, country'))),
      h('div', { class: 'actions' }, h('button', { type: 'button', class: 'primary', id: 'add-btn', onclick: submitAdd }, icon('file'), 'Create CV and cover letter')),
      h('p', { class: 'meta', style: 'margin-top:10px' }, 'The CV is built from your profile, and your local model writes the opening of the letter. Read both before you send them.')),
    h('div', { id: 'add-status' }),
    mine.length ? [h('div', { class: 'group' }, h('h2', {}, 'Added by you, not applied yet'), badge(mine.length, 'info')), h('div', { class: 'list' }, mine.map(queueItem))] : null,
  ];
}

// ── applying to one job ──
let P = null;             // state of the job being applied to
let applyTimer = null;
let shownSeq = '';        // the panel is only redrawn when something changed, so typing and the send confirmation are not wiped

const startApply = guard(async (key) => { P = await api('/api/apply', { key }); shownSeq = ''; drawApply(); watchApply(); });
const answerApply = guard(async (a, extra) => { P = await api('/api/apply/answer', { a, seq: P.seq, ...extra }); P.step = 'working'; shownSeq = ''; drawApply(); watchApply(); });
const closeApply = guard(async () => { await api('/api/apply/stop', {}); P = null; drawApply(); await load(); });
function watchApply() { if (!applyTimer) applyTimer = setInterval(pollApply, 1500); }
const pollApply = guard(async () => {
  P = await api('/api/apply');
  if (!P.job || P.step === 'finished') {
    clearInterval(applyTimer);
    applyTimer = null;
    drawApply();
    if (P.job) await load();
    return;
  }
  drawApply();
  watchApply();
});

const btn = (label, onclick, primary) => button(label, onclick, primary ? 'primary' : '');

function sendButton() {
  const b = btn('Send this email', () => {
    if (b.dataset.sure) { b.disabled = true; answerApply('y', { confirm: true }); return; }
    b.dataset.sure = '1';
    b.textContent = `Yes, send it to ${P.email.to}`;
  }, true);
  return b;
}

function reportBlock() {
  const r = P.report;
  if (!r) return null;
  return h('div', {}, h('p', {}, `Filled ${r.filled} field(s).`),
    r.drafts.length ? h('div', {}, h('strong', {}, 'Written for you, blue in the form. Read and edit each one:'),
      r.drafts.map((d) => h('details', {}, h('summary', {}, d.label), h('pre', {}, d.text), d.warning ? h('div', {}, badge('Check these claims', 'bad'), ' ', d.warning) : null))) : null,
    r.flags.length ? h('div', {}, h('strong', {}, 'Left for you, red in the form:'), h('ul', {}, r.flags.map((f) => h('li', {}, f.label)))) : null);
}

function applyStep() {
  const s = P.step;
  if (s === 'email' && P.email) return [
    h('p', {}, 'This job is applied to by email. Read it first.'),
    h('div', {}, h('strong', {}, 'To: '), P.email.to), h('div', {}, h('strong', {}, 'Subject: '), P.email.subject),
    h('div', {}, h('strong', {}, 'Attached: '), P.email.files.join(', ') || 'NOTHING: the CV is missing'), h('pre', {}, P.email.body),
    h('div', { class: 'actions' }, P.email.files.length ? sendButton() : null, btn('Change subject', () => answerApply('e')), btn('Open in Gmail, I send it', () => answerApply('m')), btn('Not now', () => answerApply('n')))];
  if (s === 'subject') {
    const field = h('input', { id: 'apply-subject', value: P.email ? P.email.subject : '' });
    return [h('label', {}, 'New subject', field), h('div', { class: 'actions' }, btn('Use this subject', () => answerApply('', { text: field.value }), true))];
  }
  if (s === 'submitted') return [reportBlock(),
    h('p', {}, h('strong', {}, 'Check the form in the browser window and press Submit there yourself.'), ' Then tell me:'),
    h('div', { class: 'actions' }, btn('I submitted it', () => answerApply('d'), true), btn('Later, keep it', () => answerApply('s')), btn('Not for me', () => answerApply('r')))];
  if (s === 'watching') return [h('p', {}, 'I could not reach the form by myself. In the browser window, click through to the application. I fill it when it appears (up to 3 minutes).'),
    h('div', { class: 'actions' }, btn('Stop waiting', () => answerApply('')))];
  if (s === 'captcha') return [h('p', {}, 'The site shows a security check. Solve it yourself in the browser window, wait until you see the form, then press:'),
    h('div', { class: 'actions' }, btn('I can see the form', () => answerApply(''), true))];
  if (s === 'continue') return [h('p', {}, P.question), h('div', { class: 'actions' }, btn('Continue', () => answerApply(''), true))];
  if (s === 'finished') return [h('p', {}, h('strong', {}, P.outcome)), reportBlock()];
  return [h('p', {}, 'Working: opening the browser and your files…')];
}

function drawApply() {
  const box = $('#apply');
  if (!P || !P.job) { box.hidden = true; box.replaceChildren(); return; }
  const mark = [P.job, P.seq, P.step, P.report ? P.report.filled : '', P.email ? P.email.subject : ''].join('|');
  box.hidden = false;
  if (mark === shownSeq) { const log = $('#apply-log'); if (log) log.textContent = P.log; return; }
  shownSeq = mark;
  box.replaceChildren(...[
    h('div', { class: 'line' }, h('span', { class: 'title' }, P.title), h('span', { class: 'mute' }, P.company),
      h('span', { class: 'right' }, btn(P.step === 'finished' ? 'Close' : 'Cancel', closeApply))),
    ...applyStep(),
    h('details', {}, h('summary', {}, 'What happened'), h('pre', { id: 'apply-log' }, P.log)),
  ].filter(Boolean));
}

// ── page ──
const VIEWS = {
  overview: { label: 'Overview', draw: overview, sub: () => 'What is happening with your job search' },
  todo: { label: 'To do', draw: todo, sub: () => 'Written by your local model from each email. Check the email before acting.', count: () => todos().length },
  add: { label: 'Add a job', draw: addView, sub: () => 'Found one yourself? Get a CV and cover letter for it.' },
  queue: { label: 'To apply', draw: queue, sub: () => 'CV and letter are ready. You always press Submit yourself.', count: () => abroad().length },
  near: { label: 'Near you', draw: near, sub: () => 'Jobs in your home cities: no move and no work permit.', count: () => nearby().length },
  followup: { label: 'Follow up', draw: followupView, sub: () => 'No answer after 2 weeks. Nothing is sent until you confirm.', count: () => (D.followups ? D.followups.due.length : 0) },
  inbox: { label: 'Inbox', draw: inbox, sub: () => 'Replies about your applications' },
  applications: { label: 'Applications', draw: apps, sub: () => 'Everything you have sent', count: () => D.applications.length },
};
const current = () => (VIEWS[location.hash.slice(1)] ? location.hash.slice(1) : 'overview');

function statusBox() {
  const s = D.search || {};
  $('#search-status').replaceChildren(
    h('strong', {}, h('span', { class: 'dot' + (s.running ? ' live' : '') }), !s.known ? (s.asked ? 'No scheduled search' : 'Checking…') : s.running ? 'Searching now' : 'Search is idle'),
    h('div', {}, !s.known ? '' : s.running ? (STEPS.find((x) => x[0] === s.step) || ['', s.since ? 'started ' + when(s.since) : ''])[1] : 'next: ' + when(s.next)));
}

function render() {
  if (!D) return;
  const name = current();
  const view = VIEWS[name];
  const active = document.activeElement;
  const typing = active && active.id && /^(INPUT|TEXTAREA)$/.test(active.tagName) ? active.id : '';
  const caret = typing ? active.selectionStart : 0;
  $('#title').textContent = view.label;
  $('#subtitle').textContent = view.sub();
  $('#view').replaceChildren(...view.draw().flat(3).filter(Boolean));
  if (typing) { const s = document.getElementById(typing); if (s) { s.focus(); s.setSelectionRange(caret, caret); } }
  $('#tabs').replaceChildren(...Object.entries(VIEWS).map(([key, v]) => h('a', { href: '#' + key, class: key === name ? 'on' : '', 'aria-current': key === name ? 'page' : null },
    icon(key), v.label, v.count && v.count() ? h('span', { class: 'count' }, v.count()) : null)));
  $('#tip').hidden = true;
  statusBox();
  mailStatus(D.mail);
}

const load = guard(async () => { D = await api('/api/data'); render(); });

// the search status changes on its own: look every 15 seconds, redraw only what shows it
setInterval(async () => {
  if (!D || document.hidden) return;
  let s;
  try { s = await api('/api/status'); } catch { return; }
  const changed = JSON.stringify(s) !== JSON.stringify(D.search);
  const finished = D.search && D.search.running && !s.running;
  D.search = s;
  if (finished) await load();
  else if (changed) { statusBox(); if (current() === 'overview') render(); }
}, 15000);

// ── mail check ──
let polling = null;
function mailStatus(m) {
  $('#mail-btn').disabled = m.running;
  $('#mail-btn').textContent = m.running ? 'Checking mail…' : 'Check mail now';
  $('#mail-info').textContent = m.running ? 'This can take a few minutes' : m.last ? `Mail checked ${when(m.last.replace(' ', 'T'))}` : '';
  if (m.running && !polling) polling = setInterval(poll, 4000);
}
const poll = guard(async () => {
  const m = await api('/api/mail');
  D.mail = m;
  mailStatus(m);
  if (m.running) return;
  clearInterval(polling);
  polling = null;
  await load();
  const line = (m.log.split('\n').find((l) => l.startsWith('[mail]') && l.includes('new repl')) || '').replace('[mail] ', '').split(';')[0];
  toast(m.ok ? (line || 'Mail check finished') : 'Mail check failed. See data/logs/dashboard_mail.log');
});
$('#mail-btn').addEventListener('click', guard(async () => { D.mail = await api('/api/mailcheck', {}); mailStatus(D.mail); }));

pollApply();            // an application started before the page was reloaded
addEventListener('hashchange', () => { ui.shown = 40; render(); scrollTo(0, 0); });
// refresh quietly every 2 minutes, unless you are typing or reading something you opened
setInterval(() => { if (!document.hidden && !Object.keys(ui.open).length && !/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement ? document.activeElement.tagName : '')) load(); }, 120000);
setTimeout(guard(async () => { if (D) { D.search = await api('/api/status'); statusBox(); if (current() === 'overview') render(); } }), 3500);
load();
