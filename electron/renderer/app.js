// Auto Clipper window. Talks to the Python backend (app/server.py) over http://127.0.0.1 with a per-run token.
'use strict';

const $ = (id) => document.getElementById(id);
const S = { base: '', token: '', st: null, cfg: null, job: null, queue: [], queueRan: false, result: null,
  research: { items: [], shown: 24, checked: new Set(), plats: new Set() }, links: null, lkCurrent: null };

// ---------------- helpers ----------------
function el(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') e.className = v;
    else if (k === 'text') e.textContent = v;
    else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else if (k === 'style') e.style.cssText = v;
    else e.setAttribute(k, v === true ? '' : v);
  }
  for (const c of kids.flat()) if (c != null && c !== false) e.append(c.nodeType ? c : document.createTextNode(String(c)));
  return e;
}
const fileUrl = (p) => p ? `${S.base}/file?path=${encodeURIComponent(p)}&token=${S.token}` : '';
const srcUrl = (s) => `${S.base}${s}${s.includes('?') ? '&' : '?'}token=${S.token}`;
async function api(path, body) {
  const opt = { headers: { 'X-Token': S.token } };
  if (body !== undefined) { opt.method = 'POST'; opt.headers['Content-Type'] = 'application/json'; opt.body = JSON.stringify(body); }
  const r = await fetch(S.base + path, opt);
  return r.json();
}
function toast(text, kind) {
  const t = $('toast');
  t.textContent = text;
  t.className = 'toast' + (kind ? ' ' + kind : '');
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.add('hidden'), 2800);
}
function notify(title, body, ok = true) {
  toast(`${ok ? '✓' : '⚠'} ${title}${body ? ' · ' + body : ''}`, ok ? '' : 'warn');
  window.shell.notify(title, body, ok);
}
async function copy(text, what = 'Đã copy') { await window.shell.copy(text); toast(what); }
function human(n) {
  const u = ['B', 'KB', 'MB', 'GB'];
  let i = 0;
  while (n >= 1024 && i < 3) { n /= 1024; i++; }
  return i < 2 ? `${n.toFixed(0)} ${u[i]}` : `${n.toFixed(1)} ${u[i]}`;
}
const mmss = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;
function views(n) {
  if (!n) return '';
  if (n >= 1e9) return (n / 1e9).toFixed(1).replace(/\.0$/, '') + 'B';
  if (n >= 1e6) return (n / 1e6).toFixed(1).replace(/\.0$/, '') + 'M';
  if (n >= 1e3) return (n / 1e3).toFixed(1).replace(/\.0$/, '') + 'K';
  return String(n);
}
function age(h) {
  if (h == null) return '';
  if (h < 1) return 'vừa đăng';
  if (h < 24) return `${Math.round(h)} giờ trước`;
  if (h < 24 * 30) return `${Math.round(h / 24)} ngày trước`;
  if (h < 24 * 365) return `${Math.round(h / 24 / 30)} tháng trước`;
  return `${Math.round(h / 24 / 365)} năm trước`;
}
function parseTime(t) {          // "1:23:45", "12:30", "90" -> seconds; "" -> 0
  t = String(t || '').trim();
  if (!t) return 0;
  const p = t.split(':').map(Number);
  if (p.some(isNaN)) return NaN;
  return p.reduce((a, b) => a * 60 + b, 0);
}
const fmtTime = (s) => {
  if (!s) return '';
  const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = Math.floor(s % 60);
  return h ? `${h}:${String(m).padStart(2, '0')}:${String(x).padStart(2, '0')}` : `${m}:${String(x).padStart(2, '0')}`;
};
function seg(container, pairs, value, onChange) {
  const box = typeof container === 'string' ? $(container) : container;
  box.innerHTML = '';
  box.value = value;
  for (const [k, label] of pairs) {
    const b = el('button', { class: k === value ? 'on' : '', text: label, type: 'button' });
    b.dataset.k = k;
    b.onclick = () => { box.value = k; [...box.children].forEach((c) => c.classList.toggle('on', c === b)); onChange && onChange(k); };
    box.append(b);
  }
  return box;
}
function setSeg(id, value) {
  const box = $(id);
  box.value = value;
  const i = [...box.children].findIndex((c) => c.dataset.k === value);
  [...box.children].forEach((c, j) => c.classList.toggle('on', j === i));
}
function fillSelect(sel, pairs, value) {
  sel.innerHTML = '';
  for (const [k, l] of pairs) sel.append(el('option', { value: k, text: l }));
  if (value != null) sel.value = value;
}
function modal(content, onClose) {
  const m = $('modal'), box = $('modal-box');
  box.innerHTML = '';
  const close = () => { m.classList.add('hidden'); box.innerHTML = ''; document.removeEventListener('keydown', esc); onClose && onClose(); };
  const esc = (e) => { if (e.key === 'Escape') close(); };
  box.append(el('button', { class: 'modal-close', text: '×', onclick: close }), content);
  m.classList.remove('hidden');
  m.onclick = (e) => { if (e.target === m) close(); };
  document.addEventListener('keydown', esc);
  return close;
}
function ask(title, value = '', okText = 'OK') {
  return new Promise((resolve) => {
    const inp = el('input', { type: 'text', value });
    let done = false;
    const finish = (v) => { if (!done) { done = true; resolve(v); close(); } };
    const box = el('div', { class: 'dialog' }, el('h3', { text: title }), inp,
      el('div', { class: 'row' }, el('button', { class: 'btn', text: 'Huỷ', onclick: () => finish(null) }),
        el('button', { class: 'btn primary', text: okText, onclick: () => finish(inp.value.trim()) })));
    inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') finish(inp.value.trim()); });
    const close = modal(box, () => { if (!done) { done = true; resolve(null); } });
    setTimeout(() => inp.focus(), 30);
  });
}
function popMenu(anchor, entries) {
  const m = $('menu');
  m.innerHTML = '';
  for (const e of entries) {
    if (e === '-') m.append(el('hr'));
    else if (e.label && !e.fn) m.append(el('div', { class: 'lbl', text: e.label }));
    else m.append(el('button', { text: e.text, onclick: () => { hide(); e.fn(); } }));
  }
  const r = anchor.getBoundingClientRect();
  m.classList.remove('hidden');
  m.style.left = Math.min(r.left, innerWidth - m.offsetWidth - 10) + 'px';
  m.style.top = Math.min(r.bottom + 4, innerHeight - m.offsetHeight - 10) + 'px';
  const hide = () => { m.classList.add('hidden'); document.removeEventListener('mousedown', out, true); };
  const out = (ev) => { if (!m.contains(ev.target)) hide(); };
  setTimeout(() => document.addEventListener('mousedown', out, true), 0);
}
function armDelete(btn, fn, armedText = 'Chắc chắn?') {
  btn.onclick = () => {
    if (btn.classList.contains('armed')) return fn();
    const old = btn.textContent;
    btn.classList.add('armed');
    btn.textContent = armedText;
    setTimeout(() => { btn.classList.remove('armed'); btn.textContent = old; }, 3500);
  };
}

// ---------------- navigation ----------------
function show(page) {
  document.querySelectorAll('.page').forEach((p) => p.classList.toggle('active', p.id === 'page-' + page));
  document.querySelectorAll('.nav').forEach((b) => b.classList.toggle('active', b.dataset.page === page));
  $('main').scrollTop = 0;
  if (page === 'projects') loadProjects();
  if (page === 'links') loadLinks();
}
document.querySelectorAll('.nav').forEach((b) => (b.onclick = () => show(b.dataset.page)));
$('side-job').onclick = () => { show('create'); setTimeout(() => $('prog').scrollIntoView({ block: 'center' }), 50); };

// ---------------- settings sync ----------------
let saveTimer = null;
function saveCfg(part, now = false) {
  Object.assign(S.cfg, part);
  S._pending = Object.assign(S._pending || {}, part);
  clearTimeout(saveTimer);
  const go = async () => {
    const p = S._pending; S._pending = null;
    if (!p) return;
    const r = await api('/api/config', p);
    if (r.cfg) S.cfg = r.cfg;
    providerHint();
  };
  if (now) return go();
  saveTimer = setTimeout(go, 350);
}

