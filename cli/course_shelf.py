"""Course Pack shelf page (library.html) template + JSON escaping helpers.

The shelf is a single self-contained HTML file: inline CSS + inline JS + the
course manifest baked in as `window.__SHELF__`. It reads watch progress from
localStorage (`c2mp4.course:progress:<courseId>:<NN>` - the exact keys the
player writes) so cards show progress bars, watched badges, and a big
"continue" hero - with zero network requests, so it works from file:// too.

v16: DEDICATED bilingual experiences - fa = Persian + RTL + Persian digits,
en = English + LTR + Latin digits. One toggle in the header switches and the
choice persists under 'c2mp4.lang' - the SAME key the player and the
multi-course home read, so all student-facing pages switch together.

If the baked manifest carries `home_url` (written by `connect2mp4.py shelf`),
the header grows a "همه دوره‌ها / All courses" button back to the home page.

Design language mirrors the player chrome (same palette tokens, Vazirmatn).
"""
import json


def script_safe_json(obj):
    """JSON for embedding inside a <script> block: `</` would close the tag
    early, so escape every occurrence (standard JSON-safe practice)."""
    return json.dumps(obj, ensure_ascii=False, default=str).replace("</", "<\\/")


def render_library_html(manifest, out_path, footnote=None):
    """Write library.html for `manifest` - shared by `course` (fresh packs) and
    `shelf` (re-renders existing packs after patching home_url)."""
    episodes = manifest.get("episodes", [])
    # localized at runtime by the page itself (fa + en) from this raw data
    note = {
        "built_at": str(manifest.get("built_at", "")),
        "episodes": len(episodes),
    }
    if footnote:
        note["raw"] = str(footnote)
    html = (LIBRARY_TEMPLATE
            .replace("__MANIFEST_JSON__", script_safe_json(manifest))
            .replace("__TITLE__", str(manifest.get("title") or "دوره").replace("</", ""))
            .replace("__FOOTNOTE_JSON__", script_safe_json(note)))
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    return out_path


