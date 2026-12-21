/* کارگاه (Kargah) app - vanilla JS, zero dependencies, SSE-driven.
   Talks ONLY to the localhost workshop server (X-Kargah guard).
   v15: + Library manager, Export Station, Settings, Archive inspector,
         persisted job history, honest output-size estimates. */
'use strict';

(function () {
  // ---------------------------------------------------------------- helpers
  const $ = (s) => document.querySelector(s);
  const $$ = (s) => Array.from(document.querySelectorAll(s));
  const esc = (s) => String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  const faDigits = (s) => String(s).replace(/\d/g, (d) => '۰۱۲۳۴۵۶۷۸۹'[+d]);
  const state = {
    lang: localStorage.getItem('kargah.lang') || 'fa',
    uiScale: 100,
    view: 'home',
    disc: null,
    order: [],
    jobs: [],
    history: [],
    settings: {},
    caps: {},
    currentJobId: null,
    sseOk: false,
    logOpen: false,
    logTimer: null,
    elapsedTimer: null,
    doctorJobId: null,
    powerArmed: false,
    lib: null,
    exp: null,
  };

  // ---------------------------------------------------------------- i18n
  const I18N = {
    fa: {
      tab_workshop: 'کارگاه', tab_library: 'کتابخانه', tab_export: 'خروجی گرفتن', tab_settings: 'تنظیمات',
      jobs: 'کارها', doctor: 'دکتر', back: 'بازگشت', cancel: 'لغو', log: 'لاگ موتور',
      intake_title: 'کلاس‌هایت را به کارگاه بسپار',
      intake_sub: 'پوشه‌ی زیپ‌های Adobe Connect را بده؛ کارگاه همه را به یک Course Pack با شلف و پیشرفت تماشا تبدیل می‌کند.',
      path_ph: 'مسیر پوشه… مثلاً C:\\Classes\\ریاضی',
      analyze: 'تحلیل', pick: 'انتخاب پوشه…',
      intake_hint: 'می‌توانی مسیر را از Explorer (Shift + کلیک راست ← Copy as path) کپی و همین‌جا بچسبانی.',
      course_title: 'عنوان دوره', output_dir: 'پوشه‌ی خروجی (خالی = پیش‌فرض کنار منبع)',
      opt_force: 'ساخت مجدد اجباری (نادیده‌گرفتن کش)',
      opt_shelf: 'بعد از ساخت، صفحه‌ی «همه دوره‌ها» هم ساخته شود',
      start_build: 'شروع ساخت', recent: 'کارهای اخیر',
      drop_hint: 'مرورگر مسیر پوشه را به صفحه نمی‌دهد — دکمه‌ی «انتخاب پوشه…» یا چسباندن مسیر.',
      empty_folder: 'این پوشه هیچ آرشیو Adobe Connect‌ای ندارد.',
      all_valid: 'همه قسمت‌ها سالم‌اند', some_invalid: 'قسمت(های) ناسالم نادیده گرفته می‌شوند',
      episodes_unit: 'قسمت', total_size: 'حجم منبع‌ها', est_out: 'برآورد خروجی',
      kind_course: 'پوشه‌ی کلاس‌ها', kind_single: 'تک آرشیو', kind_shelf: 'پوشه‌ی دوره‌ها', kind_pack: 'Course Pack موجود',
      pack_hint: 'این پوشه خودش یک Course Pack است — صفحه‌ی «همه دوره‌ها» را روی پوشه‌ی والدش بساز.',
      order_manual: 'چیدمان دستی شما', order_auto: 'چیدمان خودکار',
      queued: 'در صف', running: 'در حال ساخت', done: 'انجام شد', failed: 'خطا', canceled: 'لغو شد',
      cached: 'از کش',
      st_extract: 'باز کردن', st_parse: 'پارس', st_scene: 'مدل صحنه', st_assets: 'رسانه و اسلایدها', st_pack: 'بسته‌بندی',
      done_kicker: 'Course Pack آماده است 🎉', canceled_kicker: 'ساخت لغو شد — قسمت‌های ساخته‌شده داخل پک مانده‌اند.',
      failed_kicker: 'ساخت با خطا متوقف شد',
      open_library: 'باز کردن کتابخانه', open_folder: 'باز کردن پوشه', build_new: 'ساخت جدید',
      ep_done: 'قسمت آماده', ep_failed: 'قسمت خراب', skipped_n: 'ردشده', canceled_n: 'لغوشده',
      shelf_job: 'صفحه‌ی همه دوره‌ها', doctor_job: 'دکتر محیط', export_job: 'خروجی گرفتن',
      doctor_running: 'دکتر دارد ابزارها را بررسی می‌کند…', doctor_ok: 'همه‌چیز آماده است', doctor_bad: 'چیزی کم است — جزئیات زیر',
      shutdown_confirm: 'مطمئنی؟', shutdown_msg: 'کارگاه بسته شد — این صفحه دیگر کار نمی‌کند.',
      empty_jobs: 'هنوز کاری انجام نشده.',
      no_library: 'کتابخانه پیدا نشد', pick_unavailable: 'انتخابگر بومی در دسترس نیست — مسیر را بچسبان.',
      shelf_done: 'صفحه‌ی «همه دوره‌ها» هم آماده شد', home_open: 'باز کردن صفحه‌ی خانه',
      elapsed: 'زمان', pickdir_fail: 'انتخاب پوشه انجام نشد',
      // inspector
      ins_title: 'بازرسی آرشیو', ins_valid: 'اعتبار', ins_duration: 'مدت', ins_audio: 'صدای منبع', ins_video: 'ویدئوی منبع',
      ins_size: 'حجم', ins_flvs: 'استریم‌های FLV', ins_members: 'اعضای زیپ', ins_uncomp: 'حجم بازشده',
      ins_resolution: 'رزولوشن', ins_est: 'برآورد خروجی (با بیت‌ریت فعلی)', ins_parsed: 'نام رصدشده',
      ins_series: 'شناسه‌ی سری', ins_part: 'بخش', ins_people: 'حاضران', ins_chat: 'پیام‌های چت',
      ins_docs: 'سندها', ins_streams_hdr: 'استریم‌های نمونه‌گیری‌شده (بدون باز کردن زیپ)',
      ins_yes: 'دارد', ins_no: 'ندارد', ins_unknown: 'نامشخص', ins_note: 'برآورد واقعی است؛ خروجی نهایی به محتوای اسلایدها بستگی دارد.',
      // library
      lib_title: 'کتابخانه‌ی دوره‌ها',
      lib_sub: 'پوشه‌ای که Course Packها داخلش ساخته شده را بده؛ کارگاه همه را با پوستر، مدت و آمار نشان می‌دهد.',
      lib_scan: 'اسکن', lib_open: 'کتابخانه', lib_reveal: 'نمایش در پوشه', lib_home: 'صفحه‌ی همه',
      lib_build_home: 'ساخت صفحه‌ی همه دوره‌ها', lib_packs: 'دوره', lib_raw: 'پوشه‌ی خام (بسته نشده)',
      lib_empty: 'اینجا Course Packی پیدا نشد — اول از تب «کارگاه» یک دوره بساز.',
      lib_home_ready: 'صفحه‌ی همه‌ی دوره‌ها این‌جاست', lib_eps: 'قسمت',
      // export
      exp_title: 'ایستگاه خروجی',
      exp_sub: 'یک جلسه‌ی «ساخته‌شده» (Course Pack، پوشه‌ی sessions/NN یا scene.json) را بده و همان را به MP4/MKV/WebM/M4A/… تبدیل کن — همان موتور رندر، همان کیفیت.',
      exp_check: 'بررسی منبع', exp_source_bad: 'منبع قابل قبول نیست',
      exp_episode: 'قسمت', exp_format: 'قالب', exp_quality: 'کیفیت', exp_mode: 'تم اتاق',
      exp_from: 'از (mm:ss یا ثانیه)', exp_to: 'تا (خالی = آخر)',
      exp_start: 'شروع خروجی', exp_ready: 'منبع آماده است', exp_dur: 'مدت',
      exp_est: 'برآورد حجم', exp_assets_bad: 'assets/assets.json پیدا نشد — اول جلسه را بساز.',
      exp_done_kicker: 'فایل خروجی آماده است 🎉', exp_download: 'دانلود فایل',
      exp_gif_cap: 'GIF حداکثر ۶۰ ثانیه است.',
      exp_bad_range: 'بازه‌ی نامعتبر است.',
      exp_note: 'خروجی‌ها در پوشه‌ی exports/ کنار جلسه ذخیره می‌شوند.',
      // settings
      set_title: 'تنظیمات کارگاه',
      set_sub: 'همه‌چیز روی همین ماشین ذخیره می‌شود (~/.connect2mp4) و برای ساختن‌های بعدی هم می‌ماند.',
      set_audio: 'صوت', set_behavior: 'رفتار', set_history: 'تاریخچه', set_about: 'درباره',
      set_audio_hint: 'بیت‌ریت AAC برای بخش‌های فقط‌صوتی (مونو). پیش‌فرض ۶۴k برای صدای کلاس شفاف است — یک کلاس ۹۰ دقیقه‌ای از ~۴۷۶ مگ WAV به ~۴۳ مگ می‌رسد.',
      set_auto: 'بعد از تمام‌شدن هر کار، خروجی را خودکار باز کن',
      set_history_hint: 'کارهای تمام‌شده در ~/.connect2mp4/kargah_history.json می‌مانند.',
      set_clear: 'پاک کردن تاریخچه‌ی کارها', set_saved: 'ذخیره شد', set_cleared: 'تاریخچه پاک شد',
      set_bitrate_label: 'بیت‌ریت AAC (مونو) — فقط بخش‌های صوتی',
      // display / zoom (v16)
      set_display: 'نمایش', set_zoom_label: 'بزرگ‌نمایی رابط کاربری',
      set_zoom_hint: 'اگر حروف ریز است بزرگ‌ترش کن؛ اگر جا کم است کوچک‌تر. همان‌جا ذخیره می‌شود.',
      zoom_85: '۸۵٪', zoom_100: '۱۰۰٪', zoom_115: '۱۱۵٪', zoom_130: '۱۳۰٪', zoom_150: '۱۵۰٪',
      // shared words (v16 - no more inline mixing)
      part_word: 'بخش', ok_word: 'سالم است', server_unreachable: 'سرور کارگاه در دسترس نیست',
      job_kind_course: 'ساخت دوره', job_kind_shelf: 'صفحه‌ی همه دوره‌ها', job_kind_export: 'خروجی گرفتن', job_kind_doctor: 'دکتر محیط',
      // source details reported by the engine, in Persian
      detail_archive: 'آرشیو Adobe Connect', detail_scene: 'پوشه‌ی scene.json', detail_scene_json: 'فایل scene.json',
      detail_extracted: 'پوشه‌ی آرشیو باز‌شده', detail_ok: 'سالم است',
      // export format names (fa)
      fmt_mp4: 'MP4 (پیشنهادی)', fmt_mkv: 'MKV (آرشیو)', fmt_flv: 'FLV (قدیمی)',
      fmt_webm: 'WebM (متن‌باز)', fmt_m4a: 'M4A (فقط صدا)', fmt_mp3: 'MP3 (فقط صدا)', fmt_gif: 'GIF (≤۶۰ ثانیه)',
      q_high: 'بالا · CRF ۱۹', q_balanced: 'متعادل · پیش‌فرض', q_fast: 'سریع · فایل کوچک‌تر',
      m_studio: 'استودیو (تیره)', m_faithful: 'وفادار به اتاق اصلی',
      // health dots
      hd_ffmpeg: 'ffmpeg (رندر ویدئو)', hd_poppler: 'poppler (PDF اسلایدها)', hd_node: 'node (ضبط فریم‌ها)', hd_chromium: 'chromium (مرورگر ضبط)',
      // shelf/home buttons
      lib_home_btn: 'صفحه‌ی همه دوره‌ها ↗',
      power_title: 'بستن کارگاه',
    },
    en: {
      tab_workshop: 'Workshop', tab_library: 'Library', tab_export: 'Export', tab_settings: 'Settings',
      jobs: 'Jobs', doctor: 'Doctor', back: 'Back', cancel: 'Cancel', log: 'Engine log',
      intake_title: 'Hand your classes to the workshop',
      intake_sub: 'Point it at a folder of Adobe Connect zips; Kargah turns them into one Course Pack with a shelf and watch progress.',
      path_ph: 'folder path… e.g. C:\\Classes\\Calculus',
      analyze: 'Analyze', pick: 'Choose folder…',
      intake_hint: 'Copy the path from Explorer (Shift + right-click → Copy as path) and paste it here.',
      course_title: 'Course title', output_dir: 'Output folder (empty = default next to source)',
      opt_force: 'Force rebuild (ignore the stage cache)',
      opt_shelf: 'Also build the multi-course home page afterwards',
      start_build: 'Start build', recent: 'Recent jobs',
      drop_hint: 'Browsers never reveal folder paths — use “Choose folder…” or paste the path.',
      empty_folder: 'No Adobe Connect archives in that folder.',
      all_valid: 'All episodes are valid', some_invalid: 'invalid episode(s) will be skipped',
      episodes_unit: 'episodes', total_size: 'source size', est_out: 'estimated output',
      kind_course: 'course folder', kind_single: 'single archive', kind_shelf: 'course folders', kind_pack: 'existing Course Pack',
      pack_hint: 'This folder is already a Course Pack — build the home page on its parent folder instead.',
      order_manual: 'your manual order', order_auto: 'automatic order',
      queued: 'queued', running: 'building', done: 'done', failed: 'failed', canceled: 'canceled',
      cached: 'from cache',
      st_extract: 'Extract', st_parse: 'Parse', st_scene: 'Scene', st_assets: 'Media', st_pack: 'Pack',
      done_kicker: 'Course Pack is ready 🎉', canceled_kicker: 'Build canceled — finished episodes stay in the pack.',
      failed_kicker: 'Build stopped with an error',
      open_library: 'Open library', open_folder: 'Open folder', build_new: 'New build',
      ep_done: 'episode ready', ep_failed: 'episode failed', skipped_n: 'skipped', canceled_n: 'canceled',
      shelf_job: 'Multi-course home', doctor_job: 'Environment doctor', export_job: 'Export',
      doctor_running: 'Checking the environment…', doctor_ok: 'Everything is in place', doctor_bad: 'Something is missing — details below',
      shutdown_confirm: 'Sure?', shutdown_msg: 'Workshop closed — this page is no longer live.',
      empty_jobs: 'No jobs yet.',
      no_library: 'library not found', pick_unavailable: 'Native picker unavailable — paste the path.',
      shelf_done: 'Multi-course home page is ready too', home_open: 'Open home page',
      elapsed: 'elapsed', pickdir_fail: 'Could not open the folder picker',
      // inspector
      ins_title: 'Archive inspector', ins_valid: 'Validity', ins_duration: 'Duration', ins_audio: 'Source audio',
      ins_video: 'Source video', ins_size: 'Size', ins_flvs: 'FLV streams', ins_members: 'Zip members',
      ins_uncomp: 'Uncompressed', ins_resolution: 'Resolution', ins_est: 'Estimated output (at the current bitrate)',
      ins_parsed: 'Parsed name', ins_series: 'Series id', ins_part: 'Part', ins_people: 'Attendees',
      ins_chat: 'Chat messages', ins_docs: 'Documents', ins_streams_hdr: 'Sampled streams (the zip was never extracted)',
      ins_yes: 'yes', ins_no: 'no', ins_unknown: 'unknown', ins_note: 'Estimates are honest math, not guesses - final size depends on slide content.',
      // library
      lib_title: 'Course Library',
      lib_sub: 'Point at the folder that holds your Course Packs; Kargah lists them with posters, durations and stats.',
      lib_scan: 'Scan', lib_open: 'Library', lib_reveal: 'Reveal', lib_home: 'Home page',
      lib_build_home: 'Build multi-course home', lib_packs: 'courses', lib_raw: 'raw folder (not packed)',
      lib_empty: 'No Course Packs here - build one from the Workshop tab first.',
      lib_home_ready: 'The multi-course home page lives here', lib_eps: 'episodes',
      // export
      exp_title: 'Export Station',
      exp_sub: 'Give it a BUILT session (a Course Pack, a sessions/NN folder, or a scene.json) and render it to MP4/MKV/WebM/M4A/… - same render engine, same quality.',
      exp_check: 'Check source', exp_source_bad: 'source is not exportable',
      exp_episode: 'Episode', exp_format: 'Format', exp_quality: 'Quality', exp_mode: 'Room theme',
      exp_from: 'From (mm:ss or seconds)', exp_to: 'To (empty = end)',
      exp_start: 'Start export', exp_ready: 'source ready', exp_dur: 'duration',
      exp_est: 'size estimate', exp_assets_bad: 'assets/assets.json not found - build the session first.',
      exp_done_kicker: 'Export file is ready 🎉', exp_download: 'Download file',
      exp_gif_cap: 'GIF is capped at 60 seconds.',
      exp_bad_range: 'Invalid range.',
      exp_note: 'Outputs land in the exports/ folder next to the session.',
      // settings
      set_title: 'Workshop settings',
      set_sub: 'Everything is stored on this machine (~/.connect2mp4) and reused for future builds.',
      set_audio: 'Audio', set_behavior: 'Behavior', set_history: 'History', set_about: 'About',
      set_audio_hint: 'AAC bitrate for audio-only segments (mono). 64k is transparent for classroom speech - a 90-minute class shrinks from ~476 MB of WAV to ~43 MB.',
      set_auto: 'Open the finished artifact automatically when a job completes',
      set_history_hint: 'Finished jobs are kept in ~/.connect2mp4/kargah_history.json.',
      set_clear: 'Clear job history', set_saved: 'Saved', set_cleared: 'History cleared',
      set_bitrate_label: 'AAC bitrate (mono) - audio-only segments',
      // display / zoom (v16)
      set_display: 'Display', set_zoom_label: 'Interface zoom',
      set_zoom_hint: 'Bump it up if the text feels small, down if you need more room. Saved on this machine.',
      zoom_85: '85%', zoom_100: '100%', zoom_115: '115%', zoom_130: '130%', zoom_150: '150%',
      // shared words (v16 - no more inline mixing)
      part_word: 'Part', ok_word: 'ok', server_unreachable: 'workshop server unreachable',
      job_kind_course: 'Course build', job_kind_shelf: 'Multi-course home', job_kind_export: 'Export', job_kind_doctor: 'Environment doctor',
      // source details reported by the engine, in English
      detail_archive: 'Adobe Connect archive', detail_scene: 'scene.json folder', detail_scene_json: 'scene.json file',
      detail_extracted: 'extracted archive folder', detail_ok: 'ok',
      // export format names (en)
      fmt_mp4: 'MP4 (recommended)', fmt_mkv: 'MKV (archival)', fmt_flv: 'FLV (legacy)',
      fmt_webm: 'WebM (open)', fmt_m4a: 'M4A (audio only)', fmt_mp3: 'MP3 (audio only)', fmt_gif: 'GIF (≤60 s)',
      q_high: 'High · CRF 19', q_balanced: 'Balanced · default', q_fast: 'Fast · smaller file',
      m_studio: 'Studio (dark)', m_faithful: 'Faithful (original room)',
      // health dots
      hd_ffmpeg: 'ffmpeg (video render)', hd_poppler: 'poppler (slide PDFs)', hd_node: 'node (frame capture)', hd_chromium: 'chromium (capture browser)',
      // shelf/home buttons
      lib_home_btn: 'Multi-course home ↗',
      power_title: 'Shut the workshop down',
    },
  };
  const T = () => I18N[state.lang] || I18N.fa;
  const t = (k) => (T()[k] != null ? T()[k] : I18N.fa[k] || k);
  const num = (n) => (state.lang === 'fa' ? faDigits(n) : String(n));

  // engine-reported source details arrive in English; map the known ones so
  // the Persian UI never mixes languages (unknown/technical ones pass through)
  const DETAIL_KEYS = [
    ['scene.json file', 'detail_scene_json'], ['scene.json folder', 'detail_scene'],
    ['extracted archive folder', 'detail_extracted'], ['Adobe Connect archive', 'detail_archive'],
    ['ok', 'detail_ok'],
  ];
  function detailText(d) {
    const s = String(d == null ? '' : d);
    if (state.lang !== 'fa') return s;
    for (const [en, key] of DETAIL_KEYS) if (s === en) return t(key);
    return s;
  }
  function jobKindLabel(kind) {
    const key = { course: 'job_kind_course', shelf: 'job_kind_shelf', export: 'job_kind_export', doctor: 'job_kind_doctor' }[kind];
    return key ? t(key) : (kind || '');
  }

  // ---------------------------------------------------------------- ui zoom (v16)
  const UI_SCALES = [85, 100, 115, 130, 150];
  function applyZoom(pct) {
    const v = Math.max(50, Math.min(200, Math.round(+pct || 100)));
    document.documentElement.style.zoom = (v / 100).toFixed(2);
    try { localStorage.setItem('kargah.zoom', String(v)); } catch (_) { /* private mode */ }
    state.uiScale = v;
  }

  // ---------------------------------------------------------------- api
  async function api(route, body) {
    const res = await fetch(route, {
      method: body === undefined ? 'GET' : 'POST',
      headers: body === undefined ? {} : { 'Content-Type': 'application/json', 'X-Kargah': '1' },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
    return data;
  }

  // ---------------------------------------------------------------- toasts
  function toast(msg, kind) {
    const el = document.createElement('div');
    el.className = 'toast' + (kind ? ' ' + kind : '');
    el.textContent = msg;
    $('#toasts').appendChild(el);
    setTimeout(() => { el.style.opacity = '0'; el.style.transition = 'opacity .3s'; }, 3400);
    setTimeout(() => el.remove(), 3800);
  }

  // ---------------------------------------------------------------- static i18n
  function applyLang() {
    document.documentElement.lang = state.lang;
    document.documentElement.dir = state.lang === 'fa' ? 'rtl' : 'ltr';
    document.title = state.lang === 'fa' ? 'کارگاه — connect2mp4' : 'Kargah — connect2mp4';
    document.querySelectorAll('[data-i18n]').forEach((el) => { el.textContent = t(el.dataset.i18n); });
    document.querySelectorAll('[data-i18n-ph]').forEach((el) => { el.placeholder = t(el.dataset.i18nPh); });
    document.querySelectorAll('[data-i18n-title]').forEach((el) => { el.title = t(el.dataset.i18nTitle); });
    $('#lang-btn').textContent = state.lang === 'fa' ? 'EN' : 'فا';
    // mirror the language into the server-side settings (fire and forget).
    // state.settings.lang is synced IMMEDIATELY (not on the response) so a
    // quick A->B->A toggle still posts the second change.
    if (state.settings && state.settings.lang !== state.lang) {
      state.settings.lang = state.lang;
      fetch('/api/settings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Kargah': '1' },
        body: JSON.stringify({ lang: state.lang }),
      }).catch(() => {});
    }
  }

  // ---------------------------------------------------------------- formats
  function fmtSize(bytes) {
    if (!bytes && bytes !== 0) return '—';
    const units = ['B', 'KB', 'MB', 'GB'];
    let v = bytes, u = 0;
    while (v >= 1024 && u < units.length - 1) { v /= 1024; u += 1; }
    const s = (u === 0 ? String(Math.round(v)) : v.toFixed(1));
    return num(s) + ' ' + units[u];
  }
  function fmtElapsed(sec) {
    sec = Math.max(0, Math.floor(sec));
    const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
    const mm = String(m).padStart(2, '0'), ss = String(s).padStart(2, '0');
    return num(h ? `${h}:${mm}:${ss}` : `${mm}:${ss}`);
  }
  function fmtDur(sec) {
    if (!sec && sec !== 0) return t('ins_unknown');
    sec = Math.round(sec);
    const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
    return num(h ? `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}` : `${m}:${String(s).padStart(2, '0')}`);
  }
  function fmtWhen(ts) {
    if (!ts) return '';
    const d = new Date(ts * 1000);
    const hh = String(d.getHours()).padStart(2, '0'), mm = String(d.getMinutes()).padStart(2, '0');
    return num(`${hh}:${mm}`);
  }
  function fmtEst(est) {
    if (!est) return null;
    if (est.audio_only) return '~' + fmtSize((est.low + est.high) / 2);
    return fmtSize(est.low) + ' … ' + fmtSize(est.high);
  }
  function parseTimeToMs(v) {
    v = String(v || '').trim();
    if (!v) return null;
    if (/^\d+(\.\d+)?$/.test(v)) return Math.round(parseFloat(v) * 1000);
    const m = v.match(/^(?:(\d+):)?(\d{1,2}):(\d{1,2})$/);
    if (!m) return NaN;
    return ((+(m[1] || 0) * 3600) + (+m[2] * 60) + (+m[3])) * 1000;
  }

  // ---------------------------------------------------------------- health
  function renderHealth(tools) {
    state.lastTools = tools;
    const defs = [['ffmpeg', 'hd_ffmpeg'], ['poppler', 'hd_poppler'], ['node', 'hd_node'], ['playwright', 'hd_chromium']];
    $('#health').innerHTML = defs.map(([k, labelKey]) => {
      const on = !!(tools && tools[k]);
      return `<span class="hdot ${on ? 'on' : 'off'}" title="${esc(t(labelKey))}: ${on ? '✓' : '✗'}"></span>`;
    }).join('');
  }

  // ---------------------------------------------------------------- views
  const VIEWS = ['home', 'library', 'export', 'settings', 'build'];
  function setView(v) {
    if (!VIEWS.includes(v)) v = 'home';
    state.view = v;
    VIEWS.forEach((name) => {
      const el = $('#view-' + name);
      if (el) el.classList.toggle('hidden', name !== v);
    });
    $$('.nav-btn').forEach((b) => b.classList.toggle('active', b.dataset.view === v));
    if (v === 'library') scanLibrary(true);
    if (v === 'export') renderExportPanel();
    if (v === 'settings') renderSettings();
    if (v !== 'build') stopLogPoll();
  }
  // ---------------------------------------------------------------- discovery
  async function analyze(rawPath) {
    let disc;
    try {
      disc = await api('/api/discover', { path: rawPath });
    } catch (e) {
      toast(e.message, 'err');
      return;
    }
    if (!disc.ok) { toast(disc.error || t('empty_folder'), 'err'); return; }
    state.disc = disc;
    state.order = disc.sessions.filter((s) => s.valid).map((s) => s.path);
    renderWizard();
  }

  function estimateChip(s) {
    const est = fmtEst(s.estimate);
    if (!est) return '';
    return `<span class="mchip est" title="${esc(t('est_out'))}">${esc(t('est_out'))}: ${esc(est)}</span>`;
  }

  function renderWizard() {
    const d = state.disc;
    const byPath = {};
    d.sessions.forEach((s) => { byPath[s.path] = s; });
    // rows follow the manual order (valid ones) + invalid ones appended
    const ordered = state.order.map((p) => byPath[p]).filter(Boolean);
    const invalids = d.sessions.filter((s) => !s.valid);
    const display = ordered.concat(invalids);

    $('#wizard').classList.remove('hidden');
    $('#wiz-path').textContent = d.path || '';
    const kindLabels = { course: 'kind_course', single: 'kind_single', shelf: 'kind_shelf', pack: 'kind_pack', empty: 'kind_course' };
    const kindKey = kindLabels[d.kind] || 'kind_course';
    $('#wiz-kind').textContent = t(kindKey);
    $('#wiz-kind').className = 'chip kind-chip' + (d.kind === 'pack' ? ' acc' : '');

    const valids = d.sessions.filter((s) => s.valid);
    const invalidCount = invalids.length;
    $('#fld-title').style.display = d.kind === 'pack' ? 'none' : '';
    $('#course-title').value = d.suggested_title || $('#course-title').value || '';
    if (d.kind === 'single' && d.default_output) $('#course-output').value = d.default_output;
    // defaults from persisted settings
    if ($('#opt-shelf').dataset.touched !== '1') $('#opt-shelf').checked = !!state.settings.chain_shelf;
    if ($('#opt-force').dataset.touched !== '1') $('#opt-force').checked = !!state.settings.force;

    const totalSize = d.sessions.reduce((a, s) => a + (s.size || 0), 0);
    const rows = display.map((s, i) => {
      const n = i + 1;
      const ordIdx = state.order.indexOf(s.path);
      const ordBtns = s.valid
        ? `<span class="ord">
             <button type="button" data-act="up" data-i="${ordIdx}" title="up">▲</button>
             <button type="button" data-act="down" data-i="${ordIdx}" title="down">▼</button>
           </span>`
        : '<span></span>';
      const status = s.valid
        ? `<span class="wiz-status ok">✓ ${esc(detailText(s.detail))}</span>`
        : `<span class="wiz-status bad" title="${esc(s.detail)}">✗ ${esc(detailText(s.detail.length > 42 ? s.detail.slice(0, 42) + '…' : s.detail))}</span>`;
      const partBadge = s.part != null
        ? `<span class="chip acc" style="padding:2px 9px;font-size:11px">${esc(num(t('part_word') + ' ' + s.part))}</span>`
        : '';
      const epTitle = s.title + (s.part != null
        ? ' — ' + t('part_word') + ' ' + num(s.part) : '');
      const probe = s.probe || {};
      const meta = [];
      if (probe.duration_sec) meta.push(`<span class="mchip">${esc(fmtDur(probe.duration_sec))}</span>`);
      if (probe.audio_codec) meta.push(`<span class="mchip" title="${esc(t('ins_audio'))}">♪ ${esc(probe.audio_codec)}</span>`);
      if (probe.video_codec) meta.push(`<span class="mchip" title="${esc(t('ins_video'))}">▣ ${esc(probe.video_codec)}</span>`);
      const estChip = estimateChip(s);
      const infoBtn = `<button type="button" class="info-btn" data-inspect="${esc(s.path)}" title="${esc(t('ins_title'))}">ⓘ</button>`;
      return `<div class="wiz-row ${s.valid ? '' : 'invalid'}">
        <span class="wiz-n">${esc(num(n))}</span>
        ${ordBtns}
        <span class="wiz-name"><b>${esc(epTitle)}</b><i>${esc(s.name)}</i>${meta.length ? `<span class="wiz-meta">${meta.join('')}${estChip}</span>` : ''}</span>
        ${partBadge}
        <span class="wiz-size">${esc(fmtSize(s.size))}</span>
        <span style="display:flex;align-items:center;gap:8px">${infoBtn}${status}</span>
      </div>`;
    }).join('');
    $('#wiz-table').innerHTML = rows ||
      `<div class="wiz-row"><span class="wiz-n"></span><span></span><span class="wiz-name"><b>${esc(t('empty_folder'))}</b></span><span></span><span></span><span></span></div>`;

    $('#start-btn').disabled = !valids.length || d.kind === 'pack';
    $('#start-btn').querySelector('span').textContent = t('start_build');
    const note = [];
    if (valids.length) note.push(`${num(valids.length)} ${t('episodes_unit')}`);
    if (invalids.length) note.push(num(invalids.length) + ' ✗');
    if (totalSize) note.push(`${t('total_size')} ${fmtSize(totalSize)}`);
    // pack-level estimate: sum the per-session midpoints
    const ests = valids.map((s) => s.estimate).filter(Boolean);
    if (ests.length) {
      const lo = ests.reduce((a, e) => a + (e.low || 0), 0);
      const hi = ests.reduce((a, e) => a + (e.high || 0), 0);
      const anyVideo = ests.some((e) => !e.audio_only);
      note.push(`${t('est_out')} ~${anyVideo ? fmtSize(lo) + '…' + fmtSize(hi) : fmtSize((lo + hi) / 2)}`);
    }
    $('#cli-note').textContent = note.join('  ·  ');

    if (d.kind === 'pack') toast(t('pack_hint'), 'ok');
  }

  function moveRow(i, dir) {
    const j = i + dir;
    if (j < 0 || j >= state.order.length) return;
    const a = state.order[i];
    state.order[i] = state.order[j];
    state.order[j] = a;
    renderWizard();
  }

  // ---------------------------------------------------------------- inspector
  async function openInspect(path) {
    $('#inspect-modal').classList.remove('hidden');
    const body = $('#inspect-body');
    body.innerHTML = `<div class="empty-note">…</div>`;
    let r;
    try {
      r = await api('/api/inspect', { path });
    } catch (e) { body.innerHTML = `<div class="empty-note">${esc(e.message)}</div>`; return; }
    if (!r.ok) { body.innerHTML = `<div class="empty-note">${esc(r.error || 'error')}</div>`; return; }
    const p = r.probe || {};
    const yn = (b) => (b ? t('ins_yes') : (b === false ? t('ins_no') : t('ins_unknown')));
    const streams = Object.entries(p.streams || {}).map(([name, st]) => {
      const bits = [];
      if (st.duration_sec) bits.push(fmtDur(st.duration_sec));
      if (st.audiocodecid) bits.push('♪ ' + esc((state.lang === 'fa' ? '' : '') + (guiCodecName(st.audiocodecid, 'audio') || st.audiocodecid)));
      if (st.videocodecid) bits.push('▣ ' + esc(guiCodecName(st.videocodecid, 'video') || st.videocodecid));
      return `<div class="strow"><b>${esc(name)}</b><span class="chip dim">${bits.join(' · ') || '—'}</span></div>`;
    }).join('');
    body.innerHTML = `
      <div class="ins-grid">
        <span class="k">${esc(t('ins_title'))}</span><span class="v ltr">${esc(r.name)}</span>
        <span class="k">${esc(t('ins_valid'))}</span><span class="v ${r.valid ? 'ok' : 'bad'}" style="color:${r.valid ? 'var(--ok)' : 'var(--bad)'}">${r.valid ? '✓ ' + esc(detailText(r.detail)) : '✗ ' + esc(detailText(r.detail))}</span>
        <span class="k">${esc(t('ins_parsed'))}</span><span class="v">${esc(r.title || '—')}${r.part != null ? ' — ' + esc(num(t('part_word') + ' ' + r.part)) : ''}</span>
        <span class="k">${esc(t('ins_duration'))}</span><span class="v">${esc(fmtDur(p.duration_sec))}</span>
        <span class="k">${esc(t('ins_audio'))}</span><span class="v">${esc(p.audio_codec || t('ins_unknown'))}</span>
        <span class="k">${esc(t('ins_video'))}</span><span class="v">${p.video_codec ? esc(p.video_codec) + (p.width ? ` · ${esc(num(p.width))}×${esc(num(p.height))}` : '') : t('ins_unknown')}</span>
        <span class="k">${esc(t('ins_size'))}</span><span class="v">${esc(fmtSize(r.size))}</span>
        ${p.zip ? `<span class="k">${esc(t('ins_members'))}</span><span class="v">${esc(num(p.zip.members))} · ${esc(t('ins_uncomp'))} ${esc(fmtSize(p.zip.uncompressed))}</span>` : ''}
        ${p.kind === 'scene' && r.scene_summary ? `<span class="k">${esc(t('ins_people'))}</span><span class="v">${esc(num(r.scene_summary.people))}</span>
        <span class="k">${esc(t('ins_chat'))}</span><span class="v">${esc(num(r.scene_summary.chat))}</span>
        <span class="k">${esc(t('ins_docs'))}</span><span class="v">${esc(num(r.scene_summary.documents))}</span>` : ''}
        <span class="k">${esc(t('ins_flvs'))}</span><span class="v">${esc(num(p.flv_files))}</span>
        <span class="k">${esc(t('ins_est'))}</span><span class="v" style="color:var(--info);font-variant-numeric:tabular-nums">${esc(fmtEst(r.estimate) || t('ins_unknown'))}</span>
      </div>
      ${streams ? `<div class="ins-streams"><h3>${esc(t('ins_streams_hdr'))}</h3>${streams}</div>` : ''}
      <div class="set-hint">${esc(t('ins_note'))}</div>`;
  }
  function guiCodecName(cid, kind) {
    const AUDIO = { 2: 'MP3', 4: 'Nellymoser 16kHz', 5: 'Nellymoser 8kHz', 6: 'Nellymoser', 10: 'AAC', 11: 'Speex' };
    const VIDEO = { 2: 'Sorenson H.263', 3: 'Screen Video', 4: 'On2 VP6', 6: 'Screen Video 2', 7: 'H.264/AVC' };
    const tab = kind === 'audio' ? AUDIO : VIDEO;
    return tab[+cid] || null;
  }
  // ---------------------------------------------------------------- build view
  const STAGES = ['extract', 'parse', 'scene', 'assets', 'pack'];
  const RING_LEN = 163.36;

  function openJob(id) {
    state.currentJobId = id;
    setView('build');
    $('#jobs-drawer').classList.add('hidden');
    setLogOpen(state.logOpen);
    renderBuild(getJob(id));
    startLogPoll(id);
    startElapsed();
    if (window.history && history.replaceState) history.replaceState({}, '', '#job-' + id);
  }

  function goHome() {
    state.currentJobId = null;
    setView('home');
    renderRecent();
    if (window.history && history.replaceState) history.replaceState({}, '', ' ');
  }

  function getJob(id) {
    return state.jobs.find((j) => j.id === id)
      || state.history.find((j) => j.id === id) || null;
  }

  function renderBuild(job) {
    if (!job) return;
    $('#job-title').textContent = job.title || job.id;
    const stMap = { queued: 'dim', running: 'acc', done: 'ok', failed: 'bad', canceled: 'dim' };
    const stEl = $('#job-status');
    stEl.textContent = t(job.status);
    stEl.className = 'chip status-chip ' + (stMap[job.status] || 'dim');
    $('#cancel-btn').classList.toggle('hidden', !(job.status === 'running' || job.status === 'queued'));

    const isExport = job.kind === 'export';
    const isCourse = job.kind === 'course';
    // ring + stats
    let pct = 0;
    if (isExport) {
      pct = Math.max(0, Math.min(100, Math.round((job.progress && job.progress.pct) || (job.status === 'done' ? 100 : 0))));
    } else {
      const total = Math.max(1, job.progress.total || 0);
      const finished = (job.progress.done || 0) + (job.progress.failed || 0);
      pct = job.status === 'done' ? 100 : Math.min(100, Math.round(100 * finished / total));
    }
    $('#ring-fg').style.strokeDashoffset = String(RING_LEN * (1 - pct / 100));
    $('#ring-num').textContent = num(pct) + '%';
    const stats = [];
    if (isCourse) {
      stats.push(`<span class="chip">${esc(num(job.progress.done || 0))}/${esc(num(job.progress.total || 0))} ✓</span>`);
      if (job.progress.failed) stats.push(`<span class="chip bad">${esc(num(job.progress.failed))} ✗</span>`);
    }
    if (isExport && job.status === 'running' && job.progress.note) {
      stats.push(`<span class="chip acc">${esc(job.progress.note)}</span>`);
    }
    if (job.started) stats.push(`<span class="chip dim">${esc(t('elapsed'))} ${esc(fmtElapsed((job.ended || Date.now() / 1000) - job.started))}</span>`);
    $('#job-stats').innerHTML = stats.join('');

    // production line (course) / progress bar (export) / none (others)
    $('#line-head').classList.toggle('hidden', !isCourse);
    $('#export-progress').classList.toggle('hidden', !isExport);
    if (isCourse) {
      $('#line-head').innerHTML = '<span></span>' + STAGES.map((s) => `<span>${esc(t('st_' + s))}</span>`).join('') + '<span></span>';
      const ns = Object.keys(job.episodes).map(Number).sort((a, b) => a - b);
      $('#episodes').innerHTML = ns.map((n) => {
        const ep = job.episodes[String(n)];
        const cur = ep.stage;
        const stageIdx = STAGES.indexOf(cur);
        const cells = STAGES.map((s, i) => {
          let cls = 'st';
          if (ep.status === 'done') cls += ' done';
          else if (ep.status === 'cached') cls += ' done';
          else if (ep.status === 'failed' && i >= stageIdx) cls += ' failed';
          else if (ep.status === 'running' && i < stageIdx) cls += ' done';
          else if (ep.status === 'running' && i === stageIdx) cls += ' active';
          return `<span class="${cls}"><span class="dot"></span></span>`;
        }).join('');
        const subBits = [];
        if (ep.source) subBits.push(esc(ep.source));
        if (ep.status === 'running') subBits.push(`<span style="color:var(--acc)">●</span>`);
        if (ep.status === 'cached') subBits.push(`<span class="cachechip">${esc(t('cached'))}</span>`);
        if (ep.duration_hms && ep.status !== 'running') subBits.push(esc(ep.duration_hms));
        if (ep.status === 'failed' && ep.error) subBits.push(`<span class="err">${esc(ep.error.length > 90 ? ep.error.slice(0, 90) + '…' : ep.error)}</span>`);
        return `<div class="ep ${ep.status}">
          <span class="ep-ident">
            <span class="ep-title">${esc(ep.title)}</span>
            <span class="ep-sub">${subBits.join('  ·  ')}</span>
          </span>
          ${cells}
          <span class="ep-dur">${ep.status === 'done' || ep.status === 'cached' ? '✓' : (ep.status === 'failed' ? '✗' : '')}</span>
        </div>`;
      }).join('');
    } else {
      $('#episodes').innerHTML = '';
      if (isExport) {
        $('#pbar-fill').style.width = pct + '%';
        $('#pbar-note').textContent = (job.progress && (job.progress.note || job.progress.state)) || '';
      }
    }

    // done panel
    const panel = $('#done-panel');
    const ended = job.status === 'done' || job.status === 'failed' || job.status === 'canceled';
    panel.classList.toggle('hidden', !ended);
    if (ended) {
      stopElapsed();
      const r = job.result || {};
      const kind = job.status === 'done' ? 'ok' : 'bad';
      const kicker = job.status === 'done' ? t('done_kicker')
        : job.status === 'canceled' ? t('canceled_kicker') : t('failed_kicker');
      let stats = '';
      let actions = '';
      if (job.kind === 'export' && job.status === 'done') {
        const out = r.output || '';
        stats = `<div class="done-stats">
            <span class="chip ok">${esc((r.format || '').toUpperCase())}</span>
            <span class="chip">${esc(fmtSize(r.size))}</span>
          </div>`;
        actions = `<div class="done-actions">
            <button class="btn-acc" type="button" data-act="download" data-path="${esc(out)}">${esc(t('exp_download'))}</button>
            <button class="btn-ghost" type="button" data-act="open-folder" data-path="${esc(r.exports_dir || out)}">${esc(t('open_folder'))}</button>
            <button class="btn-ghost" type="button" data-act="new-build">${esc(t('build_new'))}</button>
          </div>
          <div class="done-path">${esc(out)}</div>`;
      } else if (job.kind === 'export') {
        stats = `<div class="done-stats"><span class="chip bad">${esc(job.error || job.progress.note || 'error')}</span></div>`;
        setLogOpen(true);
      } else if (job.kind === 'course' && job.status !== 'failed') {
        const out = r.output || (job.params && job.params.output) || '';
        stats = `<div class="done-stats">
            <span class="chip ok">${esc(num(r.episodes || 0))} ${esc(t('ep_done'))}</span>
            ${r.skipped && r.skipped.length ? `<span class="chip bad">${esc(num(r.skipped.length))} ${esc(t('ep_failed'))}</span>` : ''}
            ${r.canceled ? `<span class="chip dim">${esc(t('canceled_n'))}</span>` : ''}
          </div>`;
        actions = `<div class="done-actions">
            <button class="btn-acc" type="button" data-act="open-library" data-path="${esc(out)}">${esc(t('open_library'))}</button>
            <button class="btn-ghost" type="button" data-act="open-folder" data-path="${esc(out)}">${esc(t('open_folder'))}</button>
            <button class="btn-ghost" type="button" data-act="new-build">${esc(t('build_new'))}</button>
          </div>
          <div class="done-path">${esc(out)}</div>`;
      } else if (job.kind === 'shelf' && job.status === 'done') {
        const home = r.home || '';
        stats = `<div class="done-stats"><span class="chip ok">${esc(num(r.courses || 0))} ${esc(t('kind_shelf'))}</span><span class="chip">${esc(num(r.episodes || 0))} ${esc(t('ep_done'))}</span></div>`;
        actions = `<div class="done-actions">
            <button class="btn-acc" type="button" data-act="open-file" data-path="${esc(home)}">${esc(t('home_open'))}</button>
            <button class="btn-ghost" type="button" data-act="open-folder" data-path="${esc(r.output || '')}">${esc(t('open_folder'))}</button>
          </div>
          <div class="done-path">${esc(home)}</div>`;
      } else if (job.kind === 'doctor') {
        stats = `<div class="done-stats"><span class="chip ${r.ok ? 'ok' : 'bad'}">${esc(r.ok ? t('doctor_ok') : t('doctor_bad'))}</span></div>`;
      } else if (job.status === 'failed') {
        stats = `<div class="done-stats"><span class="chip bad">${esc(job.error || 'error')}</span></div>`;
        setLogOpen(true);
      }

      panel.className = 'done-panel ' + kind;
      panel.innerHTML = `<div class="done-kicker">${esc(kicker)}</div>${stats}${actions}`;
    }
  }

  // ---------------------------------------------------------------- log
  function setLogOpen(open) {
    state.logOpen = open;
    $('#logbox').classList.toggle('open', open);
    $('#log-view').classList.toggle('hidden', !open);
    $('#log-chev').textContent = open ? '▾' : '▴';
    if (!open) stopLogView();
    else if (state.currentJobId) pollLogNow();
  }
  function startLogPoll(id) {
    stopLogPoll();
    state.logTimer = setInterval(() => {
      if (state.currentJobId !== id) return;
      pollLogNow();
      const job = getJob(id);
      if (job && (job.status === 'done' || job.status === 'failed' || job.status === 'canceled')) stopLogPoll();
    }, 1500);
    pollLogNow();
  }
  function stopLogPoll() { if (state.logTimer) { clearInterval(state.logTimer); state.logTimer = null; } }
  function stopLogView() { /* keep last lines visible; timer handles refresh */ }
  async function pollLogNow() {
    const id = state.currentJobId;
    if (!id) return;
    try {
      const data = await api(`/api/jobs/${encodeURIComponent(id)}/log?tail=400`);
      const view = $('#log-view');
      const atBottom = view.scrollTop + view.clientHeight >= view.scrollHeight - 24;
      view.textContent = (data.lines || []).join('\n');
      if (atBottom) view.scrollTop = view.scrollHeight;
      // doctor modal mirror
      if (state.doctorJobId === id) {
        const out = $('#doctor-out');
        out.textContent = (data.lines || []).join('\n');
        out.scrollTop = out.scrollHeight;
      }
    } catch (e) { /* server going away is fine */ }
  }

  // ---------------------------------------------------------------- elapsed
  function startElapsed() {
    stopElapsed();
    state.elapsedTimer = setInterval(() => {
      const job = getJob(state.currentJobId);
      if (job && job.status === 'running' && job.started) {
        const chip = $('#job-stats .chip.dim');
        if (chip) chip.innerHTML = `${esc(t('elapsed'))} ${esc(fmtElapsed(Date.now() / 1000 - job.started))}`;
      } else stopElapsed();
    }, 1000);
  }
  function stopElapsed() { if (state.elapsedTimer) { clearInterval(state.elapsedTimer); state.elapsedTimer = null; } }

  // ---------------------------------------------------------------- jobs list
  function mergedJobs() {
    // live jobs first (newest), then persisted history entries we don't have live
    const seen = new Set(state.jobs.map((j) => j.id));
    return state.jobs.concat(state.history.filter((j) => !seen.has(j.id)));
  }
  function renderRecent() {
    const recent = mergedJobs().slice(0, 3);
    $('#recent').classList.toggle('hidden', !recent.length);
    $('#recent-list').innerHTML = recent.map((j) => `
      <div class="recent-row" data-job="${esc(j.id)}">
        <span class="r-title">${esc(j.title || j.id)}</span>
        <span class="chip ${j.status === 'done' ? 'ok' : j.status === 'failed' ? 'bad' : 'dim'}">${esc(t(j.status))}</span>
        <span class="r-when">${esc(fmtWhen(j.created))}</span>
      </div>`).join('');
  }
  function renderDrawer() {
    const list = mergedJobs();
    $('#jobs-list').innerHTML = list.length ? list.map((j) => `
      <div class="job-row" data-job="${esc(j.id)}">
        <div class="j-top">
          <span class="j-title">${esc(j.kind === 'doctor' ? t('doctor_job') : (j.kind === 'export' ? t('export_job') + ' · ' : '') + (j.title || j.id))}</span>
          <span class="chip ${j.status === 'done' ? 'ok' : j.status === 'failed' ? 'bad' : 'dim'}">${esc(t(j.status))}</span>
        </div>
        <div class="j-sub">${esc(jobKindLabel(j.kind))} · ${esc(fmtWhen(j.created))}</div>
      </div>`).join('') : `<div class="empty-note">${esc(t('empty_jobs'))}</div>`;
  }

  // ---------------------------------------------------------------- SSE
  function upsertJob(job) {
    const i = state.jobs.findIndex((j) => j.id === job.id);
    if (i >= 0) state.jobs[i] = job; else state.jobs.unshift(job);
    if (state.currentJobId === job.id) renderBuild(job);
    if (state.view === 'home') renderRecent();
    if ($('#jobs-drawer') && !$('#jobs-drawer').classList.contains('hidden')) renderDrawer();
    if (state.doctorJobId === job.id && (job.status === 'done' || job.status === 'failed')) {
      const r = job.result || {};
      const head = $('#modal h2');
      head.textContent = (r.ok ? t('doctor_ok') : t('doctor_bad'));
      head.style.color = r.ok ? 'var(--ok)' : 'var(--bad)';
    }
  }

  function initSSE() {
    const es = new EventSource('/api/events');
    es.onopen = () => { state.sseOk = true; };
    es.onerror = () => {
      if (state.sseOk) state.sseOk = false;
      // graceful fallback: poll state while SSE is down
      if (!state._poll) {
        state._poll = setInterval(async () => {
          try {
            const s = await api('/api/state');
            (s.jobs || []).forEach(upsertJob);
          } catch (e) { /* ignore */ }
        }, 2500);
      }
    };
    es.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.event === 'job' && msg.job) upsertJob(msg.job);
      } catch (e) { /* ignore malformed */ }
    };
  }

  async function refreshState() {
    try {
      const s = await api('/api/state');
      state.caps = s.capabilities || {};
      state.jobs = s.jobs || [];
      state.history = s.history || [];
      state.settings = s.settings || {};
      renderHealth(s.tools);
      if (!state.caps.native_pick) $('#pick-btn').style.display = 'none';
      renderRecent();
    } catch (e) {
      toast(t('server_unreachable') + ': ' + e.message, 'err');
    }
  }
  // ---------------------------------------------------------------- library
  async function scanLibrary(quiet) {
    const path = $('#lib-path').value.trim();
    let r;
    try {
      r = await api('/api/library' + (path ? '?path=' + encodeURIComponent(path) : ''));
    } catch (e) { if (!quiet) toast(e.message, 'err'); return; }
    if (!r.ok) { if (!quiet) toast(r.error || t('lib_empty'), 'err'); return; }
    state.lib = r;
    $('#lib-path').value = r.path;
    $('#lib-result').classList.remove('hidden');
    // remember the root so the next visit opens here
    if (state.settings.library_root !== r.path) {
      state.settings.library_root = r.path;
      api('/api/settings', { library_root: r.path }).catch(() => {});
    }
    renderLibrary();
  }

  function renderLibrary() {
    const r = state.lib;
    if (!r) return;
    $('#lib-meta').innerHTML = `
      <span class="chip acc">${esc(num(r.packs.length))} ${esc(t('lib_packs'))}</span>
      <span class="lib-path">${esc(r.path)}</span>
      ${r.home ? `<button class="chip-btn" type="button" data-act="open-file" data-path="${esc(r.home)}">${esc(t('lib_home_btn'))}</button>` : ''}`;
    $('#packs-grid').innerHTML = r.packs.length ? r.packs.map((p) => {
      const poster = p.poster_abs
        ? `<img alt="" src="/api/file?path=${encodeURIComponent(p.poster_abs)}">`
        : `<span class="glyph">▶</span>`;
      const totalHms = p.total_sec ? fmtDur(p.total_sec) : null;
      return `<div class="pack-card">
        <div class="pack-poster">${poster}
          <span class="eps-badge">${esc(num(p.episodes))} ${esc(t('lib_eps'))}</span>
        </div>
        <div class="pack-body">
          <h3>${esc(p.title || p.name)}</h3>
          <div class="pack-stats">
            ${p.total_sec ? `<span class="chip dim">${esc(totalHms)}</span>` : ''}
            ${p.chat ? `<span class="chip dim">${esc(num(p.chat))} 💬</span>` : ''}
            ${p.people ? `<span class="chip dim">${esc(num(p.people))} 👤</span>` : ''}
          </div>
          <div class="pack-actions">
            ${p.library ? `<button class="chip-btn" type="button" data-act="open-file" data-path="${esc(p.library)}">${esc(t('lib_open'))} ↗</button>` : ''}
            <button class="chip-btn" type="button" data-act="open-folder" data-path="${esc(p.path)}">${esc(t('lib_reveal'))}</button>
            ${r.home ? '' : `<button class="chip-btn" type="button" data-act="build-home" data-path="${esc(r.path)}">${esc(t('lib_build_home'))}</button>`}
          </div>
        </div>
      </div>`;
    }).join('') : `<div class="empty-note">${esc(t('lib_empty'))}</div>`;
    $('#lib-raw').innerHTML = r.raw_folders && r.raw_folders.length
      ? `${esc(t('lib_raw'))}: ${r.raw_folders.map((f) => `<span class="chip dim">${esc(f)}</span>`).join('')}`
      : '';
  }

  async function buildHome(parent) {
    try {
      const res = await api('/api/shelf', { path: parent });
      openJob(res.job.id);
      toast(t('queued') + ' — ' + res.job.id, 'ok');
    } catch (e) { toast(e.message, 'err'); }
  }

  // ---------------------------------------------------------------- export
  const Q_LABEL_KEYS = { high: 'q_high', balanced: 'q_balanced', fast: 'q_fast' };
  const MODE_LABEL_KEYS = { studio: 'm_studio', faithful: 'm_faithful' };
  function renderExportPanel() {
    const ex = state.caps.export || {};
    if (ex.formats) {
      // rebuilt on every language switch too (labels are localized)
      const curFmt = $('#exp-format').value, curQ = $('#exp-quality').value, curM = $('#exp-mode').value;
      const labels = { mp4: t('fmt_mp4'), mkv: t('fmt_mkv'), flv: t('fmt_flv'), webm: t('fmt_webm'), m4a: t('fmt_m4a'), mp3: t('fmt_mp3'), gif: t('fmt_gif') };
      $('#exp-format').innerHTML = ex.formats.map((f) => `<option value="${esc(f)}" ${f === curFmt ? 'selected' : ''}>${esc(labels[f] || f)}</option>`).join('');
      $('#exp-quality').innerHTML = (ex.quality_options || ['balanced']).map((q) =>
        `<option value="${esc(q)}" ${q === curQ ? 'selected' : ''}>${esc(t(Q_LABEL_KEYS[q]) || q)}</option>`).join('');
      $('#exp-mode').innerHTML = (ex.modes || ['faithful']).map((m) =>
        `<option value="${esc(m)}" ${m === curM ? 'selected' : ''}>${esc(t(MODE_LABEL_KEYS[m]) || m)}</option>`).join('');
      state._fmtsInit = true;
      $('#exp-note').textContent = t('exp_note');
    }
    if (state.exp) renderExportInfo();
  }

  async function checkExportSource() {
    const src = $('#exp-source').value.trim();
    if (!src) return;
    $('#exp-panel').classList.remove('hidden');
    $('#exp-info').innerHTML = `<div class="empty-note">…</div>`;
    try {
      const r = await api(`/api/export/info?source=${encodeURIComponent(src)}&episode=${encodeURIComponent($('#exp-episode').value || '')}`);
      if (!r.ok) {
        state.exp = null;
        $('#exp-info').innerHTML = `<div class="empty-note">${esc(r.error || t('exp_source_bad'))}</div>`;
        $('#exp-start-btn').disabled = true;
        return;
      }
      state.exp = r;
      if (r.episodes && r.episodes.length > 1) {
        $('#exp-episode').innerHTML = r.episodes.map((e) =>
          `<option value="${esc(e.n)}">${esc(num(e.n))} — ${esc(e.title || '')}${e.duration_hms ? ' (' + esc(e.duration_hms) + ')' : ''}</option>`).join('');
        $('#exp-episode').classList.remove('hidden');
      } else {
        $('#exp-episode').innerHTML = '';
      }
      renderExportInfo();
    } catch (e) { toast(e.message, 'err'); }
  }

  function renderExportInfo() {
    const r = state.exp;
    if (!r) return;
    $('#exp-panel').classList.remove('hidden');
    $('#exp-info').innerHTML = `
      <div class="exp-title">${esc(r.title || '')}</div>
      <div class="exp-sub-line">${esc(r.session_dir || '')}</div>
      <div class="wiz-meta" style="margin-top:8px">
        <span class="mchip">${esc(t('exp_dur'))}: ${esc(fmtDur((r.duration_ms || 0) / 1000))}</span>
        <span class="mchip ok" style="color:var(--ok)">✓ ${esc(t('exp_ready'))}</span>
      </div>`;
    updateExportEstimate();
    $('#exp-start-btn').disabled = false;
  }

  function updateExportEstimate() {
    const r = state.exp;
    if (!r) return;
    const fmt = $('#exp-format').value;
    const dur = (r.duration_ms || 0) / 1000;
    if (!dur) { $('#exp-estimate').textContent = ''; return; }
    let est;
    if (fmt === 'm4a') est = `~${fmtSize(dur * 128000 / 8)}`;      // export m4a encodes 128k stereo-ish
    else if (fmt === 'mp3') est = `~${fmtSize(dur * 160000 / 8)}`;
    else if (fmt === 'gif') est = `≤ ${fmtSize(dur * 900000 / 8)} (≤${num(60)}s)`;
    else if (fmt === 'webm') est = fmtSize(dur * (150 + 96) * 1000 / 8) + ' … ' + fmtSize(dur * (600 + 96) * 1000 / 8);
    else est = fmtSize(dur * (40 + 128) * 1000 / 8) + ' … ' + fmtSize(dur * (250 + 128) * 1000 / 8);
    $('#exp-estimate').innerHTML = `${esc(t('exp_est'))}: <b>${esc(est)}</b>`;
  }

  async function startExport() {
    const r = state.exp;
    if (!r) return;
    const start = parseTimeToMs($('#exp-start').value);
    if (Number.isNaN(start)) { toast(t('exp_bad_range'), 'err'); return; }
    const end = parseTimeToMs($('#exp-end').value);
    if (Number.isNaN(end)) { toast(t('exp_bad_range'), 'err'); return; }
    if ($('#exp-format').value === 'gif' && state.caps.export && state.caps.export.gif_max_ms) {
      const dur = r.duration_ms || 0;
      const s = start || 0, e2 = end == null ? dur : Math.min(end, dur);
      if (e2 - s > state.caps.export.gif_max_ms) { toast(t('exp_gif_cap'), 'err'); return; }
    }
    try {
      const res = await api('/api/export', {
        source: $('#exp-source').value.trim(),
        episode: $('#exp-episode').value ? parseInt($('#exp-episode').value, 10) : null,
        format: $('#exp-format').value,
        quality: $('#exp-quality').value,
        mode: $('#exp-mode').value,
        start_ms: start,
        end_ms: end,
      });
      openJob(res.job.id);
      toast(t('queued') + ' — ' + res.job.id, 'ok');
    } catch (e) { toast(e.message, 'err'); }
  }

  // ---------------------------------------------------------------- settings
  function renderSettings() {
    const s = state.settings || {};
    // bitrate segmented control
    const choices = (state.caps.audio_bitrate_choices || [48, 64, 80, 96, 112, 128]);
    $('#br-seg').innerHTML = choices.map((b) =>
      `<button type="button" data-br="${b}" class="${+s.audio_bitrate === +b ? 'active' : ''}">${esc(num(b))}k</button>`).join('');
    // interface zoom segmented control (v16)
    const z = state.uiScale || +s.ui_scale || 100;
    $('#zoom-seg').innerHTML = UI_SCALES.map((v) =>
      `<button type="button" data-zoom="${v}" class="${+z === +v ? 'active' : ''}">${esc(t('zoom_' + v))}</button>`).join('');
    $('#set-chain').checked = !!s.chain_shelf;
    $('#set-auto').checked = !!s.auto_open;
    $('#set-about').textContent = state.caps.version || '';
  }

  async function saveSetting(patch) {
    try {
      const r = await api('/api/settings', patch);
      state.settings = r.settings || state.settings;
      toast(t('set_saved'), 'ok');
      renderSettings();
    } catch (e) { toast(e.message, 'err'); }
  }

  // ---------------------------------------------------------------- actions
  async function startBuild() {
    const d = state.disc;
    if (!d) return;
    const payload = {
      path: d.path,
      title: $('#course-title').value.trim() || null,
      output: $('#course-output').value.trim() || null,
      force: $('#opt-force').checked,
      chain_shelf: $('#opt-shelf').checked,
      order: state.order.length > 1 ? state.order.slice() : null,
    };
    try {
      const res = await api('/api/build', payload);
      openJob(res.job.id);
      toast(t('queued') + ' — ' + res.job.id, 'ok');
    } catch (e) { toast(e.message, 'err'); }
  }

  async function openPath(path, reveal) {
    try { await api('/api/open', { path, reveal: !!reveal }); }
    catch (e) { toast(e.message, 'err'); }
  }

  async function pickDir(target) {
    try {
      const res = await api('/api/pickdir', {});
      if (res.ok && res.path) {
        $(target).value = res.path;
        if (target === '#path-input') analyze(res.path);
        if (target === '#lib-path') scanLibrary();
      } else if (res.ok) { /* user dismissed */ }
      else toast(res.error || t('pickdir_fail'), 'err');
    } catch (e) { toast(t('pick_unavailable'), 'err'); }
  }

  async function runDoctor() {
    try {
      const res = await api('/api/doctor', {});
      state.doctorJobId = res.job.id;
      $('#modal').classList.remove('hidden');
      $('#doctor-out').textContent = t('doctor_running');
      $('#modal h2').textContent = t('doctor');
      $('#modal h2').style.color = '';
      pollLogNow();
    } catch (e) { toast(e.message, 'err'); }
  }

  // ---------------------------------------------------------------- wiring
  function wire() {
    $$('.nav-btn').forEach((b) => b.addEventListener('click', () => setView(b.dataset.view)));

    $('#analyze-btn').addEventListener('click', () => analyze($('#path-input').value));
    $('#path-input').addEventListener('keydown', (e) => { if (e.key === 'Enter') analyze($('#path-input').value); });
    $('#pick-btn').addEventListener('click', () => pickDir('#path-input'));

    // drag-drop honesty: browsers do not expose folder paths
    const intake = document.querySelector('.intake');
    ['dragover', 'dragenter'].forEach((ev) => intake.addEventListener(ev, (e) => { e.preventDefault(); intake.classList.add('drag'); }));
    ['dragleave', 'drop'].forEach((ev) => intake.addEventListener(ev, (e) => { e.preventDefault(); intake.classList.remove('drag'); }));
    intake.addEventListener('drop', (e) => {
      e.preventDefault();
      toast(t('drop_hint'), 'ok');
      $('#path-input').focus();
    });

    $('#wiz-table').addEventListener('click', (e) => {
      const insp = e.target.closest('button[data-inspect]');
      if (insp) { openInspect(insp.dataset.inspect); return; }
      const btn = e.target.closest('button[data-act]');
      if (!btn) return;
      moveRow(parseInt(btn.dataset.i, 10), btn.dataset.act === 'up' ? -1 : 1);
    });
    $('#wiz-reset').addEventListener('click', () => { state.disc = null; $('#wizard').classList.add('hidden'); });
    $('#start-btn').addEventListener('click', startBuild);
    $('#opt-shelf').addEventListener('change', (e) => { e.target.dataset.touched = '1'; });
    $('#opt-force').addEventListener('change', (e) => { e.target.dataset.touched = '1'; });

    $('#back-btn').addEventListener('click', goHome);
    $('#cancel-btn').addEventListener('click', async () => {
      if (!state.currentJobId) return;
      try { await api(`/api/jobs/${encodeURIComponent(state.currentJobId)}/cancel`, {}); toast(t('cancel'), 'ok'); }
      catch (e) { toast(e.message, 'err'); }
    });
    $('#log-toggle').addEventListener('click', () => setLogOpen(!state.logOpen));

    // done-panel + recent + drawer + library delegated clicks
    document.addEventListener('click', (e) => {
      const act = e.target.closest('[data-act]');
      if (act) {
        const kind = act.dataset.act;
        if (kind === 'open-library') openPath(act.dataset.path + '/library.html');
        else if (kind === 'open-file') openPath(act.dataset.path);
        else if (kind === 'open-folder') openPath(act.dataset.path, true);
        else if (kind === 'new-build') goHome();
        else if (kind === 'download') window.open('/api/file?path=' + encodeURIComponent(act.dataset.path), '_blank');
        else if (kind === 'build-home') buildHome(act.dataset.path);
        return;
      }
      const row = e.target.closest('[data-job]');
      if (row) openJob(row.dataset.job);
    });

    // library
    $('#lib-scan').addEventListener('click', () => scanLibrary());
    $('#lib-path').addEventListener('keydown', (e) => { if (e.key === 'Enter') scanLibrary(); });
    $('#lib-pick').addEventListener('click', () => pickDir('#lib-path'));

    // export
    $('#exp-check').addEventListener('click', checkExportSource);
    $('#exp-source').addEventListener('keydown', (e) => { if (e.key === 'Enter') checkExportSource(); });
    $('#exp-episode').addEventListener('change', () => { state.exp = null; checkExportSource(); });
    $('#exp-format').addEventListener('change', updateExportEstimate);
    $('#exp-start-btn').addEventListener('click', startExport);

    // settings
    $('#br-seg').addEventListener('click', (e) => {
      const b = e.target.closest('button[data-br]');
      if (b) saveSetting({ audio_bitrate: parseInt(b.dataset.br, 10) });
    });
    $('#zoom-seg').addEventListener('click', (e) => {
      const b = e.target.closest('button[data-zoom]');
      if (!b) return;
      applyZoom(parseInt(b.dataset.zoom, 10));
      saveSetting({ ui_scale: state.uiScale });
    });
    $('#set-chain').addEventListener('change', (e) => saveSetting({ chain_shelf: e.target.checked }));
    $('#set-auto').addEventListener('change', (e) => saveSetting({ auto_open: e.target.checked }));
    $('#clear-history-btn').addEventListener('click', async () => {
      try { await api('/api/jobs/clear', {}); state.jobs = state.jobs.filter((j) => j.status === 'running' || j.status === 'queued'); state.history = []; renderRecent(); toast(t('set_cleared'), 'ok'); }
      catch (e) { toast(e.message, 'err'); }
    });

    $('#jobs-btn').addEventListener('click', () => { renderDrawer(); $('#jobs-drawer').classList.remove('hidden'); });
    $('#drawer-close').addEventListener('click', () => $('#jobs-drawer').classList.add('hidden'));
    $('#doctor-btn').addEventListener('click', runDoctor);
    $('#modal-close').addEventListener('click', () => { $('#modal').classList.add('hidden'); state.doctorJobId = null; });
    $('#modal').addEventListener('click', (e) => { if (e.target.id === 'modal') { $('#modal').classList.add('hidden'); state.doctorJobId = null; } });
    $('#inspect-close').addEventListener('click', () => $('#inspect-modal').classList.add('hidden'));
    $('#inspect-modal').addEventListener('click', (e) => { if (e.target.id === 'inspect-modal') $('#inspect-modal').classList.add('hidden'); });

    $('#lang-btn').addEventListener('click', () => {
      state.lang = state.lang === 'fa' ? 'en' : 'fa';
      localStorage.setItem('kargah.lang', state.lang);
      applyLang();
      if (state.lastTools) renderHealth(state.lastTools);
      if (state.disc) renderWizard();
      const job = getJob(state.currentJobId);
      if (job) renderBuild(job);
      renderRecent();
      renderExportPanel();   // re-localizes the format/quality/mode labels
      if (state.view === 'settings') renderSettings();
      if (state.lib) renderLibrary();
    });

    // power: two-step confirm, then clean shutdown
    $('#power-btn').addEventListener('click', async () => {
      if (!state.powerArmed) {
        state.powerArmed = true;
        $('#power-btn').textContent = t('shutdown_confirm');
        setTimeout(() => { state.powerArmed = false; $('#power-btn').textContent = '⏻'; }, 2600);
        return;
      }
      state.powerArmed = false;
      $('#power-btn').textContent = '⏻';
      try { await api('/api/shutdown', {}); } catch (e) { /* closing anyway */ }
      $('#shutdown-overlay').classList.remove('hidden');
    });

    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        $('#jobs-drawer').classList.add('hidden');
        $('#modal').classList.add('hidden');
        $('#inspect-modal').classList.add('hidden');
      }
      if (e.key === '/' && state.view === 'home' && document.activeElement !== $('#path-input')) {
        e.preventDefault();
        $('#path-input').focus();
      }
    });

    // deep link: #job-XXXX
    const m = (location.hash || '').match(/#job-([a-z0-9]+)/);
    if (m) {
      const tryOpen = () => {
        if (getJob(m[1])) openJob(m[1]);
        return !!getJob(m[1]);
      };
      if (!tryOpen()) setTimeout(tryOpen, 600);
    }
  }
  // ---------------------------------------------------------------- boot
  async function boot() {
    // instant zoom from the local cache (the head script already applied it,
    // this only syncs state.uiScale); server settings refine it below
    const zLocal = parseInt(localStorage.getItem('kargah.zoom') || '0', 10);
    if (zLocal) applyZoom(zLocal);
    applyLang();
    wire();
    await refreshState();
    // server-persisted preferences win (they follow the user across browsers)
    if (state.settings.lang && state.settings.lang !== state.lang) {
      state.lang = state.settings.lang;
      localStorage.setItem('kargah.lang', state.lang);
      applyLang();
      if (state.lastTools) renderHealth(state.lastTools);
    }
    if (state.settings.ui_scale) applyZoom(state.settings.ui_scale);
    applyLang();   // now that server settings are loaded, mirror them once
    initSSE();
    // restore the last library root lazily (only when the tab is opened)
    if (state.settings.library_root) $('#lib-path').value = state.settings.library_root;
  }
  boot();
})();