// =====================================================================
// CREATE PAGE
// =====================================================================
const NUMS = [['0', 'Tự động'], ['3', '3'], ['5', '5'], ['8', '8'], ['10', '10']];
const FRAMINGS = [['auto', 'Tự động'], ['center', 'Cắt giữa'], ['blur', 'Nền mờ']];
const COLORS = ['', 'FFE600', '22D3EE', 'FF4FA3', '5BFF6B', 'FFFFFF'];
const STEPS = ['Tải video', 'Chép lời', 'Phân tích hình ảnh', 'Chọn đoạn hay', 'Lên khung từng cảnh', 'Dựng clip'];
const STEP_AT = [0.0, 0.15, 0.30, 0.45, 0.55, 0.65];
const SCORE_PARTS = [['hook', 'Hook'], ['flow', 'Flow'], ['value', 'Value'], ['trend', 'Trend']];

function buildCreate() {
  const c = S.cfg, st = S.st;
  seg('provider', st.providers, c.provider || 'offline', (v) => { saveCfg({ provider: v }); providerHint(); });
  const n = String(c.num_clips || 0);
  const preset = NUMS.some(([k]) => k === n);
  seg('num', NUMS, preset ? n : '', (v) => { $('num-custom').value = ''; $('num-custom').style.borderColor = ''; saveCfg({ num_clips: +v }); });
  if (!preset) $('num-custom').value = n;
  $('num-custom').oninput = () => {
    const t = $('num-custom').value.trim();
    if (!t) { seg('num', NUMS, '0', (v) => saveCfg({ num_clips: +v })); saveCfg({ num_clips: 0 }); return; }
    const ok = /^\d+$/.test(t) && +t >= 1 && +t <= 60;
    $('num-custom').style.borderColor = ok ? 'var(--accent)' : 'var(--danger)';
    if (ok) { [...$('num').children].forEach((b) => b.classList.remove('on')); $('num').value = ''; saveCfg({ num_clips: +t }); }
  };
  seg('length', st.lengths, c.length || 'auto', (v) => saveCfg({ length: v }));
  fillSelect($('genre'), st.genres, c.genre || 'auto');
  $('genre').onchange = () => saveCfg({ genre: $('genre').value });
  $('range-start').value = fmtTime(c.range_start);
  $('range-end').value = fmtTime(c.range_end);
  for (const id of ['range-start', 'range-end']) {
    $(id).onchange = () => {
      const v = parseTime($(id).value);
      $(id).style.borderColor = isNaN(v) ? 'var(--danger)' : '';
      if (!isNaN(v)) saveCfg({ [id === 'range-start' ? 'range_start' : 'range_end']: v });
    };
  }
  seg('framing', FRAMINGS, c.framing || 'auto', (v) => saveCfg({ framing: v }));
  $('topic').value = c.topic || '';
  $('topic').onchange = () => saveCfg({ topic: $('topic').value.trim() });

  fillSelect($('preset'), st.caption_presets, c.caption_preset || 'classic');
  const presetImg = () => { $('preset-img').src = fileUrl(`${st.assets}/presets/${$('preset').value}.png`); };
  $('preset').onchange = () => { presetImg(); saveCfg({ caption_preset: $('preset').value }); };
  presetImg();
  const sw = $('swatches');
  sw.innerHTML = '';
  for (const col of COLORS) {
    const b = el('div', { class: 'sw' + ((c.cap_color || '') === col ? ' on' : ''), text: col ? '' : 'A', title: col ? '#' + col : 'Màu của mẫu' });
    if (col) b.style.background = '#' + col;
    b.onclick = () => { [...sw.children].forEach((x) => x.classList.toggle('on', x === b)); saveCfg({ cap_color: col }); };
    sw.append(b);
  }
  for (const k of ['captions', 'hook', 'jumpcut', 'emphasis', 'progress_bar', 'keep_original', 'bilingual']) {
    $(k).checked = c[k] !== undefined ? !!c[k] : ['captions', 'hook', 'jumpcut', 'emphasis', 'keep_original'].includes(k);
    $(k).onchange = () => saveCfg({ [k]: $(k).checked });
  }
  const mk = $('markets');
  mk.innerHTML = '';
  const sel = new Set((c.markets || []).filter((k) => st.markets.some(([m]) => m === k)));
  const mkPaint = () => {
    [...mk.children].forEach((b) => b.classList.toggle('on', sel.has(b.dataset.k)));
    $('mk-count').textContent = sel.size; $('mk-count').classList.toggle('hidden', !sel.size);
    $('mk-hint').textContent = sel.size
      ? `Sẽ bản địa hoá cho: ${st.markets.filter(([k]) => sel.has(k)).map(([, l]) => l).join(', ')}. Cần AI (Claude/ChatGPT/Gemini/API) để dịch; Offline chỉ tạo lịch đăng.`
      : 'Không chọn = giữ ngôn ngữ của video. Chọn nước muốn nhắm tới: mỗi clip có thêm 1 bản cho mỗi nước với phụ đề, tiêu đề hook, caption, hashtag và từ khoá viết lại bằng tiếng bản địa, kèm lịch đăng theo giờ nước đó.';
  };
  for (const [k, l] of st.markets) {
    const b = el('button', { class: 'chip', text: l, type: 'button' });
    b.dataset.k = k;
    b.onclick = () => { sel.has(k) ? sel.delete(k) : sel.add(k); mkPaint(); saveCfg({ markets: [...sel] }); };
    mk.append(b);
  }
  mkPaint();
  providerHint();

  $('steps').innerHTML = '';
  STEPS.forEach((s) => $('steps').append(el('span', { class: 'step', text: '○  ' + s })));
  $('pick-video').onclick = async () => { const p = await window.shell.pickFile('video'); if (p) $('src').value = p; };
  $('go').onclick = () => startJob();
  $('src').addEventListener('keydown', (e) => { if (e.key === 'Enter') startJob(); });
  $('cancel').onclick = () => { if (S.queue.length) { S.queue = []; updQueue(); } api('/api/job/cancel', {}); setStatus('Đang huỷ...'); };
  $('log-toggle').onclick = () => {
    const h = $('log').classList.toggle('hidden');
    $('log-toggle').textContent = h ? 'Chi tiết ▾' : 'Chi tiết ▴';
    if (!h) $('log').scrollTop = $('log').scrollHeight;
  };
  $('res-sort').onchange = () => S.result && showResults(S.result, false);
  $('res-open').onclick = () => S.result && window.shell.openPath(S.result.out_dir);
  // drop a video file anywhere on the create page
  const page = $('page-create');
  page.addEventListener('dragover', (e) => e.preventDefault());
  page.addEventListener('drop', (e) => {
    e.preventDefault();
    const f = e.dataTransfer.files[0];
    if (f && f.path) $('src').value = f.path;
    else { const t = e.dataTransfer.getData('text'); if (t) $('src').value = t; }
  });
}

function providerHint() {
  const p = $('provider').value, h = $('provider-hint'), c = S.cfg;
  const label = (S.st.providers.find(([k]) => k === p) || [, p])[1];
  h.className = 'hint';
  if (p === 'offline') h.textContent = 'Offline: miễn phí, chọn đoạn theo âm lượng, chuyển động và câu mở đầu. Dùng AI để có đoạn chọn, điểm viral, hook và caption hay hơn.';
  else if (p === 'custom' && !(c.base_urls || {}).custom) { h.textContent = 'Chưa nhập địa chỉ API tuỳ chỉnh — vào Cài đặt → Tài khoản AI.'; h.className = 'hint err'; }
  else if (!(c.keys || {})[p]) { h.textContent = `Chưa có API key ${label} — vào Cài đặt để thêm.`; h.className = 'hint err'; }
  else h.textContent = `Dùng ${label} · model ${(c.models || {})[p] || '(chưa chọn model)'} · trả phí theo lượt dùng.`;
}