LIBRARY_TEMPLATE = r"""<!DOCTYPE html>
<html lang="fa" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark">
<title>__TITLE__ — کتابخانه دوره</title>
<script>
/* v16 pre-paint language boot - shared key with the player + shelf home */
(function () {
  var l = 'fa';
  try { l = localStorage.getItem('c2mp4.lang') || 'fa'; } catch (e) {}
  if (l !== 'en') l = 'fa';
  document.documentElement.lang = l;
  document.documentElement.dir = (l === 'fa' ? 'rtl' : 'ltr');
  document.documentElement.classList.add('lang-' + l);
})();
</script>
<style>
  @font-face { font-family:'Vazirmatn'; src:url('fonts/Vazirmatn-Regular.woff2') format('woff2'); font-weight:400; font-display:swap; }
  @font-face { font-family:'Vazirmatn'; src:url('fonts/Vazirmatn-Medium.woff2') format('woff2'); font-weight:500; font-display:swap; }
  @font-face { font-family:'Vazirmatn'; src:url('fonts/Vazirmatn-SemiBold.woff2') format('woff2'); font-weight:600; font-display:swap; }
  @font-face { font-family:'Vazirmatn'; src:url('fonts/Vazirmatn-Bold.woff2') format('woff2'); font-weight:700; font-display:swap; }

  :root {
    --bg0:#08090d; --bg1:#0d1015; --bg2:#12161d; --bg3:#171c25; --bg4:#1d232e;
    --line:#1c222d; --line2:#2a3342;
    --fg:#e8ebf2; --mut:#8b93a5; --mut2:#5c6474;
    --acc:#f0a63c; --acc-deep:#c98828; --acc-soft:rgba(240,166,60,.13);
    --ok:#3ecf8e;
  }
  * { box-sizing:border-box; margin:0; padding:0; }
  html { scrollbar-color:var(--line2) var(--bg0); }
  body {
    background:var(--bg0); color:var(--fg);
    font-family:'Vazirmatn','Segoe UI',Tahoma,sans-serif;
    min-height:100vh;
    background-image:radial-gradient(1200px 500px at 85% -10%, rgba(240,166,60,.07), transparent 60%),
                     radial-gradient(900px 420px at 5% 0%, rgba(62,90,207,.05), transparent 55%);
  }
  a { color:inherit; text-decoration:none; }
  .wrap { max-width:1180px; margin:0 auto; padding:28px 24px 64px; }

  /* ---------- header ---------- */
  .brand-row { display:flex; align-items:center; gap:10px; color:var(--mut); font-size:13px; margin-bottom:26px; }
  .brand-mark { width:22px; height:22px; color:var(--acc); }
  .brand-word { font-weight:600; color:var(--fg); letter-spacing:.01em; }
  .head-sep { width:1px; height:14px; background:var(--line2); }
  .home-link {
    display:inline-flex; align-items:center; gap:6px;
    background:var(--bg2); border:1px solid var(--line); border-radius:999px;
    color:var(--mut); font-size:12.5px; font-weight:600; padding:4px 13px;
    transition:color .2s ease, border-color .2s ease, background .2s ease;
  }
  .home-link:hover { color:var(--acc); border-color:var(--acc-deep); background:var(--acc-soft); }
  .home-link svg { width:13px; height:13px; }
  .lang-pill {
    font-family:inherit; cursor:pointer; margin-inline-start:auto;
    background:var(--bg2); border:1px solid var(--line); border-radius:999px;
    color:var(--mut); font-size:12px; font-weight:700; padding:4px 13px;
    transition:color .2s ease, border-color .2s ease, background .2s ease;
  }
  .lang-pill:hover { color:var(--acc); border-color:var(--acc-deep); background:var(--acc-soft); }
  h1.course-title { font-size:clamp(24px,3.4vw,36px); font-weight:700; line-height:1.35; margin-bottom:14px; }
  .meta-pills { display:flex; flex-wrap:wrap; gap:8px; margin-bottom:34px; }
  .pill {
    display:inline-flex; align-items:center; gap:7px;
    background:var(--bg2); border:1px solid var(--line); border-radius:999px;
    padding:6px 14px; font-size:13px; color:var(--mut); font-weight:500;
  }
  .pill b { color:var(--fg); font-weight:600; }
  .pill .dot { width:6px; height:6px; border-radius:50%; background:var(--acc); }

  /* ---------- continue hero ---------- */
  .hero {
    position:relative; display:flex; align-items:stretch; overflow:hidden;
    background:var(--bg2); border:1px solid var(--line); border-radius:18px;
    margin-bottom:40px; min-height:190px;
    transition:border-color .25s ease, transform .25s ease;
  }
  .hero:hover { border-color:var(--acc-deep); transform:translateY(-2px); }
  .hero-poster { width:min(320px,34%); flex-shrink:0; position:relative; background:var(--bg3); }
  .hero-poster img { width:100%; height:100%; object-fit:cover; display:block; }
  .hero-body { flex:1; display:flex; flex-direction:column; justify-content:center; gap:12px; padding:26px 30px; }
  .hero-kicker { color:var(--acc); font-size:13px; font-weight:600; letter-spacing:.02em; }
  .hero-title { font-size:clamp(17px,2.2vw,22px); font-weight:700; line-height:1.5; }
  .hero-sub { color:var(--mut); font-size:13.5px; }
  .hero-cta { display:flex; align-items:center; gap:14px; margin-top:6px; flex-wrap:wrap; }
  .btn-play {
    display:inline-flex; align-items:center; gap:9px;
    background:var(--acc); color:#151004; border:none; cursor:pointer;
    font-family:inherit; font-size:15px; font-weight:700;
    padding:11px 26px; border-radius:12px;
    transition:background .2s ease, transform .15s ease, box-shadow .2s ease;
    box-shadow:0 6px 22px -8px rgba(240,166,60,.55);
  }
  .btn-play:hover { background:#ffb84e; transform:translateY(-1px); }
  .btn-play:active { transform:translateY(0); }
  .btn-play svg { width:15px; height:15px; }
  .hero-progress { flex:1; min-width:160px; max-width:320px; }

  /* ---------- section head ---------- */
  .section-head { display:flex; align-items:baseline; gap:12px; margin:0 2px 16px; }
  .section-head h2 { font-size:17px; font-weight:700; }
  .section-head span { color:var(--mut2); font-size:13px; }

  /* ---------- episode grid ---------- */
  .grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(250px,1fr)); gap:18px; }
  .card {
    position:relative; display:flex; flex-direction:column; overflow:hidden;
    background:var(--bg2); border:1px solid var(--line); border-radius:15px;
    transition:transform .22s ease, border-color .22s ease, box-shadow .22s ease;
  }
  .card:hover { transform:translateY(-4px); border-color:var(--line2); box-shadow:0 18px 40px -22px rgba(0,0,0,.85); }
  .card-poster { position:relative; aspect-ratio:16/9; background:var(--bg3); display:block; }
  .card-poster img { width:100%; height:100%; object-fit:cover; display:block; }
  .card-poster.noimg {
    display:flex; align-items:center; justify-content:center;
    background:linear-gradient(145deg,var(--bg3),var(--bg4));
  }
  .card-poster.noimg .bignum {
    font-size:52px; font-weight:700; color:var(--acc);
    opacity:.55; text-shadow:0 2px 24px rgba(240,166,60,.25);
  }
  .badge-n {
    position:absolute; top:10px; inset-inline-start:10px;
    background:rgba(8,9,13,.82); backdrop-filter:blur(6px);
    border:1px solid var(--line2); color:var(--fg);
    font-size:12px; font-weight:600; padding:4px 11px; border-radius:999px;
  }
  .badge-done {
    position:absolute; top:10px; inset-inline-end:10px;
    background:rgba(62,207,142,.14); border:1px solid rgba(62,207,142,.4); color:var(--ok);
    font-size:11.5px; font-weight:600; padding:4px 10px; border-radius:999px;
    display:inline-flex; align-items:center; gap:5px;
  }
  .badge-dur {
    position:absolute; bottom:10px; inset-inline-end:10px;
    background:rgba(8,9,13,.82); backdrop-filter:blur(6px);
    border:1px solid var(--line2); color:var(--fg);
    font-size:11.5px; font-weight:500; padding:3px 9px; border-radius:8px;
    font-variant-numeric:tabular-nums;
    direction:ltr;
  }
  .card-progress { position:absolute; bottom:0; inset-inline:0; height:4px; background:rgba(255,255,255,.08); }
  .card-progress span { display:block; height:100%; background:var(--acc); border-radius:0 3px 3px 0; }
  .card-body { padding:13px 15px 15px; display:flex; flex-direction:column; gap:6px; }
  .card-title {
    font-size:14px; font-weight:600; line-height:1.6;
    display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden;
    min-height:44px;
  }
  .card-meta { color:var(--mut2); font-size:12px; display:flex; gap:6px; align-items:center; flex-wrap:wrap; }
  .card-meta .resume-at { color:var(--acc); font-weight:600; }

  /* ---------- footer ---------- */
  footer { margin-top:56px; padding-top:18px; border-top:1px solid var(--line);
           display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap; }
  footer .f-brand { display:flex; align-items:center; gap:8px; color:var(--mut2); font-size:12.5px; }
  footer .f-brand svg { width:16px; height:16px; color:var(--acc); opacity:.8; }
  footer .f-note { color:var(--mut2); font-size:12px; }

  .empty-hint { color:var(--mut2); font-size:13px; padding:22px; text-align:center;
                border:1px dashed var(--line2); border-radius:14px; }

  @media (max-width:640px) {
    .hero { flex-direction:column; }
    .hero-poster { width:100%; height:150px; }
    .wrap { padding:20px 14px 48px; }
  }
</style>
</head>
<body>
<div class="wrap">
  <div class="brand-row">
    <svg class="brand-mark" viewBox="0 0 22 22" aria-hidden="true">
      <rect x="1.25" y="1.25" width="19.5" height="19.5" rx="6" fill="none" stroke="currentColor" stroke-width="1.5" opacity=".55"/>
      <path d="M8.6 6.9v8.2c0 .62.68 1 1.2.66l6.3-4.1a.78.78 0 0 0 0-1.32l-6.3-4.1c-.52-.34-1.2.04-1.2.66z" fill="currentColor"/>
    </svg>
    <span class="brand-word">connect2mp4</span>
    <span class="head-sep"></span>
    <span data-i18n="brand_sub">کتابخانه دوره</span>
    <span id="home-slot"></span>
    <button class="lang-pill" id="lang-btn" type="button" title="فارسی / English">EN</button>
  </div>

  <h1 class="course-title" id="course-title"></h1>
  <div class="meta-pills" id="meta-pills"></div>

  <div id="hero-slot"></div>

  <div class="section-head">
    <h2 data-i18n="all_eps">همه قسمت‌ها</h2>
    <span id="grid-sub"></span>
  </div>
  <main class="grid" id="grid"></main>

  <footer>
    <span class="f-brand">
      <svg viewBox="0 0 22 22" aria-hidden="true">
        <rect x="1.25" y="1.25" width="19.5" height="19.5" rx="6" fill="none" stroke="currentColor" stroke-width="1.5" opacity=".55"/>
        <path d="M8.6 6.9v8.2c0 .62.68 1 1.2.66l6.3-4.1a.78.78 0 0 0 0-1.32l-6.3-4.1c-.52-.34-1.2.04-1.2.66z" fill="currentColor"/>
      </svg>
      <span data-i18n="made_with">ساخته‌شده با connect2mp4</span>
    </span>
    <span class="f-note" id="foot-note"></span>
  </footer>
</div>

<script>
window.__SHELF__ = __MANIFEST_JSON__;
window.__NOTE__ = __FOOTNOTE_JSON__;

(function () {
  'use strict';
  var SHELF = window.__SHELF__ || {};
  var EPS = SHELF.episodes || [];
  var CID = SHELF.course_id || 'course';
  var NOTE = window.__NOTE__ || {};

  // ------------------------------------------------ v16 i18n (fa / en)
  var LANG_KEY = 'c2mp4.lang';
  var FA_DIGITS = '۰۱۲۳۴۵۶۷۸۹';
  var lang = 'fa';
  try { lang = localStorage.getItem(LANG_KEY) === 'en' ? 'en' : 'fa'; } catch (e) {}
  var I18N = {
    fa: {
      brand_sub: 'کتابخانه دوره', all_eps: 'همه قسمت‌ها', made_with: 'ساخته‌شده با connect2mp4',
      home_all: 'همه دوره‌ها', episodes: 'قسمت', total: 'مجموع', watched_eps: 'قسمت دیده‌شده',
      progress_note: 'پیشرفت شما همین‌جا ذخیره می‌شود',
      hr_min: '{h} ساعت و {m} دقیقه', hr: '{h} ساعت', min: '{m} دقیقه',
      cont_watch: 'ادامه تماشا', start_course: 'شروع دوره',
      ep_of: 'قسمت {n} از {m}', paused_at: 'توقف در', resume: 'ادامه', play: 'پخش',
      no_eps: 'هنوز قسمتی ساخته نشده است.', nothing: 'چیزی برای نمایش نیست.',
      ep_n: 'قسمت {n}', watched: '✓ دیده‌شده', att: 'حضور', msgs: 'پیام',
      resume_from: 'ادامه از', foot_built: 'ساخته‌شده در {b} · {n} قسمت',
      title_fa: 'کتابخانه دوره',
    },
    en: {
      brand_sub: 'Course library', all_eps: 'All episodes', made_with: 'Made with connect2mp4',
      home_all: 'All courses', episodes: 'episodes', total: 'total', watched_eps: 'episodes watched',
      progress_note: 'Your progress is saved right here',
      hr_min: '{h} hr {m} min', hr: '{h} hr', min: '{m} min',
      cont_watch: 'Continue watching', start_course: 'Start course',
      ep_of: 'Episode {n} of {m}', paused_at: 'paused at', resume: 'Resume', play: 'Play',
      no_eps: 'No episodes built yet.', nothing: 'Nothing here yet.',
      ep_n: 'Episode {n}', watched: '✓ Watched', att: 'attendees', msgs: 'messages',
      resume_from: 'resume at', foot_built: 'built {b} · {n} episodes',
      title_fa: 'Course library',
    },
  };
  function t(k, map) {
    var d = I18N[lang] || I18N.fa;
    var s = d[k] != null ? d[k] : (I18N.fa[k] != null ? I18N.fa[k] : k);
    if (map) for (var kk in map) s = s.split('{' + kk + '}').join(String(map[kk]));
    return s;
  }
  function num(x) {
    var s = String(x);
    return lang === 'fa' ? s.replace(/\d/g, function (d) { return FA_DIGITS[+d]; }) : s;
  }
  function setLang(l) {
    lang = l === 'en' ? 'en' : 'fa';
    try { localStorage.setItem(LANG_KEY, lang); } catch (e) {}
    applyLang();
  }
  function applyLang() {
    var h = document.documentElement;
    h.lang = lang; h.dir = lang === 'fa' ? 'rtl' : 'ltr';
    h.classList.toggle('lang-fa', lang === 'fa');
    h.classList.toggle('lang-en', lang === 'en');
    document.querySelectorAll('[data-i18n]').forEach(function (el) { el.textContent = t(el.dataset.i18n); });
    document.getElementById('lang-btn').textContent = lang === 'fa' ? 'EN' : 'فا';
    document.title = (SHELF.title || '') + ' — ' + t('title_fa');
    renderAll();
  }

  // "همه دوره‌ها / All courses" back-link to the multi-course home (written by `shelf`)
  function renderHomeLink() {
    var slot = document.getElementById('home-slot');
    if (!slot) return;
    if (!SHELF.home_url) { slot.innerHTML = ''; return; }
    slot.innerHTML =
      '<span class="head-sep"></span>' +
      '<a class="home-link" href="' + esc(SHELF.home_url) + '">' +
        '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2.5 7.2 8 2.4l5.5 4.8" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/><path d="M4 7.6V13a.6.6 0 0 0 .6.6h6.8a.6.6 0 0 0 .6-.6V7.6" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>' +
        esc(t('home_all')) + '</a>';
  }

  // ---------- tiny helpers ----------
  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }
  function fmtHms(sec) {
    sec = Math.max(0, Math.floor(sec || 0));
    var h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
    var mm = (h ? String(m).padStart(2, '0') : String(m));
    var ss = String(s).padStart(2, '0');
    return num(h ? h + ':' + mm + ':' + ss : mm + ':' + ss);
  }
  function fmtTotal(sec) {
    sec = Math.floor(sec || 0);
    var h = Math.floor(sec / 3600), m = Math.round((sec % 3600) / 60);
    if (h && m) return t('hr_min', { h: num(h), m: num(m) });
    if (h) return t('hr', { h: num(h) });
    return t('min', { m: num(m) });
  }
  function progressKey(nn) { return 'c2mp4.course:progress:' + CID + ':' + nn; }
  function readProgress(n) {
    // player writes zero-padded episode numbers (:01); ep.n here is 1-based int
    var nn = String(n);
    while (nn.length < 2) nn = '0' + nn;
    try { return JSON.parse(localStorage.getItem(progressKey(nn)) || 'null'); }
    catch (e) { return null; }
  }

  // ---------- header ----------
  var totalDur = 0, doneCount = 0, anyProgress = null;
  EPS.forEach(function (ep) {
    totalDur += ep.duration_sec || 0;
    var p = readProgress(ep.n);
    if (p && p.done) doneCount += 1;
    if (p && !p.done && p.t > 20000 && (!anyProgress || p.at > anyProgress.p.at)) anyProgress = { ep: ep, p: p };
  });

  function renderHeader() {
    document.getElementById('course-title').textContent = SHELF.title || '';
    document.getElementById('meta-pills').innerHTML =
      '<span class="pill"><span class="dot"></span><b>' + num(EPS.length) + '</b>&nbsp;' + esc(t('episodes')) + '</span>' +
      '<span class="pill">' + esc(t('total')) + ' <b>' + fmtTotal(totalDur) + '</b></span>' +
      (doneCount ? '<span class="pill"><b>' + num(doneCount) + '</b>&nbsp;' + esc(t('watched_eps')) + '</span>' : '') +
      '<span class="pill">' + esc(t('progress_note')) + '</span>';
    document.getElementById('grid-sub').textContent = num(EPS.length) + ' ' + t('episodes');
    document.getElementById('foot-note').textContent =
      t('foot_built', { b: num(NOTE.built_at || ''), n: num(NOTE.episodes || EPS.length) });
  }

  // ---------- continue hero ----------
  function renderHero() {
    var hero = document.getElementById('hero-slot');
    var target = anyProgress ? anyProgress.ep : EPS[0];
    if (!target) {
      hero.innerHTML = '<div class="empty-hint">' + esc(t('no_eps')) + '</div>';
      return;
    }
    var p = anyProgress ? anyProgress.p : null;
    var posterHtml = target.poster
      ? '<img src="' + esc(target.poster) + '" alt="" onerror="this.parentNode.classList.add(\'noimg\');this.remove()">'
      : '';
    var pct = p && target.duration_sec ? Math.min(100, Math.round(100 * p.t / (target.duration_sec * 1000))) : 0;
    hero.innerHTML =
      '<a class="hero" href="' + esc(target.url) + '?autoplay=1">' +
        '<div class="hero-poster' + (target.poster ? '' : ' noimg') + '">' + posterHtml + '</div>' +
        '<div class="hero-body">' +
          '<span class="hero-kicker">' + esc(p ? t('cont_watch') : t('start_course')) + '</span>' +
          '<span class="hero-title">' + esc(target.title) + '</span>' +
          '<span class="hero-sub">' +
            esc(t('ep_of', { n: num(target.n), m: num(EPS.length) })) +
            (p ? ' · ' + esc(t('paused_at')) + ' ' + fmtHms(p.t / 1000) : ' · ' + fmtHms(target.duration_sec)) +
          '</span>' +
          '<span class="hero-cta">' +
            '<span class="btn-play"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5.4v13.2c0 .8.9 1.3 1.6.9l10.2-6.6c.6-.4.6-1.4 0-1.8L9.6 4.5c-.7-.4-1.6.1-1.6.9z" fill="currentColor"/></svg>' +
            esc(p ? t('resume') : t('play')) + '</span>' +
            '<span class="hero-progress card-progress" style="position:static;height:5px;border-radius:99px;overflow:hidden"><span style="width:' + pct + '%"></span></span>' +
          '</span>' +
        '</div>' +
      '</a>';
  }

  // ---------- grid ----------
  function renderGrid() {
    var grid = document.getElementById('grid');
    if (!EPS.length) {
      grid.innerHTML = '<div class="empty-hint">' + esc(t('nothing')) + '</div>';
      return;
    }
    grid.innerHTML = EPS.map(function (ep) {
      var p = readProgress(ep.n);
      var pct = p && ep.duration_sec ? Math.min(100, Math.round(100 * p.t / (ep.duration_sec * 1000))) : 0;
      var poster = ep.poster
        ? '<img src="' + esc(ep.poster) + '" alt="" loading="lazy" onerror="this.remove();this.parentNode.classList.add(\'noimg\');this.parentNode.insertAdjacentHTML(\'beforeend\',\'<span class=bignum>' + num(ep.n) + '</span>\')">'
        : '<span class="bignum">' + num(ep.n) + '</span>';
      var resume = (p && !p.done && p.t > 20000)
        ? ' · <span class="resume-at">' + esc(t('resume_from')) + ' ' + fmtHms(p.t / 1000) + '</span>'
        : '';
      return '' +
        '<a class="card" href="' + esc(ep.url) + '?autoplay=1">' +
          '<span class="card-poster' + (ep.poster ? '' : ' noimg') + '">' + poster +
            '<span class="badge-n">' + esc(t('ep_n', { n: num(ep.n) })) + '</span>' +
            (p && p.done ? '<span class="badge-done">' + esc(t('watched')) + '</span>' : '') +
            '<span class="badge-dur">' + fmtHms(ep.duration_sec) + '</span>' +
            '<span class="card-progress"><span style="width:' + pct + '%"></span></span>' +
          '</span>' +
          '<span class="card-body">' +
            '<span class="card-title">' + esc(ep.title) + '</span>' +
            '<span class="card-meta">' + num(ep.people || 0) + ' ' + esc(t('att')) + ' · ' + num(ep.chat || 0) + ' ' + esc(t('msgs')) + resume + '</span>' +
          '</span>' +
        '</a>';
    }).join('');
  }

  function renderAll() {
    renderHomeLink();
    renderHeader();
    renderHero();
    renderGrid();
  }

  document.getElementById('lang-btn').addEventListener('click', function () {
    setLang(lang === 'fa' ? 'en' : 'fa');
  });

  applyLang();
})();
</script>
</body>
</html>
"""