function setStatus(text, kind) { $('status').textContent = text; $('status').className = 'status' + (kind ? ' ' + kind : ''); }
function setStep(frac, failed) {
  let cur = 0;
  STEP_AT.forEach((a, i) => { if (frac >= a) cur = i; });
  [...$('steps').children].forEach((l, i) => {
    if (frac >= 1 || i < cur) { l.className = 'step done'; l.textContent = '✓  ' + STEPS[i]; }
    else if (i === cur) { l.className = 'step ' + (failed ? 'fail' : 'cur'); l.textContent = (failed ? '✕  ' : '●  ') + STEPS[i]; }
    else { l.className = 'step'; l.textContent = '○  ' + STEPS[i]; }
  });
}
function setProgress(f, text) {
  $('bar').style.width = (f * 100).toFixed(1) + '%';
  $('pct').textContent = Math.round(f * 100) + '%';
  $('side-bar').style.width = (f * 100).toFixed(1) + '%';
  if (text) { setStatus(text); $('side-job-text').textContent = `${Math.round(f * 100)}% · ${text}`; }
  setStep(f);
}

async function startJob() {
  if (S.job) return;
  const msg = $('create-msg');
  msg.className = 'hint err';
  const src = $('src').value.trim().replace(/^"|"$/g, '');
  if (!src) { msg.textContent = 'Dán link hoặc chọn file video trước.'; return false; }
  const t = $('num-custom').value.trim();
  if (t && !(/^\d+$/.test(t) && +t >= 1 && +t <= 60)) { msg.textContent = 'Số clip phải là số từ 1 đến 60.'; return false; }
  const rs = parseTime($('range-start').value), re = parseTime($('range-end').value);
  if (isNaN(rs) || isNaN(re)) { msg.textContent = 'Khoảng thời gian không hợp lệ. Ví dụ: 1:30 hoặc 1:02:00.'; return false; }
  if (re && re - rs < 30) { msg.textContent = 'Khoảng thời gian xử lý phải dài ít nhất 30 giây.'; return false; }
  msg.textContent = '';
  const cfg = {
    provider: $('provider').value, num_clips: t ? +t : +($('num').value || 0), length: $('length').value,
    genre: $('genre').value, range_start: rs, range_end: re, framing: $('framing').value, topic: $('topic').value.trim(),
    caption_preset: $('preset').value,
  };
  for (const k of ['captions', 'hook', 'jumpcut', 'emphasis', 'progress_bar', 'keep_original', 'bilingual']) cfg[k] = $(k).checked;
  clearTimeout(saveTimer);
  if (S._pending) { Object.assign(cfg, S._pending, cfg); S._pending = null; }
  const r = await api('/api/job/start', { src, cfg });
  if (r.error) { msg.textContent = r.error; return false; }
  Object.assign(S.cfg, cfg);
  S.job = r.id;
  $('results').classList.add('hidden');
  $('log').textContent = '';
  $('prog').classList.remove('hidden');
  $('side-job').classList.remove('hidden');
  setProgress(0, 'Đang bắt đầu...');
  $('go').disabled = true; $('go').textContent = 'Đang xử lý...';
  $('cancel').disabled = false;
  $('prog').scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  return true;
}

function enqueue(urls, front = false) {
  urls = urls.filter((u) => !S.queue.includes(u));
  S.queue = front ? urls.concat(S.queue) : S.queue.concat(urls);
  updQueue();
  show('create');
  if (!S.job) startNext();
}
function updQueue() {
  $('queue-lbl').textContent = S.queue.length ? `Hàng chờ: còn ${S.queue.length} video sẽ được cắt tiếp theo.` : '';
}
async function startNext() {
  if (S.job || !S.queue.length) return;
  const url = S.queue.shift();
  S.queueRan = true;
  updQueue();
  $('src').value = url;
  const ok = await startJob();
  if (!ok) { S.queue.unshift(url); updQueue(); }
}

function onJobDone({ result, error }) {
  S.job = null;
  $('go').disabled = false; $('go').textContent = 'Tạo clip →';
  $('cancel').disabled = true;
  $('side-job').classList.add('hidden');
  if (error) {
    setStatus(error, 'err');
    setStep(parseFloat($('bar').style.width) / 100 || 0, true);
    $('log').textContent += '\n' + error + '\n';
  } else {
    setProgress(1);
    setStep(1);
    setStatus(`Xong! Đã tạo ${result.clips.length} clip.` + (result.note ? '\n' + result.note : ''), result.note ? 'warn' : 'ok');
    $('log').classList.add('hidden'); $('log-toggle').textContent = 'Chi tiết ▾';
    showResults(result);
    setTimeout(() => $('results').scrollIntoView({ behavior: 'smooth' }), 120);
  }
  const left = S.queue.length;
  if (error && error !== 'Đã huỷ.') notify('Tạo clip lỗi', error.split('\n')[0].slice(0, 140), false);
  else if (!error) notify('Tạo clip xong', `${result.clips.length} clip` + (left ? ` · còn ${left} video trong hàng chờ` : ''));
  if (S.queue.length && error !== 'Đã huỷ.') setTimeout(startNext, 1500);
  else if (S.queueRan && !S.queue.length) { S.queueRan = false; if (!error) notify('Hàng chờ đã cắt xong', 'Tất cả video trong hàng chờ đã xử lý'); }
}

function scoreClass(v) { return v >= 80 ? '' : v >= 60 ? ' mid' : ' low'; }

function showResults(res, fresh = true) {
  S.result = res;
  $('res-title').textContent = `Kết quả · ${res.clips.length} clip`;
  const grid = $('res-grid');
  grid.innerHTML = '';
  const clips = [...res.clips];
  if ($('res-sort').value === 'time') clips.sort((a, b) => (a.start || 0) - (b.start || 0) || !!a.market - !!b.market);
  else clips.sort((a, b) => (b.score.total - a.score.total) || ((a.group || 0) - (b.group || 0)) || (!!a.market - !!b.market));
  for (const c of clips) grid.append(clipCard(c, res));
  const plan = $('res-plan');
  plan.innerHTML = '';
  const f = res.files || {};
  if (!(res.plans || []).length) {
    if (f['report.md']) plan.append(el('div', { class: 'row', style: 'margin-top:14px' },
      el('button', { class: 'btn small', text: 'Mở report.md (điểm viral, caption, hashtag)', onclick: () => window.shell.openPath(f['report.md']) }),
      f.phu_de && el('button', { class: 'btn small', text: 'Thư mục phụ đề .srt', onclick: () => window.shell.openPath(f.phu_de) })));
  } else {
    const card = el('div', { class: 'card', style: 'margin-top:16px' }, el('h3', { text: 'Lịch đăng gợi ý theo thị trường' }),
      el('p', { class: 'muted small', text: 'Khung giờ cao điểm theo giờ địa phương, đã đổi sang giờ máy của bạn. Checklist tín hiệu phân phối, phụ đề .srt và bản dịch tiêu đề YouTube nằm trong thư mục dự án.' }));
    for (const p of res.plans) card.append(el('div', { style: 'margin-top:8px' }, el('b', { text: p.label }), el('div', { class: 'muted small', text: 'Giờ của bạn → ' + p.text })));
    card.append(el('div', { class: 'row', style: 'margin-top:12px' },
      f['report.md'] && el('button', { class: 'btn small', text: 'Mở report.md (checklist đầy đủ)', onclick: () => window.shell.openPath(f['report.md']) }),
      f['youtube_localizations.txt'] && el('button', { class: 'btn small', text: 'Bản dịch tiêu đề YouTube', onclick: () => window.shell.openPath(f['youtube_localizations.txt']) }),
      f.phu_de && el('button', { class: 'btn small', text: 'Thư mục phụ đề .srt', onclick: () => window.shell.openPath(f.phu_de) })));
    plan.append(card);
  }
  $('results').classList.remove('hidden');
}

function clipCard(c, res) {
  const sc = c.score || {};
  const thumb = el('div', { class: 'thumb', title: 'Xem clip' },
    el('img', { src: fileUrl(c.thumb) + `&v=${Math.round(c.length * 1000)}`, loading: 'lazy', alt: '' }),
    el('div', { class: 'play', text: '▶' }),
    el('span', { class: 'badge' + scoreClass(sc.total), text: sc.total ?? '' , title: 'Virality Score' }),
    el('span', { class: 'dur', text: mmss(c.length || 0) }),
    c.market && el('span', { class: 'mk', text: `🌐 ${c.market_label || c.market}` }));
  thumb.onclick = () => playClip(c);
  // hover: play the clip muted inside the card, like OpusClip's grid
  let hv = null;
  thumb.onmouseenter = () => { hv = setTimeout(() => { const v = el('video', { src: fileUrl(c.file), muted: true, autoplay: true, loop: true }); v.muted = true; thumb.querySelector('img').replaceWith(v); }, 450); };
  thumb.onmouseleave = () => { clearTimeout(hv); const v = thumb.querySelector('video'); if (v) { v.pause(); v.replaceWith(el('img', { src: fileUrl(c.thumb), alt: '' })); } };
  const parts = SCORE_PARTS.concat(sc.relevance ? [['relevance', 'Prompt']] : []);
  const scores = el('div', { class: 'scores' }, parts.map(([k, l]) => el('div', {}, `${l} `, el('b', { text: sc[k] ?? 0 }),
    el('div', { class: 'sbar' }, el('i', { style: `width:${Math.min(99, sc[k] || 0)}%` })))));
  const cap = c.caption || c.title || '';
  const tags = (c.hashtags || []).join(' ');
  return el('div', { class: 'clip' }, thumb,
    el('div', { class: 'clip-title', text: c.title || '' }),
    c.hook_title && el('div', { class: 'muted tiny', text: 'Hook: ' + c.hook_title }),
    scores,
    c.reason && el('div', { class: 'why', text: c.reason, title: c.reason }),
    el('button', { class: 'btn primary small', text: '▶  Xem clip', onclick: () => playClip(c) }),
    el('div', { class: 'clip-acts' },
      el('button', { class: 'btn', text: '✎ Sửa', title: 'Sửa phụ đề, tiêu đề, khung hình', onclick: () => openEditor(res.out_dir, c.index) }),
      el('button', { class: 'btn', text: 'Copy', title: 'Copy caption + hashtag', onclick: () => copy(`${cap}\n${tags}`.trim(), 'Đã copy caption vào bộ nhớ tạm') }),
      el('button', { class: 'btn', text: 'Vị trí', title: 'Mở thư mục, chọn sẵn file', onclick: () => window.shell.reveal(c.file) })));
}

function playClip(c) {
  const cap = c.caption || c.title || '';
  const tags = (c.hashtags || []).join(' ');
  const caps = c.captions || {};
  const v = el('video', { src: fileUrl(c.file), controls: true, autoplay: true });
  const side = el('div', { class: 'side' }, el('h3', { text: c.title || '' }),
    el('div', { class: 'muted small', text: `Điểm viral ${c.score.total} · ${mmss(c.length)}` + (c.reason ? ` · ${c.reason}` : '') }));
  for (const [plat, text] of Object.entries(caps).length ? Object.entries(caps) : [['Caption', cap]]) {
    side.append(el('div', { class: 'row between' }, el('b', { text: plat }), el('button', { class: 'btn small', text: 'Copy', onclick: () => copy(`${text}\n${tags}`.trim()) })),
      el('div', { class: 'text', style: 'flex:none;max-height:150px', text: `${text}\n${tags}`.trim() }));
  }
  side.append(el('div', { class: 'row' },
    el('button', { class: 'btn small', text: '✎ Sửa', onclick: () => { close(); openEditor(S.result.out_dir, c.index); } }),
    el('button', { class: 'btn small', text: 'Vị trí', onclick: () => window.shell.reveal(c.file) }),
    el('button', { class: 'btn small', text: 'Mở bằng app khác', onclick: () => window.shell.openPath(c.file) })));
  const close = modal(el('div', { class: 'player' }, v, side), () => v.pause());
}

async function openEditor(dir, index) {
  const r = await api('/api/editor', { dir, index });
  if (r.error) toast(r.error, 'err'); else toast('Đang mở trình chỉnh sửa...');
}

// =====================================================================
// PROJECTS
// =====================================================================
const WEEKDAYS = ['Chủ Nhật', 'Thứ Hai', 'Thứ Ba', 'Thứ Tư', 'Thứ Năm', 'Thứ Sáu', 'Thứ Bảy'];
async function loadProjects() {
  $('proj-info').textContent = 'Đang tải...';
  const r = await api('/api/projects');
  S.projects = r;
  const total = r.items.reduce((a, x) => a + x.size, 0);
  $('proj-info').textContent = `${r.items.length} dự án · ${human(total)} trên ổ đĩa · lưu tại ${r.root}`;
  renderProjects();
}
function renderProjects() {
  const list = $('proj-list');
  list.innerHTML = '';
  const q = $('proj-search').value.trim().toLowerCase();
  const items = (S.projects?.items || []).filter((x) => !q || x.name.toLowerCase().includes(q));
  if (!items.length) { list.append(el('p', { class: 'muted', text: q ? 'Không có dự án khớp tìm kiếm.' : 'Chưa có dự án nào.' })); return; }
  const dayKey = (t) => new Date(t * 1000).toDateString();
  let last = null;
  for (const it of items.slice(0, 300)) {
    const d = new Date(it.when * 1000);
    if (dayKey(it.when) !== last) {
      last = dayKey(it.when);
      const same = items.filter((x) => dayKey(x.when) === last);
      const title = last === new Date().toDateString() ? 'Hôm nay' : `${WEEKDAYS[d.getDay()]}, ${d.toLocaleDateString('vi-VN')}`;
      const dayDir = it.dir.replace(/[\\/][^\\/]+$/, '');
      list.append(el('div', { class: 'day-head' }, el('h3', { text: `${title}  ·  ${same.length} dự án  ·  ${human(same.reduce((a, x) => a + x.size, 0))}` }),
        el('button', { class: 'btn small', text: 'Mở thư mục ngày', onclick: () => window.shell.openPath(dayDir) })));
    }
    const status = el('div', { class: 'muted small' });
    const del = el('button', { class: 'btn small danger', text: 'Xoá' });
    armDelete(del, async () => { const r = await api('/api/project/delete', { dir: it.dir }); if (r.error) status.textContent = r.error; else loadProjects(); });
    list.append(el('div', { class: 'proj' },
      el('img', { src: it.thumb ? fileUrl(it.thumb) : '', loading: 'lazy', alt: '' }),
      el('div', { class: 'info' }, el('div', { class: 'name', text: it.name }),
        el('div', { class: 'muted small', text: `${d.toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit' })} · ${it.clips} clip · ${human(it.size)}` + (it.temp ? ` · file tạm ${human(it.temp)}` : '') }),
        status),
      el('div', { class: 'acts' },
        el('button', { class: 'btn small primary', text: 'Xem clip', onclick: () => openProject(it.dir) }),
        el('button', { class: 'btn small', text: 'Mở thư mục', onclick: () => window.shell.openPath(it.dir) }),
        el('button', { class: 'btn small', text: 'Đổi tên', onclick: async () => {
          const name = await ask('Tên mới cho dự án:', it.name, 'Đổi tên');
          if (!name) return;
          const r = await api('/api/project/rename', { dir: it.dir, name });
          if (r.error) status.textContent = r.error; else loadProjects();
        } }),
        it.temp ? el('button', { class: 'btn small', text: 'Dọn file tạm', title: 'Xoá video gốc đã tải (không chỉnh sửa lại được nữa)', onclick: async () => {
          const r = await api('/api/project/clean', { dir: it.dir });
          status.textContent = `Đã giải phóng ${human(r.freed || 0)}. Clip đã xuất giữ nguyên; dự án này không chỉnh sửa được nữa.`;
          setTimeout(loadProjects, 1500);
        } }) : null,
        del)));
  }
}
async function openProject(dir) {
  const r = await api('/api/project?dir=' + encodeURIComponent(dir));
  if (r.error) return toast(r.error, 'err');
  show('create');
  $('prog').classList.add('hidden');
  showResults(r);
  setTimeout(() => $('results').scrollIntoView({ behavior: 'smooth' }), 60);
}
$('proj-search').oninput = () => renderProjects();
$('proj-root').onclick = () => window.shell.openPath(S.projects?.root || S.st.output_root);

// =====================================================================
// LOGIN BUTTONS (shared)
// =====================================================================
const loginBoxes = [];
function loginButtons(box, sites, compact) {
  loginBoxes.push([box, sites, compact]);
  paintLogins();
}
function paintLogins() {
  const label = Object.fromEntries(S.st.sites);
  for (const [box, sites, compact] of loginBoxes) {
    box.innerHTML = '';
    for (const s of sites) {
      const ok = S.st.logins[s];
      const b = el('button', { class: 'chip ' + (ok ? 'ok' : 'lock'), type: 'button',
        text: ok ? `✓ ${label[s]}` : compact ? `🔒 ${label[s]}` : `🔒 Đăng nhập ${label[s]}` });
      b.onclick = () => {
        if (!ok) return login(s);
        popMenu(b, [{ text: 'Đăng nhập lại / đổi tài khoản', fn: () => login(s) },
          { text: 'Đăng xuất khỏi app', fn: async () => { const r = await api('/api/logout', { site: s }); S.st.logins = r.logins; paintLogins(); paintPlats(); } }]);
      };
      box.append(b);
    }
  }
}
async function login(site) {
  const r = await api('/api/login', { site });
  if (r.error) toast(r.error, 'err');
  else toast(`Đăng nhập ${Object.fromEntries(S.st.sites)[site]} trong cửa sổ vừa mở...`);
}

// =====================================================================
// RESEARCH
// =====================================================================
const RS = {
  MODES: [['kw', 'Tìm theo từ khoá'], ['ch', 'Kênh theo dõi']],
  PERIODS: [['hour', '1 giờ'], ['today', 'Hôm nay'], ['week', 'Tuần này'], ['month', 'Tháng này'], ['year', 'Năm nay'], ['any', 'Mọi lúc']],
  LENGTHS: [['long', 'Dài >20 phút'], ['medium', '4–20 phút'], ['short', 'Ngắn <4 phút'], ['any', 'Mọi độ dài']],
  SORTS: [['hot', 'Điểm Hot'], ['velocity', 'View/giờ'], ['outlier', 'Vượt trội'], ['views', 'Lượt xem'], ['date', 'Mới nhất']],
  COUNTS: [['10', '10'], ['20', '20'], ['40', '40']],
  PER: [['5', '5'], ['10', '10'], ['20', '20']],
  COLORS: { YouTube: '#EF4444', 'YouTube Shorts': '#F43F5E', TikTok: '#111827', Instagram: '#C026D3', Twitch: '#9146FF', Kick: '#16a34a',
    Dailymotion: '#0066DC', Bilibili: '#00A1D6', X: '#000000', Rumble: '#85C742', Facebook: '#1877F2' },
  TAGS: { 'Vượt trội': '#F87171', 'Đang lên': '#FB923C', 'Mới': '#4ADE80', 'Đang live': '#EF4444', 'Đã cắt': '#818CF8' },
};
function buildResearch() {
  const r = S.cfg.research || {};
  seg('rs-mode', RS.MODES, 'kw', (v) => { $('rs-kw').classList.toggle('hidden', v !== 'kw'); $('rs-ch').classList.toggle('hidden', v !== 'ch'); });
  fillSelect($('rs-period'), RS.PERIODS, r.period || 'week');
  fillSelect($('rs-length'), RS.LENGTHS, r.length || 'any');
  fillSelect($('rs-count'), RS.COUNTS, String(r.count || 20));
  fillSelect($('rs-per'), RS.PER, String(r.per_channel || 10));
  fillSelect($('rs-order'), RS.SORTS, r.order || 'hot');
  $('rs-query').value = r.query || '';
  $('rs-sources').value = (S.cfg.watch_sources || []).join('\n');
  $('rs-minv').value = r.min_views || ''; $('rs-minvph').value = r.min_vph || ''; $('rs-minhot').value = r.min_hot || '';
  $('rs-excl').value = r.exclude || ''; $('rs-outl').checked = !!r.outliers;
  S.research.plats = new Set(r.platforms || ['yt_long']);
  const chips = $('rs-plats');
  chips.innerHTML = '';
  for (const [k, l] of S.st.platforms) {
    const b = el('button', { class: 'chip', type: 'button', text: l });
    b.dataset.k = k;
    b.onclick = () => { const p = S.research.plats; p.has(k) ? (p.size > 1 && p.delete(k)) : p.add(k); paintPlats(); };
    chips.append(b);
  }
  paintPlats();
  loginButtons($('rs-logins'), ['tiktok', 'instagram', 'x', 'facebook', 'twitch'], true);
  $('rs-go').onclick = () => researchRun(false);
  $('rs-query').addEventListener('keydown', (e) => { if (e.key === 'Enter') researchRun(false); });
  $('rs-scan').onclick = () => researchRun(true);
  let ft = null;
  for (const id of ['rs-minv', 'rs-minvph', 'rs-minhot', 'rs-excl']) $(id).oninput = () => { clearTimeout(ft); ft = setTimeout(researchFilter, 350); };
  for (const id of ['rs-order', 'rs-outl', 'rs-period', 'rs-length']) $(id).onchange = researchFilter;
  $('rs-hide-done').onchange = () => renderResearch();
  $('rs-top5').onclick = () => { researchShown().slice(0, 5).forEach((x) => S.research.checked.add(x.url)); renderResearch(true); };
  $('rs-queue').onclick = () => {
    const urls = researchShown().filter((x) => S.research.checked.has(x.url)).map((x) => x.url);
    if (!urls.length) return toast('Tick chọn video trước.', 'warn');
    S.research.checked.clear();
    renderResearch(true);
    enqueue(urls);
    toast(`Đã thêm ${urls.length} video vào hàng chờ`);
  };
  $('rs-more-btn').onclick = () => { S.research.shown += 24; renderResearch(true); };
  renderResearch();
}
function paintPlats() {
  const locked = [];
  for (const b of $('rs-plats').children) {
    const k = b.dataset.k, P = S.st.platforms.find((p) => p[0] === k);
    const [site, required] = P[3];
    const need = site && required && !S.st.logins[site];
    if (need && S.research.plats.has(k)) locked.push(Object.fromEntries(S.st.sites)[site]);
    b.classList.toggle('on', S.research.plats.has(k));
    b.textContent = P[1] + (need ? ' 🔒' : site && required ? ' ✓' : '');
  }
  const hints = [...new Set(S.st.platforms.filter((p) => S.research.plats.has(p[0]) && p[2]).map((p) => p[2]))].join('  ');
  $('rs-plat-hint').textContent = (locked.length ? `🔒 ${locked.join(', ')} yêu cầu đăng nhập: bấm nút 🔒 tương ứng bên dưới trước khi quét. ` : '') + hints;
  $('rs-plat-hint').className = 'hint' + (locked.length ? ' warn' : '');
}
function numIn(v) {
  let t = String(v || '').trim().toLowerCase().replace(/[.,\s]/g, '');
  const mult = t.endsWith('k') ? 1e3 : t.endsWith('m') ? 1e6 : 1;
  t = t.replace(/[km]$/, '');
  return /^\d+$/.test(t) ? +t * mult : 0;
}
function researchFilters() {
  const kw = $('rs-mode').value === 'kw';
  return { min_views: numIn($('rs-minv').value), min_vph: numIn($('rs-minvph').value), min_hot: numIn($('rs-minhot').value),
    exclude: $('rs-excl').value.trim(), outliers: $('rs-outl').checked, order: $('rs-order').value,
    period: kw ? $('rs-period').value : null, length: kw ? $('rs-length').value : null };
}
async function researchRun(scan) {
  const f = researchFilters();
  const body = { period: $('rs-period').value, length: $('rs-length').value, order: f.order, count: +$('rs-count').value,
    per_channel: +$('rs-per').value, platforms: [...S.research.plats], min_views: f.min_views || '', min_vph: f.min_vph || '',
    min_hot: f.min_hot || '', exclude: f.exclude, outliers: f.outliers };
  if (scan) body.urls = $('rs-sources').value.split('\n').map((s) => s.trim()).filter(Boolean);
  else body.query = $('rs-query').value.trim();
  const r = await api(scan ? '/api/research/scan' : '/api/research/search', body);
  if (r.error) { $('rs-status').textContent = r.error; $('rs-status').className = 'status-line err'; return; }
  $('rs-status').className = 'muted status-line';
  $('rs-status').textContent = scan ? 'Đang quét kênh...' : `Đang tìm “${body.query}”...`;
  $('rs-spin').classList.remove('hidden');
  $('rs-go').disabled = $('rs-scan').disabled = true;
}
async function researchFilter() {
  const r = await api('/api/research/results', researchFilters());
  S.research.items = r.items || [];
  S.research.total = r.total || 0;
  renderResearch();
}
function researchShown() {
  const hide = $('rs-hide-done').checked;
  return S.research.items.filter((x) => !(hide && (x.tags || []).includes('Đã cắt')));
}
function renderResearch(keep) {
  const items = researchShown();
  if (!keep) S.research.shown = 24;
  $('rs-head').textContent = S.research.total ? `Kết quả · ${items.length} video` : '';
  const grid = $('rs-grid');
  grid.innerHTML = '';
  if (!items.length) grid.append(el('p', { class: 'muted', text: S.research.total ? 'Không còn video nào sau bộ lọc.' : 'Kết quả sẽ hiện ở đây.' }));
  for (const x of items.slice(0, S.research.shown)) grid.append(sourceCard(x));
  $('rs-more').classList.toggle('hidden', items.length <= S.research.shown);
  const n = items.filter((x) => S.research.checked.has(x.url)).length;
  $('rs-sel').textContent = n ? `Đã chọn ${n} video` : 'Tick chọn video rồi thêm vào hàng chờ: app tự tải và cắt lần lượt với cài đặt ở trang Tạo clip.';
}
function sourceCard(x) {
  const checked = S.research.checked.has(x.url);
  const tags = (x.tags || []).filter((t) => t !== 'Dài');
  const tagColor = tags.length ? (RS.TAGS[tags[0].split(' x')[0]] || 'var(--muted)') : 'var(--muted)';
  const thumb = el('div', { class: 'thumb' },
    x.thumb ? el('img', { src: x.thumb, loading: 'lazy', alt: '', referrerpolicy: 'no-referrer' }) : null,
    el('div', { class: 'play', text: '▶' }),
    el('span', { class: 'plat', text: x.platform || '', style: `background:${RS.COLORS[x.platform] || '#334155'}` }),
    el('span', { class: 'hot', text: `🔥 ${x.hot}` }),
    x.duration ? el('span', { class: 'dur', text: fmtTime(x.duration) || '0:00' }) : null);
  thumb.onclick = () => playSource(x);
  let pf = null;
  thumb.onmouseenter = () => { pf = setTimeout(() => api('/api/player/prefetch', { url: x.url }), 250); };
  thumb.onmouseleave = () => clearTimeout(pf);
  const cb = el('input', { type: 'checkbox' });
  cb.checked = checked;
  const card = el('div', { class: 'src' + (checked ? ' sel' : '') });
  cb.onchange = () => { cb.checked ? S.research.checked.add(x.url) : S.research.checked.delete(x.url); card.classList.toggle('sel', cb.checked); renderResearchSel(); };
  const saveBtn = el('button', { class: 'btn', text: '🔖 Lưu' });
  saveBtn.onclick = () => saveLinkMenu(x, saveBtn);
  const vph = x.velocity ? `${views(x.velocity)}/giờ` : '';
  card.append(thumb,
    el('div', { class: 't' }, cb, el('div', { class: 'title', text: x.title || '', title: x.title || '' })),
    el('div', { class: 'meta', text: x.channel || '' }),
    el('div', { class: 'meta', text: [x.views ? `${views(x.views)} view` : '', vph, age(x.age_h)].filter(Boolean).join(' · ') }),
    el('div', { class: 'tags', text: tags.join('  ·  '), style: `color:${tagColor}` }),
    el('div', { class: 'acts' }, el('button', { class: 'btn', text: '▶ Xem', onclick: () => playSource(x) }), saveBtn,
      el('button', { class: 'btn primary', text: 'Cắt', onclick: () => enqueue([x.url], true) })));
  return card;
}
function renderResearchSel() {
  const n = researchShown().filter((x) => S.research.checked.has(x.url)).length;
  $('rs-sel').textContent = n ? `Đã chọn ${n} video` : '';
}

// in-app player for a source link: streams through the backend (headers/cookies from yt-dlp)
function playSource(x) {
  const wait = el('div', { class: 'wait', text: 'Đang lấy video...' });
  const text = el('div', { class: 'text', text: x.caption || '' });
  const spoken = el('div', { class: 'text', text: 'Đang lấy lời thoại...' });
  let info = null, audio = null, vid = null;
  const side = el('div', { class: 'side' }, el('h3', { text: x.title || '' }),
    el('div', { class: 'muted small', text: [x.channel, x.views ? `${views(x.views)} view` : '', age(x.age_h)].filter(Boolean).join(' · ') }),
    el('div', { class: 'row' },
      el('button', { class: 'btn small', text: 'Copy caption', onclick: () => copy(info?.caption || x.caption || x.title || '') }),
      el('button', { class: 'btn small', text: 'Copy hashtag', onclick: () => copy(info?.hashtags || '', info?.hashtags ? 'Đã copy hashtag' : 'Không có hashtag') }),
      el('button', { class: 'btn small', text: 'Copy link', onclick: () => copy(x.url, 'Đã copy link') })),
    el('b', { text: 'Caption / mô tả' }), text, el('b', { text: 'Lời thoại' }), spoken,
    el('div', { class: 'row' },
      el('button', { class: 'btn small primary', text: 'Cắt video này', onclick: () => { close(); enqueue([x.url], true); } }),
      el('button', { class: 'btn small', text: '🔖 Lưu', onclick: (e) => saveLinkMenu(x, e.currentTarget) }),
      el('button', { class: 'btn small', text: 'Mở trên web', onclick: () => window.shell.openExternal(x.url) })));
  const box = el('div', { class: 'player' }, wait, side);
  const close = modal(box, () => { if (vid) vid.pause(); if (audio) audio.pause(); });
  api('/api/player/resolve', { url: x.url }).then((r) => {
    if (r.error || !r.video) { wait.textContent = (r.error || 'Video này không phát được trong app.') + '\n\nBấm "Mở trên web" để xem trên trình duyệt.'; return; }
    info = r;
    text.textContent = r.caption || x.title || '';
    if (r.video.hls) { wait.textContent = 'Video phát trực tiếp (HLS) chưa xem được trong app. Bấm "Mở trên web".'; return; }
    vid = el('video', { src: srcUrl(r.video.src), controls: true, autoplay: true });
    if (r.audio) {        // separate audio stream: keep it in step with the picture
      audio = el('audio', { src: srcUrl(r.audio.src) });
      vid.muted = true;
      const sync = () => { if (Math.abs(audio.currentTime - vid.currentTime) > 0.25) audio.currentTime = vid.currentTime; };
      vid.onplay = () => { sync(); audio.play(); };
      vid.onpause = () => audio.pause();
      vid.onseeked = sync;
      vid.onratechange = () => { audio.playbackRate = vid.playbackRate; };
      vid.onvolumechange = () => { audio.volume = vid.volume; };
      vid.ontimeupdate = sync;
      box.append(audio);
    }
    wait.replaceWith(vid);
    api('/api/player/spoken', { url: x.url }).then((s) => { spoken.textContent = s.text || 'Video không có phụ đề / lời thoại.'; });
  });
}

// =====================================================================
// LINKS (Kho link)
// =====================================================================
function saveLinkMenu(item, anchor) {
  api('/api/links').then((d) => {
    let names = d.projects.map((p) => p.name);
    if (d.last && names.includes(d.last)) names = [d.last, ...names.filter((n) => n !== d.last)];
    const save = async (name) => {
      if (!name) { name = await ask('Tên dự án / campaign (vd: Campaign Bitcoin tháng 11):', '', 'Tạo & lưu'); if (!name) return; }
      const before = (d.projects.find((p) => p.name === name)?.items || []).some((i) => i.url === item.url);
      S.links = await api('/api/links/add', { name, item });
      S.lkCurrent = name;
      toast(before ? `Link đã có trong “${name}”` : `Đã lưu vào “${name}”`);
    };
    popMenu(anchor, [{ label: 'Lưu vào dự án:' }, ...names.slice(0, 15).map((n) => ({ text: '   ' + n, fn: () => save(n) })),
      ...(names.length ? ['-'] : []), { text: '➕  Dự án mới...', fn: () => save(null) }]);
  });
}
async function loadLinks() {
  S.links = await api('/api/links');
  renderLinks();
}
function renderLinks() {
  const d = S.links || { projects: [] };
  const names = d.projects.map((p) => p.name);
  if (!names.includes(S.lkCurrent)) S.lkCurrent = d.last && names.includes(d.last) ? d.last : names[0] || null;
  fillSelect($('lk-proj'), names.length ? names.map((n) => [n, n]) : [['', '(chưa có dự án)']], S.lkCurrent || '');
  const items = (d.projects.find((p) => p.name === S.lkCurrent) || {}).items || [];
  $('lk-head').textContent = S.lkCurrent ? `${S.lkCurrent} · ${items.length} link` : '';
  const list = $('lk-list');
  list.innerHTML = '';
  if (!items.length) list.append(el('p', { class: 'muted', text: S.lkCurrent ? 'Dự án này chưa có link.' : 'Tạo dự án rồi lưu link vào đây.' }));
  for (const x of items) {
    const del = el('button', { class: 'btn small danger', text: 'Xoá' });
    del.onclick = async () => { S.links = await api('/api/links/remove', { name: S.lkCurrent, url: x.url }); renderLinks(); };
    const img = el('img', { src: x.thumb || '', alt: '', loading: 'lazy', referrerpolicy: 'no-referrer' });
    img.onclick = () => playSource(x);
    list.append(el('div', { class: 'lk' }, img,
      el('div', { class: 'info' }, el('div', { class: 'title', text: x.title || x.url, title: x.url }),
        el('div', { class: 'muted small', text: [x.platform, x.channel, x.views ? `${views(x.views)} view` : '', x.duration ? fmtTime(x.duration) : ''].filter(Boolean).join(' · ') })),
      el('button', { class: 'btn small', text: '▶ Xem', onclick: () => playSource(x) }),
      el('button', { class: 'btn small', text: 'Copy link', onclick: () => copy(x.url, 'Đã copy link') }),
      el('button', { class: 'btn small primary', text: 'Cắt', onclick: () => enqueue([x.url], true) }), del));
  }
}
function buildLinks() {
  $('lk-proj').onchange = () => { S.lkCurrent = $('lk-proj').value; renderLinks(); };
  $('lk-new').onclick = async () => {
    const name = await ask('Tên dự án / campaign:', '', 'Tạo');
    if (!name) return;
    const r = await api('/api/links/new', { name });
    if (r.error) return toast(r.error, 'err');
    S.links = r; S.lkCurrent = name; renderLinks();
  };
  $('lk-rename').onclick = async () => {
    if (!S.lkCurrent) return;
    const nw = await ask('Tên mới:', S.lkCurrent, 'Đổi tên');
    if (!nw || nw === S.lkCurrent) return;
    const r = await api('/api/links/rename', { old: S.lkCurrent, new: nw });
    if (!r.ok) return toast('Đã có dự án trùng tên.', 'err');
    S.links = r; S.lkCurrent = nw; renderLinks();
  };
  armDelete($('lk-del'), async () => {
    if (!S.lkCurrent) return;
    S.links = await api('/api/links/delete', { name: S.lkCurrent });
    S.lkCurrent = null; renderLinks();
  }, 'Bấm lần nữa để xoá');
  $('lk-add').onclick = async () => {
    const urls = $('lk-typed').value.split(/\s+/).filter((u) => /^https?:\/\//.test(u));
    if (!urls.length) return toast('Dán link bắt đầu bằng http(s)://', 'warn');
    let name = S.lkCurrent;
    if (!name) { name = await ask('Tên dự án / campaign:', '', 'Tạo'); if (!name) return; }
    const r = await api('/api/links/add_typed', { name, urls });
    S.links = r.links; S.lkCurrent = name; $('lk-typed').value = '';
    renderLinks();
    toast(`Đã thêm ${r.added} link · đang lấy tiêu đề, ảnh bìa...`);
  };
  $('lk-copy-all').onclick = () => {
    const items = (S.links?.projects.find((p) => p.name === S.lkCurrent) || {}).items || [];
    copy(items.map((x) => x.url).join('\n'), `Đã copy ${items.length} link`);
  };
  $('lk-cut-all').onclick = () => {
    const items = (S.links?.projects.find((p) => p.name === S.lkCurrent) || {}).items || [];
    if (!items.length) return;
    enqueue(items.map((x) => x.url));
    toast(`Đã thêm ${items.length} video vào hàng chờ`);
  };
}

// =====================================================================
// SETTINGS
// =====================================================================
const KEY_LINKS = { claude: 'https://console.anthropic.com/settings/keys', openai: 'https://platform.openai.com/api-keys', gemini: 'https://aistudio.google.com/apikey' };
function buildSettings() {
  const c = S.cfg, st = S.st;
  const rows = $('ai-rows');
  rows.innerHTML = '';
  for (const [p, name] of st.providers.slice(1)) {
    if (p === 'custom') {
      const base = el('input', { type: 'text', value: (c.base_urls || {}).custom || '', placeholder: 'Địa chỉ API, ví dụ https://api.vilao.ai/v1' });
      base.onchange = () => saveCfg({ base_urls: { custom: base.value.trim() } });
      rows.append(el('div', { class: 'ai-sep' }),
        el('div', { class: 'ai-row' }, el('div', { class: 'name', text: name }), base,
          el('div', { class: 'row' }, Object.entries(st.gateways).map(([l, u]) => el('button', { class: 'btn small', text: l, onclick: () => { base.value = u; saveCfg({ base_urls: { custom: u } }); } }))), el('span')),
        el('div', { class: 'ai-sub' }, el('span'), el('span', { class: 'muted', text: "Cổng trung gian chuẩn OpenAI (vilao.ai, OpenRouter...): key dạng 'sk-...' của cổng đó." })));
    }
    const key = el('input', { type: 'password', value: (c.keys || {})[p] || '', placeholder: 'API key', spellcheck: 'false' });
    const eye = el('button', { text: '👁', title: 'Hiện/ẩn', type: 'button', onclick: () => { key.type = key.type === 'password' ? 'text' : 'password'; } });
    key.onchange = () => saveCfg({ keys: Object.assign({}, S.cfg.keys, { [p]: key.value.trim() }) });
    const listId = 'models-' + p;
    const models = (st.default_models || {})[p] || [];
    const model = el('input', { type: 'text', value: (c.models || {})[p] || models[0] || '', list: listId, placeholder: 'model' });
    const dl = el('datalist', { id: listId }, models.map((m) => el('option', { value: m })));
    model.onchange = () => saveCfg({ models: { [p]: model.value.trim() } });
    const status = el('span', { class: 'muted' });
    const load = el('button', { class: 'btn', text: 'Tải model' });
    load.onclick = async () => {
      status.className = 'muted'; status.textContent = 'Đang tải danh sách model...';
      const base = p === 'custom' ? ((S.cfg.base_urls || {}).custom || '') : '';
      const r = await api('/api/models', { provider: p, key: key.value.trim(), base });
      if (r.error) { status.style.color = 'var(--danger)'; status.textContent = r.error; return; }
      if (!r.models?.length) { status.style.color = 'var(--danger)'; status.textContent = 'Tài khoản chưa có model phù hợp.'; return; }
      dl.innerHTML = ''; r.models.forEach((m) => dl.append(el('option', { value: m })));
      if (!r.models.includes(model.value)) model.value = r.models[0];
      status.style.color = 'var(--ok)'; status.textContent = `✓ ${r.models.length} model khả dụng`;
      saveCfg({ keys: Object.assign({}, S.cfg.keys, { [p]: key.value.trim() }), models: { [p]: model.value } });
    };
    rows.append(el('div', { class: 'ai-row' }, el('div', { class: 'name', text: p === 'custom' ? '' : name }),
      el('div', { class: 'keybox' }, key, eye), el('div', {}, model, dl), load),
    el('div', { class: 'ai-sub' }, el('span'), el('div', { class: 'row', style: 'gap:14px' },
      KEY_LINKS[p] && el('a', { text: `Lấy API key ${name} ↗`, onclick: () => window.shell.openExternal(KEY_LINKS[p]) }), status)));
  }
  loginButtons($('set-logins'), ['tiktok', 'instagram', 'facebook', 'x', 'twitch', 'youtube'], false);
  seg('browser', [['', 'Tự thử'], ['firefox', 'Firefox'], ['chrome', 'Chrome'], ['edge', 'Edge'], ['brave', 'Brave']], c.browser || '', (v) => saveCfg({ browser: v }));
  $('cookies').value = c.cookies_file || '';
  $('cookies').onchange = () => saveCfg({ cookies_file: $('cookies').value.trim().replace(/^"|"$/g, '') });
  $('pick-cookies').onclick = async () => { const p = await window.shell.pickFile('cookies'); if (p) { $('cookies').value = p; saveCfg({ cookies_file: p }); } };
  seg('language', [['auto', 'Theo video'], ['vi', 'Tiếng Việt'], ['en', 'English']], c.language || 'auto', (v) => saveCfg({ language: v }));
  seg('whisper', [['small', 'Nhanh'], ['medium', 'Cân bằng'], ['large-v3', 'Chính xác nhất']], c.whisper_model || 'small', (v) => saveCfg({ whisper_model: v }));
  seg('encoder', [['auto', 'Nhanh nhất (GPU nếu có)'], ['x264', 'Chỉ dùng CPU']], c.encoder || 'auto', (v) => saveCfg({ encoder: v }));
  $('outdir').value = c.output_dir || '';
  $('outdir').onchange = () => saveCfg({ output_dir: $('outdir').value.trim() });
  $('pick-out').onclick = async () => { const p = await window.shell.pickFolder(); if (p) { $('outdir').value = p; saveCfg({ output_dir: p }); } };
  $('ai_framing').checked = c.ai_framing !== false;
  $('ai_framing').onchange = () => saveCfg({ ai_framing: $('ai_framing').checked });
  $('about').textContent = `Auto Clipper ${st.version} · giao diện Electron · bộ xử lý chạy trên máy bạn, không gửi video lên đâu.`;
}

// =====================================================================
// EVENTS FROM THE BACKEND
// =====================================================================
function connectEvents() {
  const es = new EventSource(`${S.base}/api/events?token=${S.token}`);
  es.onmessage = (m) => {
    const { type, data } = JSON.parse(m.data);
    if (type === 'job_log') {
      const log = $('log');
      const atEnd = log.scrollTop + log.clientHeight >= log.scrollHeight - 20;
      log.textContent += data + '\n';
      if (log.textContent.length > 400000) log.textContent = log.textContent.slice(-300000);
      if (atEnd) log.scrollTop = log.scrollHeight;
    } else if (type === 'job_progress') setProgress(data.frac, data.text);
    else if (type === 'job_done') onJobDone(data);
    else if (type === 'research_status') $('rs-status').textContent = data;
    else if (type === 'research_done') {
      $('rs-spin').classList.add('hidden');
      $('rs-go').disabled = $('rs-scan').disabled = false;
      const errs = data.errors || [];
      $('rs-status').className = 'status-line ' + (errs.length && !data.count ? 'err' : 'muted');
      $('rs-status').textContent = (data.count ? `Tìm thấy ${data.count} video.` : 'Không tìm thấy video nào.') + (errs.length ? '\n' + errs.slice(0, 4).join('\n') : '');
      S.research.checked.clear();
      researchFilter();
      notify(data.count ? 'Tìm nguồn xong' : 'Tìm nguồn không có kết quả', data.count ? `${data.count} video` : (errs[0] || ''), !!data.count);
    } else if (type === 'login_done') {
      S.st.logins = data.logins;
      paintLogins(); paintPlats();
      notify(data.ok ? `Đã đăng nhập ${data.label}` : `Chưa đăng nhập ${data.label}`, '', data.ok);
    } else if (type === 'editor_closed') {
      if (S.result && S.result.out_dir === data.dir) openProjectQuiet(data.dir);
    } else if (type === 'links_changed') {
      if (document.getElementById('page-links').classList.contains('active')) loadLinks();
    }
  };
  es.onerror = () => { /* EventSource reconnects by itself */ };
}
async function openProjectQuiet(dir) {
  const r = await api('/api/project?dir=' + encodeURIComponent(dir));
  if (!r.error) showResults(r, false);
}

// =====================================================================
// START-UP
// =====================================================================
async function boot() {
  const info = await window.shell.backend();
  S.base = info.base; S.token = info.token;
  window.shell.onBackendExit((d) => {
    $('splash').classList.remove('hidden');
    $('splash-msg').textContent = d.error;
    const e = $('splash-err');
    e.classList.remove('hidden');
    e.textContent = (d.log || []).join('\n') || 'Không có thông tin thêm.';
    e.after(el('button', { class: 'btn primary', text: 'Khởi động lại bộ xử lý', onclick: () => location.reload() }));
    window.shell.ready(false);
  });
  if (info.error) throw new Error(info.error);
  const t0 = Date.now();
  for (;;) {
    try { const r = await fetch(S.base + '/api/ping'); if (r.ok) break; } catch (e) { /* not up yet */ }
    if (Date.now() - t0 > 90000) throw new Error('Bộ xử lý không phản hồi sau 90 giây.');
    $('splash-msg').textContent = Date.now() - t0 > 6000 ? 'Lần đầu mở có thể mất vài chục giây...' : 'Đang khởi động bộ xử lý...';
    await new Promise((r) => setTimeout(r, 300));
  }
  S.st = await api('/api/state');
  S.cfg = S.st.cfg;
  $('ver').textContent = 'v' + S.st.version;
  buildCreate(); buildResearch(); buildLinks(); buildSettings();
  connectEvents();
  $('splash').classList.add('hidden');
  window.shell.ready(true);
}
window.addEventListener('DOMContentLoaded', () => {
  boot().catch(async (e) => {
    $('splash-msg').textContent = 'Không khởi động được bộ xử lý.';
    const box = $('splash-err');
    box.classList.remove('hidden');
    const log = await window.shell.backendLog().catch(() => []);
    box.textContent = `${e.message}\n\n${(log || []).join('\n')}`;
    window.shell.ready(false);
  });
});
