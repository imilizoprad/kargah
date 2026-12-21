// connect2mp4 player - reads scene.json + assets.json.
//
// Two operating modes sharing the exact same room state engine:
//   1. Capture mode (`?chrome=0`, driven by render/capture_driver.js):
//      Pure deterministic visual state via `await window.player.seek(tMs)`.
//      All viewer UI chrome is hidden, `#stage` sits unscaled at its exact CSS
//      size (`1280x906` in `modes/faithful.css`), no `<audio>` is created, and
//      every `<video>` frame seek awaits browser `seeked` completion before
//      Playwright screenshots `#stage`.
//   2. Live Browser Viewer mode (`connect2mp4.py play ...`):
//      Full interactive lecture player with drift-free wall-clock playback,
//      multi-track synchronized `<audio>` + `<video>`, 0.5x-3x speed with pitch
//      preservation, a segmented chapter timeline, command palette (Ctrl+K),
//      slide thumbnails, frame screenshots, session stats, cinema mode,
//      resume positions and searchable Shares/Slides/Chat/People drawer -
//      zero MP4 rendering wait required. The room engine below is shared
//      verbatim with capture mode; everything UI-side guards on it.

const SPEED_STEPS = [0.5, 0.75, 1, 1.25, 1.5, 1.75, 2, 2.5, 3];

// ---------------------------------------------------------------- v16 i18n
// Two DEDICATED experiences, never a blend: fa = Persian + RTL + Persian
// digits, en = English + LTR + Latin digits. Capture mode (?chrome=0) is
// always en/ltr so MP4 renders stay byte-deterministic. Persisted under
// 'c2mp4.lang' - the SAME key the pack's library.html and the multi-course
// shelf read, so one toggle switches every student-facing page.
const LANG_KEY = 'c2mp4.lang';
const FA_DIGITS = '۰۱۲۳۴۵۶۷۸۹';
const I18N = {
  fa: {
    // header
    btn_library: 'کتابخانه', tip_library: 'بازگشت به کتابخانه‌ی دوره',
    tip_index: 'کشوی فهرست (C)', search: 'جستجو', tip_search: 'جستجوی همه‌چیز (Ctrl+K)',
    tip_stats: 'آمار جلسه (D)', tip_scale: 'جا دادن در پنجره یا پیکسل ۱:۱',
    tip_source: 'بارگذاری scene.json / assets.json از یک نشانی', tip_theme: 'تم اتاق (R)',
    tip_board: 'وایت‌برد تیره (B)', tip_export: 'خروجی گرفتن از جلسه (E)',
    tip_lang: 'English', tip_help: 'میان‌برهای صفحه‌کلید (?)', tip_fullscreen: 'تمام‌صفحه (F)',
    // splash
    splash_loading: 'در حال بارگذاری جلسه', splash_parsing: 'در حال خواندن scene.json…',
    hint_play: 'پخش', hint_shortcuts: 'میان‌برها',
    ap_click: 'برای شروع پخش با صدا کلیک کن', ap_or: 'یا کلید',
    // chips
    resume_from: 'ادامه از', resume_yes: 'ادامه', dismiss: 'بستن', q_mark: '؟',
    nep_kicker: 'قسمت بعدی', play: 'پخش',
    // stats
    stats_aria: 'آمار جلسه', stats_title: 'آمار جلسه',
    // drawer
    tab_shares: 'پخش‌ها', tab_slides: 'اسلایدها', tab_chat: 'گفتگو', tab_people: 'حاضران',
    ph_filter: 'پالایش…  ( / )',
    // source bar
    source: 'منبع', ph_scene: 'نشانی scene.json', ph_assets: 'نشانی assets.json (اختیاری)', load: 'بارگذاری',
    tl_aria: 'خط زمانی جلسه',
    // transport
    tip_back10: '۱۰ ثانیه عقب (J / Shift+←)', tip_playpause: 'پخش / توقف (Space)',
    tip_fwd10: '۱۰ ثانیه جلو (L / Shift+→)', tip_nowplaying: 'پرش به شروع این پخش',
    tip_ep_prev: 'قسمت قبلی (Shift+P)', tip_ep_next: 'قسمت بعدی (Shift+N)',
    tip_mute: 'بی‌صدا / صدا (M)', tip_volume: 'میزان صدا (↑/↓)', tip_speed: 'سرعت پخش ([ / ])',
    tip_copylink: 'کپی لینک در زمان فعلی', tip_screenshot: 'ذخیره‌ی فریم به‌صورت PNG (S)',
    tip_cinema: 'حالت سینما (T)', tip_hideui: 'پنهان‌کردن رابط (H)',
    tip_showui: 'نمایش رابط کاربری (H)',
    // export modal
    export_session: 'خروجی گرفتن از جلسه', tip_close: 'بستن (esc)',
    // palette
    ph_palette: 'پرش به پخش‌ها، اسلایدها، گفتگو، حاضران…',
    pal_nav: 'حرکت', pal_jump: 'پرش', pal_close: 'بستن', pal_empty: 'چیزی پیدا نشد — نام پخش، شماره صفحه، نام حاضر یا متن گفتگو را امتحان کن.',
    pal_export: 'خروجی گرفتن ویدئو از جلسه…', pal_export_sub: 'MP4 · MKV · FLV · WebM · صدا',
    pal_hideui: 'پنهان‌کردن رابط — نمای تمیز', pal_board: 'وایت‌برد تیره — خط سفید',
    // shortcuts
    sc_title: 'میان‌برهای صفحه‌کلید', sc_playback: 'پخش', sc_interface: 'رابط کاربری',
    sc_play: 'پخش / توقف', sc_seek5: 'پرش ۵± ثانیه', sc_seek10: 'پرش ۱۰± ثانیه', sc_step1: 'گام ۱± ثانیه',
    sc_pct: 'پرش به ۰ تا ۹۰٪', sc_speed: 'کندتر / تندتر', sc_next_ep: 'قسمت بعدی (دوره)', sc_prev_ep: 'قسمت قبلی (دوره)',
    sc_search: 'جستجوی همه‌چیز', sc_drawer: 'کشوی فهرست', sc_cinema: 'حالت سینما',
    sc_hide: 'پنهان‌کردن رابط (نمای تمیز)', sc_theme: 'تم اتاق · استودیو / وفادار',
    sc_board: 'وایت‌برد تیره · خط سفید', sc_gear: 'چرخ‌دنده‌ی عنوان پادها',
    sc_gear_sub: 'تنظیمات گفتگو / حاضران / وایت‌برد', sc_export: 'خروجی گرفتن از جلسه (MP4/MKV/FLV…)',
    sc_shot: 'ذخیره‌ی فریم به‌صورت PNG', sc_stats: 'آمار جلسه', sc_full: 'تمام‌صفحه',
    sc_mute: 'بی‌صدا', sc_vol: 'صدا ۱۰±٪', sc_filter: 'پالایش کشو', sc_this: 'همین پنجره',
    pod_settings: 'تنظیمات پاد', ui_restore: 'نمایش رابط کاربری',
    // shares / slides / people
    share_screen: 'نمایش صفحه', share_wb: 'وایت‌برد', share_doc: 'سند',
    document_word: 'سند', page_word: 'صفحه', page_turn: 'اسلاید / ورق زدن', page_short: 'ص',
    kind_screen: 'صفحه‌نمایی', kind_board: 'وایت‌برد', kind_doc: 'سند', kind_share: 'پخش',
    no_shares: 'در این جلسه پخشی ثبت نشده.<br>فهرست فقط چیزهایی را نشان می‌دهد که واقعاً به اشتراک گذاشته شده‌اند.',
    no_page_turns: 'در این جلسه ورق‌زدنی ثبت نشده است.', no_slides_match: 'اسلایدی با این پالایش نیست.',
    no_chats: 'در این جلسه پیام گفتگویی ثبت نشده است.', no_chats_match: 'پیامی با این پالایش نیست.',
    no_people: 'حاضری ثبت نشده است.', no_people_match: 'حاضری با این پالایش نیست.',
    nothing_matches: 'چیزی پیدا نشد.', no_raster: 'بدون تصویر',
    from_time: 'از', in_room: 'حاضر', out_room: 'غایب',
    no_camera: 'دوربینی فعال نیست', nothing_shared: 'چیزی به اشتراک گذاشته نشده',
    doc_unavailable: '(داده‌ی سند در دسترس نیست)', pod_generic: 'پاد',
    // stats rows
    st_clock: 'زمان', st_duration: 'مدت', st_speed: 'سرعت', st_state: 'وضعیت', st_scale: 'مقیاس',
    st_mode: 'تم', st_board: 'وایت‌برد', st_pods: 'پادهای نمایان', st_share: 'پخش فعال', st_page: 'صفحه',
    st_audio: 'صوت‌ها', st_chat: 'پیام‌ها', st_people: 'حاضران', st_events: 'رویدادها',
    v_scrubbing: 'در حال جست‌وجوی زمان', v_playing: 'در حال پخش', v_paused: 'متوقف',
    v_fit: 'جا داده‌شده', v_one2one: '۱:۱', v_dark: 'تیره', v_light: 'روشن',
    // course packs
    last_ep: 'این آخرین قسمت است', first_ep: 'این اولین قسمت است',
    course_complete: 'دوره تمام شد — آفرین!', episode_word: 'قسمت',
    ep_prev_tip: 'قبلی: {t} (Shift+P)', ep_next_tip: 'بعدی: {t} (Shift+N)',
    // splash errors
    splash_cant_load: 'بارگذاری جلسه ممکن نشد', retry: 'تلاش دوباره',
    splash_open: 'یک جلسه را باز کن', splash_paste: 'برای شروع، نشانی scene.json را پایین بچسبان',
    // scale button
    fit: 'جا بده',
    // room / board toasts
    theme_studio: 'استودیو', theme_faithful: 'وفادار (شبیه اتاق اصلی)',
    room_toast: 'تم اتاق: {n} — تعویض (R)', room_toast_short: 'تم اتاق: {n}',
    wb_dark: 'وایت‌برد: تیره · خط سفید', wb_light: 'وایت‌برد: روشن · اصلی',
    wb_dark_tip: 'وایت‌برد: تیره · خط سفید (B)', wb_light_tip: 'وایت‌برد: روشن · اصلی (B)',
    ui_hidden: 'رابط پنهان شد — با H برگردان',
    pod_reset: 'تنظیمات پاد بازنشانی شد', pod_no_settings: 'برای این پاد تنظیمی نیست',
    copy_link_toast: 'لینک کپی شد (با زمان)', copy_link_prompt: 'کپی لینک:',
    shot_capturing: 'در حال گرفتن فریم…', shot_nothing: 'هنوز چیزی برای گرفتن نیست',
    shot_saved: 'فریم به‌صورت PNG ذخیره شد', shot_failed: 'اسکرین‌شات ناموفق بود',
    // pod menus
    pm_chat_head: 'تنظیمات پاد گفتگو', pm_att_head: 'تنظیمات پاد حاضران', pm_board_head: 'تنظیمات وایت‌برد',
    pm_text_size: 'اندازه‌ی متن', pm_line_spacing: 'فاصله‌ی خطوط', pm_row_spacing: 'فاصله‌ی ردیف‌ها',
    pm_tight: 'فشرده', pm_normal: 'معمولی', pm_roomy: 'جادار',
    pm_sender_colors: 'رنگ فرستنده‌ها', pm_msg_times: 'زمان پیام‌ها',
    pm_part_icons: 'آیکن حاضران', pm_count_title: 'شمارش در عنوان',
    pm_board_theme: 'تم وایت‌برد', pm_light: 'روشن', pm_dark: 'تیره',
    pm_light_tip: 'وایت‌برد اصلی با خط تیره', pm_dark_tip: 'وایت‌برد تیره با خط سفید',
    pm_board_note: 'وایت‌برد تیره یعنی خط‌های سفید روی سطح تیره.\nهمین چیزی که می‌بینی و اسکرین‌شات‌ها هم همین‌طور می‌شوند؛ MP4 رندرشده وایت‌برد اصلی را نگه می‌دارد.',
    pm_native_note: 'طبق پیش‌فرض تم اتاق', pm_saved_note: 'در همین مرورگر ذخیره می‌شود', pm_reset: 'بازنشانی',
    // durations
    dur_lt1m: 'کمتر از ۱ دقیقه', dur_min: '{n} دقیقه', dur_hr_min: '{h} ساعت و {m} دقیقه',
    // export center
    exp_format: 'قالب', exp_range: 'بازه', exp_options: 'گزینه‌ها', exp_command: 'دستور معادل',
    exp_full: 'کل جلسه', exp_share: 'همین پخش', exp_custom: 'دلخواه',
    exp_use_playhead: 'زمانِ فعلی', exp_fps_unit: 'فریم/ثانیه', exp_frame_rate: 'نرخ فریم',
    exp_quality: 'کیفیت', exp_room_look: 'نمای اتاق',
    exp_m_watched: 'همان‌طور که تماشا می‌کنی', exp_m_faithful: 'وفادار (اتاق اصلی)', exp_m_studio: 'استودیو (تیره)',
    exp_duration: 'مدت', exp_est_size: 'حجم تقریبی', exp_output: 'خروجی', exp_engine: 'موتور',
    exp_q_high: 'بالا · CRF ۱۹', exp_q_balanced: 'متعادل · پیش‌فرض', exp_q_fast: 'سریع · فایل کوچک‌تر',
    engine_server: 'سرور محلی', engine_cli: 'خط فرمان پروژه',
    hint_server: 'روی سرور connect2mp4 همین‌جا اجرا می‌شود — بدون ترمینال',
    hint_server_nocap: 'سرور node/playwright برای ضبط ویدئو ندارد — قالب‌های صوتی کار می‌کنند یا دستور را کپی کن',
    hint_browser: 'صفحه‌ی مرورگر نمی‌تواند FFmpeg را اجرا کند — دستور را در پوشه‌ی پروژه اجرا کن',
    btn_cancel: 'لغو', btn_download: 'دانلود', btn_export_again: 'خروجی دوباره',
    btn_start_export: 'شروع خروجی', btn_copy_cmd: 'کپی دستور',
    note_bad_range: 'زمان‌ها را MM:SS یا HH:MM:SS بنویس — پایان باید بعد از شروع باشد',
    note_share_fallback: 'در زمان فعلی پخشی نیست — کل جلسه گرفته می‌شود',
    note_gif_cap: 'GIF سقف ۶۰ ثانیه دارد — بازه‌ی کوتاه‌تری انتخاب کن',
    note_rendering: 'رندر {a} → {b}', note_full: 'کل جلسه · {d}',
    toast_cmd_copied: 'دستور خروجی کپی شد', prompt_copy_cmd: 'کپی دستور خروجی:',
    toast_script_saved: 'export_session.{k} ذخیره شد',
    toast_fix_range: 'اول بازه‌ی دلخواه را درست کن',
    toast_gif_cap: 'بریده‌های GIF سقف ۶۰ ثانیه دارند',
    toast_export_nostart: 'خروجی شروع نشد', toast_export_started: 'خروجی شروع شد',
    toast_export_req_fail: 'درخواست خروجی ناموفق بود', toast_canceling: 'در حال لغو خروجی…',
    toast_export_ready: 'خروجی آماده است — {s}', toast_export_failed: 'خروجی ناموفق: {e}',
    toast_export_cancelled: 'خروجی لغو شد', toast_load_first: 'اول یک جلسه بارگذاری کن',
    prog_done: 'تمام شد', prog_failed: 'ناموفق', prog_cancelled: 'لغو شد',
    fmt_badge_rec: 'پیشنهادی',
    load_fail: 'بارگذاری {u} ممکن نشد', pause: 'توقف', joined: 'پیوست',
  },
  en: {
    btn_library: 'Library', tip_library: 'Back to the course library',
    tip_index: 'Index drawer (C)', search: 'Search', tip_search: 'Search everything (Ctrl+K)',
    tip_stats: 'Session stats (D)', tip_scale: 'Fit to window vs 1:1 pixels',
    tip_source: 'Load scene.json / assets.json from a URL', tip_theme: 'Room theme (R)',
    tip_board: 'Dark whiteboard (B)', tip_export: 'Export session (E)',
    tip_lang: 'فارسی', tip_help: 'Keyboard shortcuts (?)', tip_fullscreen: 'Fullscreen (F)',
    splash_loading: 'Loading session', splash_parsing: 'parsing scene.json…',
    hint_play: 'play', hint_shortcuts: 'shortcuts',
    ap_click: 'Click to start playback with audio', ap_or: 'or press',
    resume_from: 'Continue from', resume_yes: 'Resume', dismiss: 'Dismiss', q_mark: '?',
    nep_kicker: 'Next episode', play: 'Play',
    stats_aria: 'Session statistics', stats_title: 'Session stats',
    tab_shares: 'Shares', tab_slides: 'Slides', tab_chat: 'Chat', tab_people: 'People',
    ph_filter: 'Filter…  ( / )',
    source: 'Source', ph_scene: 'scene.json URL', ph_assets: 'assets.json URL (optional)', load: 'Load',
    tl_aria: 'Session timeline',
    tip_back10: 'Back 10s (J / Shift+←)', tip_playpause: 'Play / Pause (Space)',
    tip_fwd10: 'Forward 10s (L / Shift+→)', tip_nowplaying: 'Jump to the start of this share',
    tip_ep_prev: 'Previous episode (Shift+P)', tip_ep_next: 'Next episode (Shift+N)',
    tip_mute: 'Mute / Unmute (M)', tip_volume: 'Volume (↑/↓)', tip_speed: 'Playback speed ([ / ])',
    tip_copylink: 'Copy link at current time', tip_screenshot: 'Save frame as PNG (S)',
    tip_cinema: 'Cinema mode (T)', tip_hideui: 'Hide interface (H)',
    tip_showui: 'Show interface (H)',
    export_session: 'Export session', tip_close: 'Close (esc)',
    ph_palette: 'Jump to shares, slides, chat, people…',
    pal_nav: 'navigate', pal_jump: 'jump', pal_close: 'close',
    pal_empty: 'No matches — try a share name, page, person or chat text.',
    pal_export: 'Export session as video…', pal_export_sub: 'MP4 · MKV · FLV · WebM · audio',
    pal_hideui: 'Hide interface — clean view', pal_board: 'Dark whiteboard — white strokes',
    sc_title: 'Keyboard shortcuts', sc_playback: 'Playback', sc_interface: 'Interface',
    sc_play: 'Play / pause', sc_seek5: 'Seek ∓5s', sc_seek10: 'Seek ∓10s', sc_step1: 'Step ∓1s',
    sc_pct: 'Jump to 0–90%', sc_speed: 'Slower / faster', sc_next_ep: 'Next episode (course)', sc_prev_ep: 'Previous episode (course)',
    sc_search: 'Search everything', sc_drawer: 'Index drawer', sc_cinema: 'Cinema mode',
    sc_hide: 'Hide interface (clean view)', sc_theme: 'Room theme · studio / faithful',
    sc_board: 'Dark whiteboard · white strokes', sc_gear: 'Pod title gear',
    sc_gear_sub: 'Chat / attendees / board settings', sc_export: 'Export session (MP4/MKV/FLV…)',
    sc_shot: 'Save frame as PNG', sc_stats: 'Session stats', sc_full: 'Fullscreen',
    sc_mute: 'Mute', sc_vol: 'Volume ±10%', sc_filter: 'Filter drawer', sc_this: 'This panel',
    pod_settings: 'Pod settings', ui_restore: 'Show interface',
    share_screen: 'Screen Share', share_wb: 'Whiteboard', share_doc: 'Document',
    document_word: 'Document', page_word: 'Page', page_turn: 'Slide / Page turn', page_short: 'p',
    kind_screen: 'Screen', kind_board: 'Board', kind_doc: 'Doc', kind_share: 'Share',
    no_shares: 'No shares in this session.<br>The index lists what was actually shared.',
    no_page_turns: 'No page turns recorded in this session.', no_slides_match: 'No slides match.',
    no_chats: 'No chat messages in this session.', no_chats_match: 'No chat messages match.',
    no_people: 'No participants recorded.', no_people_match: 'No participants match.',
    nothing_matches: 'Nothing matches.', no_raster: 'no raster',
    from_time: 'from', in_room: 'in', out_room: 'out',
    no_camera: 'No camera active', nothing_shared: 'Nothing shared',
    doc_unavailable: '(document data unavailable)', pod_generic: 'Pod',
    st_clock: 'clock', st_duration: 'duration', st_speed: 'speed', st_state: 'state', st_scale: 'scale',
    st_mode: 'mode', st_board: 'board', st_pods: 'pods visible', st_share: 'share', st_page: 'page',
    st_audio: 'audio els', st_chat: 'chat msgs', st_people: 'people in', st_events: 'scene events',
    v_scrubbing: 'scrubbing', v_playing: 'playing', v_paused: 'paused',
    v_fit: 'fit', v_one2one: '1:1', v_dark: 'dark', v_light: 'light',
    last_ep: 'This is the last episode', first_ep: 'This is the first episode',
    course_complete: 'Course complete — well done!', episode_word: 'Episode',
    ep_prev_tip: 'Previous: {t} (Shift+P)', ep_next_tip: 'Next: {t} (Shift+N)',
    splash_cant_load: "Couldn't load session", retry: 'Retry',
    splash_open: 'Open a session', splash_paste: 'paste a scene.json URL below to begin',
    fit: 'Fit',
    theme_studio: 'Studio', theme_faithful: 'Faithful (original AC look)',
    room_toast: 'Room theme: {n} - switch (R)', room_toast_short: 'Room theme: {n}',
    wb_dark: 'Whiteboard: dark · white strokes', wb_light: 'Whiteboard: light · original',
    wb_dark_tip: 'Whiteboard: dark · white strokes (B)', wb_light_tip: 'Whiteboard: light · original (B)',
    ui_hidden: 'Interface hidden — press H to bring it back',
    pod_reset: 'Pod settings reset', pod_no_settings: 'No settings for this pod',
    copy_link_toast: 'Link copied (with timestamp)', copy_link_prompt: 'Copy link:',
    shot_capturing: 'Capturing frame…', shot_nothing: 'Nothing to capture yet',
    shot_saved: 'Frame saved as PNG', shot_failed: 'Screenshot failed',
    pm_chat_head: 'Chat pod settings', pm_att_head: 'Attendees pod settings', pm_board_head: 'Whiteboard settings',
    pm_text_size: 'Text size', pm_line_spacing: 'Line spacing', pm_row_spacing: 'Row spacing',
    pm_tight: 'Tight', pm_normal: 'Normal', pm_roomy: 'Roomy',
    pm_sender_colors: 'Sender colors', pm_msg_times: 'Message times',
    pm_part_icons: 'Participant icons', pm_count_title: 'Count in title',
    pm_board_theme: 'Board theme', pm_light: 'Light', pm_dark: 'Dark',
    pm_light_tip: 'Original white board, dark strokes', pm_dark_tip: 'Dark board, white strokes',
    pm_board_note: 'Dark board shows white strokes on a dark surface.\nWhat you see and frame screenshots follow this; rendered MP4s keep the original board.',
    pm_native_note: 'following the room theme default', pm_saved_note: 'Saved to this browser', pm_reset: 'Reset',
    dur_lt1m: '<1m', dur_min: '{n}m', dur_hr_min: '{h}h {m}m',
    exp_format: 'Format', exp_range: 'Range', exp_options: 'Options', exp_command: 'Equivalent command',
    exp_full: 'Full session', exp_share: 'This share', exp_custom: 'Custom',
    exp_use_playhead: 'Use playhead', exp_fps_unit: 'fps', exp_frame_rate: 'Frame rate',
    exp_quality: 'Quality', exp_room_look: 'Room look',
    exp_m_watched: 'As watched', exp_m_faithful: 'Faithful (original AC)', exp_m_studio: 'Studio (dark)',
    exp_duration: 'Duration', exp_est_size: 'Est. size', exp_output: 'Output', exp_engine: 'Engine',
    exp_q_high: 'High · CRF 19', exp_q_balanced: 'Balanced · default', exp_q_fast: 'Fast · smaller file',
    engine_server: 'local server', engine_cli: 'project CLI',
    hint_server: 'runs locally on your connect2mp4 server - no terminal needed',
    hint_server_nocap: 'server lacks node/playwright for video capture - audio formats still work, or copy the command',
    hint_browser: 'a browser page cannot run FFmpeg - copy the command into the project folder',
    btn_cancel: 'Cancel', btn_download: 'Download', btn_export_again: 'Export again',
    btn_start_export: 'Start export', btn_copy_cmd: 'Copy command',
    note_bad_range: 'enter times as MM:SS or HH:MM:SS - end must be after start',
    note_share_fallback: 'no share segment at the playhead - using the full session',
    note_gif_cap: 'GIF is capped at 60 s - pick a shorter range',
    note_rendering: 'rendering {a} → {b}', note_full: 'full session · {d}',
    toast_cmd_copied: 'Export command copied', prompt_copy_cmd: 'Copy the export command:',
    toast_script_saved: 'Saved export_session.{k}',
    toast_fix_range: 'Fix the custom range first',
    toast_gif_cap: 'GIF clips are capped at 60 seconds',
    toast_export_nostart: 'Export could not start', toast_export_started: 'Export started',
    toast_export_req_fail: 'Export request failed', toast_canceling: 'Cancelling export…',
    toast_export_ready: 'Export ready — {s}', toast_export_failed: 'Export failed: {e}',
    toast_export_cancelled: 'Export cancelled', toast_load_first: 'Load a session first',
    prog_done: 'done', prog_failed: 'failed', prog_cancelled: 'cancelled',
    fmt_badge_rec: 'rec',
    load_fail: 'Failed to load {u}', pause: 'Pause', joined: 'joined',
  },
};

let _lang = 'fa';
try {
  const stored = localStorage.getItem(LANG_KEY);
  if (stored === 'fa' || stored === 'en') _lang = stored;
} catch (_) { /* private mode */ }

function t(key, map) {
  const dict = I18N[_lang] || I18N.fa;
  let s = dict[key] != null ? dict[key] : (I18N.fa[key] != null ? I18N.fa[key] : key);
  if (map) for (const [k, v] of Object.entries(map)) s = s.split('{' + k + '}').join(String(v));
  return s;
}
// Persian digits for the fa experience, Latin for en (machine strings never
// touch this - filenames and time parsers keep fmtHms/h() pure Latin).
function num(x) {
  const s = String(x);
  return _lang === 'fa' ? s.replace(/\d/g, (d) => FA_DIGITS[+d]) : s;
}
// display time = machine time + localized digits
function fmtT(ms, clock) { return num(fmtHms(ms, clock)); }
function themeLabel(name) { return t(name === 'faithful' ? 'theme_faithful' : 'theme_studio'); }
function kindLabel(kind) {
  return kind === 'screen' ? t('kind_screen') : kind === 'wb' ? t('kind_board')
    : kind === 'document' ? t('kind_doc') : t('kind_share');
}
function shareKindLabel(shareType) {
  return shareType === 'screen' ? t('share_screen') : (shareType === 'wb' ? t('share_wb') : t('share_doc'));
}
function setLang(l, { save = true } = {}) {
  _lang = (l === 'en') ? 'en' : 'fa';
  if (save) { try { localStorage.setItem(LANG_KEY, _lang); } catch (_) { /* private mode */ } }
  applyLang();
}
function applyLang() {
  const html = document.documentElement;
  html.lang = _lang;
  html.dir = _lang === 'fa' ? 'rtl' : 'ltr';
  html.classList.toggle('lang-fa', _lang === 'fa');
  html.classList.toggle('lang-en', _lang === 'en');
  document.querySelectorAll('[data-i18n]').forEach((el) => { el.textContent = t(el.dataset.i18n); });
  document.querySelectorAll('[data-i18n-ph]').forEach((el) => { el.placeholder = t(el.dataset.i18nPh); });
  document.querySelectorAll('[data-i18n-title]').forEach((el) => { el.title = t(el.dataset.i18nTitle); });
  document.querySelectorAll('[data-i18n-aria]').forEach((el) => { el.setAttribute('aria-label', t(el.dataset.i18nAria)); });
  const langBtn = document.getElementById('lang-btn');
  if (langBtn) langBtn.textContent = _lang === 'fa' ? 'EN' : 'فا';
  // dynamic surfaces (all guarded - safe before/without the viewer chrome)
  const u = state.ui || {};
  if (u.ready) {
    if (u.scaleBtn) u.scaleBtn.textContent = state.scaleFit ? t('fit') : '1:1';
    updateBoardBtn();
    if (u.themeBtn) u.themeBtn.title = t('room_toast', { n: themeLabel(state.roomTheme) });
    renderDrawer();
    if (state.statsOpen) renderStats(state.currentMs);
    if (state.exportOpen) { exportDomReady = false; ensureExportDom(); refreshExportUI(); }
    refreshPodMenu();
    renderSpeedOptions();
    updateCourseNav();
  }
}
// speed select option labels carry localized digits
function renderSpeedOptions() {
  const sel = document.getElementById('speed-select');
  if (!sel) return;
  const cur = sel.value;
  const custom = [...sel.options].filter(o => !SPEED_STEPS.includes(Number(o.value))).map(o => o.value);
  sel.innerHTML = SPEED_STEPS.map(v =>
    `<option value="${v}"${Number(cur) === v ? ' selected' : ''}>${num(v)}×</option>`).join('');
  for (const v of custom) {
    if ([...sel.options].some(o => o.value === v)) continue;
    const opt = document.createElement('option');
    opt.value = v;
    opt.textContent = `${num(v)}×`;
    sel.appendChild(opt);
  }
  sel.value = cur;
}

const state = {
  captureMode: false,
  roomTheme: 'studio',   // active session-room stylesheet (modes/<name>.css)
  scene: null,
  assets: null,
  durationMs: 0,
  currentMs: 0,
  playing: false,
  playbackRate: 1.0,
  volume: 1.0,
  muted: false,
  scaleFit: true,
  drawerTab: 'chapters',
  drawerFilter: '',
  sceneBaseUrl: null,
  assetsBaseUrl: null,
  podEls: {},       // podKey -> { root, titleEl, bodyEl }
  audioEntries: [], // [{ id, fileUrl, startMs, endMs, publisher, el }]
  chapters: [],     // [{ t, kind, title, subtitle }]
  chatItems: [],    // [{ t, name, text }]
  segments: [],     // [{ t0, t1, label, kind, ctID }] - continuous share periods (timeline + Shares tab)
  slideIndex: [],   // [{ t, ctID, docLabel, page, thumb }] - every page turn w/ raster thumbnail
  peopleIndex: [],  // [{ key, name, joinT, leftT }] - join/leave ledger (People tab)
  ui: {},           // cached viewer-chrome element refs (setupViewerUI)
  scrubbing: false,
  scrubTargetMs: null,
  scrubInFlight: false,
  paletteOpen: false,
  statsOpen: false,
  exportOpen: false,
  cinema: false,
  autohideTimer: null,
  currentSegIdx: -1,
  chatFollow: true,
  anchorWallMs: 0,
  anchorSessionMs: 0,
  rafId: null,
  tickBusy: false,
  prefs: null,      // v11 session/pod preferences (viewer mode only; null in capture)
  podMenuOpen: false,
  podMenuKey: null,
  course: null,     // v12 course pack context (boot-injected; null in plain play mode)
};

function $(sel) { return document.querySelector(sel); }

function escapeHtml(s) {
  return String(s || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

function fmtHms(ms, withMillis = false) {
  const clamped = Math.max(0, Number(ms) || 0);
  const s = clamped / 1000;
  const h = String(Math.floor(s / 3600)).padStart(2, '0');
  const m = String(Math.floor((s % 3600) / 60)).padStart(2, '0');
  if (withMillis) {
    const sec = (s % 60).toFixed(3).padStart(6, '0');
    return `${h}:${m}:${sec}`;
  }
  const sec = String(Math.floor(s % 60)).padStart(2, '0');
  return h === '00' ? `${m}:${sec}` : `${h}:${m}:${sec}`;
}

function resolveAssetPath(relPath) {
  if (!relPath || !state.assetsBaseUrl) return null;
  const clean = String(relPath).replace(/\\/g, '/');
  return new URL(clean, state.assetsBaseUrl).toString();
}

// ---------------------------------------------------------------- audio manager (viewer mode only)

function resetAudioPool() {
  for (const item of state.audioEntries) {
    if (item.el) {
      item.el.pause();
      item.el.removeAttribute('src');
      item.el.load();
      item.el.remove();
      item.el = null;
    }
  }
  state.audioEntries = [];
}

function buildAudioIndex() {
  resetAudioPool();
  if (state.captureMode || !state.scene || !state.assets) return;

  for (const kind of ['audio', 'video']) {
    const sceneTracks = state.scene.tracks[kind] || [];
    for (const sTrack of sceneTracks) {
      const aTrack = findTrackByStreamId(kind, sTrack.streamId);
      if (!aTrack) continue;
      for (let i = 0; i < sTrack.segments.length; i++) {
        const sSeg = sTrack.segments[i];
        const aSeg = aTrack.segments[i];
        if (!aSeg || !aSeg.ok || !aSeg.file || sSeg.start_ms === null) continue;
        if (kind === 'video' && sSeg.has_audio === false && aSeg.has_audio === false) continue;
        const endMs = sSeg.end_ms !== null && sSeg.end_ms !== undefined
          ? sSeg.end_ms
          : state.durationMs;
        state.audioEntries.push({
          id: `${sTrack.id}_seg${i}`,
          fileUrl: resolveAssetPath(aSeg.file),
          startMs: sSeg.start_ms,
          endMs,
          publisher: sTrack.publisherName || sTrack.streamId || 'Audio',
          el: null,
        });
      }
    }
  }
}

function ensureAudioEl(entry) {
  if (entry.el) return entry.el;
  const el = document.createElement('audio');
  el.preload = 'auto';
  el.src = entry.fileUrl;
  el.preservesPitch = true;
  el.volume = state.volume;
  el.muted = state.muted;
  el.playbackRate = state.playbackRate;
  const pool = $('#audio-pool');
  if (pool) pool.appendChild(el);
  entry.el = el;
  return el;
}

function pauseAllAudio() {
  for (const entry of state.audioEntries) {
    if (entry.el && !entry.el.paused) entry.el.pause();
  }
  for (const pod of Object.values(state.podEls)) {
    const v = pod.bodyEl.querySelector('video');
    if (v && !v.paused) v.pause();
  }
}

function syncAudioAt(tMs, isPlaying) {
  if (state.captureMode) return [];
  const activeSpeakers = [];
  let blockedAutoplay = false;

  for (const entry of state.audioEntries) {
    const inActiveWindow = tMs >= entry.startMs && tMs < entry.endMs;
    const nearWindow = tMs >= entry.startMs - 5000 && tMs < entry.endMs + 1000;

    if (!nearWindow) {
      if (entry.el) {
        entry.el.pause();
        entry.el.removeAttribute('src');
        entry.el.load();
        entry.el.remove();
        entry.el = null;
      }
      continue;
    }

    const el = ensureAudioEl(entry);
    el.volume = state.volume;
    el.muted = state.muted;
    if (el.playbackRate !== state.playbackRate) el.playbackRate = state.playbackRate;

    if (inActiveWindow) {
      activeSpeakers.push(entry.publisher);
      const targetSec = Math.max(0, (tMs - entry.startMs) / 1000);
      if (isPlaying) {
        if (el.readyState >= 1 && Math.abs(el.currentTime - targetSec) > 0.28) {
          try { el.currentTime = targetSec; } catch (_) { /* metadata still loading */ }
        }
        if (el.paused) {
          el.play().catch(err => {
            if (err && err.name === 'NotAllowedError' && state.playing) {
              blockedAutoplay = true;
              stopLivePlayback();
              const prompt = $('#autoplay-prompt');
              if (prompt) prompt.classList.remove('hidden');
            }
          });
        }
      } else {
        if (!el.paused) el.pause();
        if (el.readyState >= 1 && Math.abs(el.currentTime - targetSec) > 0.05) {
          try { el.currentTime = targetSec; } catch (_) { /* ignore */ }
        }
      }
    } else if (!el.paused) {
      el.pause();
    }
  }

  if (blockedAutoplay) pauseAllAudio();
  return Array.from(new Set(activeSpeakers));
}

// ---------------------------------------------------------------- index / chapters builder

function buildSessionIndex() {
  state.chapters = [];
  state.chatItems = [];
  if (!state.scene) return;

  for (const ev of state.scene.events) {
    if (ev.type === 'share_start') {
      const kindLabel = shareKindLabel(ev.shareType);
      state.chapters.push({
        t: ev.t,
        kind: ev.shareType || 'share',
        title: ev.label || `${kindLabel} (${ev.ctID})`,
        subtitle: ev.sharerName ? `${kindLabel} · ${ev.sharerName}` : kindLabel,
      });
      const doc = state.scene.documents[String(ev.ctID)];
      if (doc && Array.isArray(doc.page_changes)) {
        for (const pc of doc.page_changes) {
          if (pc.t >= ev.t) {
            state.chapters.push({
              t: pc.t,
              kind: 'page',
              title: `${doc.label || t('document_word')} — ${t('page_word')} ${num(pc.page + 1)}`,
              subtitle: t('page_turn'),
            });
          }
        }
      }
    } else if (ev.type === 'chat_message') {
      state.chatItems.push({ t: ev.t, name: ev.name || 'Attendee', text: ev.text || '' });
    }
  }

  state.chapters.sort((a, b) => a.t - b.t);
}

// ---------------------------------------------------------------- loading

// fetch() first (all HTTP flows - play server, capture, pack launcher server);
// falls back to a <script> JSONP twin (scene.json -> scene.js) because file://
// origins block fetch entirely. Course-pack sessions ship those .js twins.
function jsonpLoad(jsonUrl, key) {
  const jsUrl = String(jsonUrl).replace(/\.json(?=$|\?)/, '.js');
  if (jsUrl === String(jsonUrl)) return Promise.reject(new Error(t('load_fail', { u: jsonUrl })));
  return new Promise((resolve, reject) => {
    const s = document.createElement('script');
    const fail = () => { s.remove(); reject(new Error(t('load_fail', { u: jsonUrl }))); };
    s.src = jsUrl;
    s.onload = () => {
      try {
        const payload = (window.C2MP4_DATA || {})[key];
        if (payload) resolve(payload); else fail();
      } catch (e) { fail(); }
    };
    s.onerror = fail;
    document.head.appendChild(s);
  });
}

async function loadJsonFlexible(jsonUrl, key) {
  try {
    const r = await fetch(jsonUrl);
    if (r.ok) return await r.json();
  } catch (_) { /* file:// or offline - JSONP twin below */ }
  return jsonpLoad(jsonUrl, key);
}

async function loadScene(sceneUrl, assetsUrl) {
  stopLivePlayback();
  resetAudioPool();

  const [scene, assets] = await Promise.all([
    loadJsonFlexible(sceneUrl, 'scene'),
    assetsUrl ? loadJsonFlexible(assetsUrl, 'assets').catch(() => null) : Promise.resolve(null),
  ]);

  state.scene = scene;
  state.assets = assets;
  _annCtidCache.clear();
  _annContentCache.clear();
  _annPodCache.clear();
  _annPageFallbackCache.clear();
  state.durationMs = scene.meta && scene.meta.duration_sec ? scene.meta.duration_sec * 1000 : 0;
  state.currentMs = 0;
  state.sceneBaseUrl = new URL(sceneUrl, window.location.href);
  state.assetsBaseUrl = assetsUrl ? new URL(assetsUrl, window.location.href) : null;
  state.podEls = {};

  $('#stage').innerHTML = '';
  $('#stage').dataset.state = 'loaded';

  if (!state.captureMode) {
    buildAudioIndex();
    buildSessionIndex();
    updateStageScale();
    renderTimelineMarkers();
    renderDrawer();
  }
  return state.durationMs;
}

// ---------------------------------------------------------------- room / pod geometry

function computeRoomScale() {
  const stageEl = $('#stage');
  const rect = stageEl.getBoundingClientRect();
  // Use un-transformed layout pixels (`clientWidth`/`clientHeight`) so CSS
  // `transform: scale(...)` in viewer-mode never double-scales pod coordinates.
  const logicalW = stageEl.clientWidth || rect.width;
  const logicalH = stageEl.clientHeight || rect.height;
  const room = state.scene.room.size;
  return { sx: logicalW / room.w, sy: logicalH / room.h };
}

function updateStageScale() {
  if (state.captureMode) return;
  const viewport = $('#stage-viewport');
  const scaler = $('#stage-scaler');
  const stage = $('#stage');
  if (!viewport || !scaler || !stage) return;

  const natW = stage.offsetWidth || 1280;
  const natH = stage.offsetHeight || 906;
  const pad = 16;
  const availW = Math.max(200, viewport.clientWidth - pad);
  const availH = Math.max(160, viewport.clientHeight - pad);

  const scale = state.scaleFit ? Math.min(availW / natW, availH / natH) : 1;
  stage.style.transform = `scale(${scale})`;
  scaler.style.width = `${Math.round(natW * scale)}px`;
  scaler.style.height = `${Math.round(natH * scale)}px`;
}

function computePodGeometry(podKey, tMs) {
  const patches = (state.scene.room.geometry[podKey] || []);
  const g = { x: 0, y: 0, w: 0, h: 0, depth: 0 };
  for (const p of patches) {
    if (p.t > tMs) break;
    for (const f of ['x', 'y', 'w', 'h', 'depth']) {
      if (p[f] !== undefined && p[f] !== null) g[f] = p[f];
    }
  }
  return g;
}

function isPodVisible(podKey, tMs) {
  const intervals = state.scene.room.visibility[podKey];
  if (!intervals) return false;
  return intervals.some(iv => iv.start_ms <= tMs && (iv.end_ms === null || tMs < iv.end_ms));
}

function computePodTitle(podKey, tMs) {
  let name = state.scene.pods[podKey].podName;
  for (const ev of state.scene.events) {
    if (ev.t > tMs) break;
    if (ev.type === 'pod_podRenamed' && ev.podKey === podKey) name = ev.value;
  }
  return name || state.scene.pods[podKey].podType || podKey;
}

function visiblePodKeysSorted(tMs) {
  const keys = Object.keys(state.scene.pods).filter(k => k !== '_unresolved_streams' && isPodVisible(k, tMs));
  return keys.sort((a, b) => computePodGeometry(a, tMs).depth - computePodGeometry(b, tMs).depth);
}

// ---------------------------------------------------------------- state computation (content)

function computeParticipants(tMs) {
  const joined = new Map();
  for (const ev of state.scene.events) {
    if (ev.t > tMs) break;
    if (ev.type === 'participant_join') {
      const person = state.scene.people[ev.personKey];
      joined.set(ev.personKey, (person && person.fullName) || ev.personKey);
    } else if (ev.type === 'participant_leave') {
      joined.delete(ev.personKey);
    }
  }
  return Array.from(joined.values());
}

function computeChat(tMs, limit = 40) {
  const msgs = state.scene.events.filter(e => e.type === 'chat_message' && e.t <= tMs);
  return msgs.slice(Math.max(0, msgs.length - limit));
}

function computeActiveShareForPod(podKey, tMs) {
  let active = null;
  for (const ev of state.scene.events) {
    if (ev.t > tMs) break;
    if (ev.type === 'share_start' && ev.podKey === podKey) active = ev;
    else if (ev.type === 'share_stop' && ev.podKey === podKey && active && active.ctID === ev.ctID) active = null;
  }
  return active;
}

function computeCurrentPage(doc, tMs) {
  let page = 0;
  for (const pc of (doc.page_changes || [])) {
    if (pc.t > tMs) break;
    page = pc.page;
  }
  return page;
}

// v6 BOARD-REPLAY KEY: shape ids round-trip differently across the archive
// (adds as AMF0 floats '4.0', deletes / re-broadcast states as '4'). The old
// project's last-event-wins board semantics key by the INTEGER id - without
// normalization a reconnect's full-state re-send doubles every stroke (the
// real archive: 1007 adds for 119 distinct shapes), and a delete can never
// match its own add ('16' vs '16.0').
function normShapeId(id) {
  const s = String(id);
  return (/^\d+\.0$/.test(s) ? s.slice(0, -2) : s);
}

function computeShapes(doc, page, tMs) {
  const pageData = doc.pages[String(page)];
  const shapes = new Map();
  let lastTs = -1;
  if (!pageData) return { shapes, lastTs };
  for (const s of pageData.shapes) {
    if (s.t > tMs) break;
    lastTs = s.t;
    if (s.action === 'delete') shapes.delete(normShapeId(s.shapeId));
    else if (s.shape && typeof s.shape === 'object') shapes.set(normShapeId(s.shapeId), s.shape);
  }
  return { shapes, lastTs };
}

// ---------------------------------------------------------------- old-project annotations
// The ANNOTATION data path: assets.json carries `annotations`, extracted by
// render/share_annotations.py with the OLD connect2mp4 project's exact logic
// (verbatim regex parsing of ftcontent*/mainstream, per-(document,page)
// shape-state attribution, the old Shape data model). The slide/page TIMELINE
// above (computeCurrentPage over documents[].page_changes) stays the new
// project's - only the strokes come from the old engine.
function annotationsForPod(podKey) {
  const a = state.assets && state.assets.annotations;
  if (!a || !a.byPod) return null;
  return a.byPod[podKey] || a.byPod._default || null;
}

// Pod-key resolution with a ctid-aware fallback: real archives can carry a
// pod whose key drifts between the share events and the manifest (reconnect
// re-grouping). When the exact key misses and there is no _default alias,
// exactly ONE manifest pod carrying this document's ctid is unambiguous -
// use it (same strokes, nothing invented).
const _annPodCache = new Map();
function annotationsForPodResolving(podKey, ctID) {
  const key = `${podKey}\u0000${String(ctID)}`;
  if (_annPodCache.has(key)) return _annPodCache.get(key);
  let ann = annotationsForPod(podKey);
  if (!ann) {
    const a = state.assets && state.assets.annotations;
    const want = String(ctID);
    const carriers = Object.keys((a && a.byPod) || {})
      .filter(k => k !== '_default' && ((a.byPod[k].pagesByCtid || {})[want]
        || (a.byPod[k].events || []).some(e => String(e.ctid) === want)));
    if (carriers.length === 1) {
      ann = a.byPod[carriers[0]];
      console.debug(`[annotations] pod ${podKey}: no manifest entry under this key - `
        + `using the single pod carrying ctid ${want}`);
    }
  }
  _annPodCache.set(key, ann);
  return ann;
}

// Distinct ctids carried by one pod's annotation events (cached per pod).
const _annCtidCache = new Map();
function annotationCtidSet(podKey) {
  if (_annCtidCache.has(podKey)) return _annCtidCache.get(podKey);
  const ann = annotationsForPod(podKey);
  const set = new Set();
  for (const ev of (ann && ann.events) || []) set.add(String(ev.ctid));
  _annCtidCache.set(podKey, set);
  return set;
}

// The archive's own ctID for the annotation events can round-trip in a
// different format than the scene's share event (AMF0 float '13.0' vs '13',
// or an XML-dump variant), which would leave every stroke unmatched. When
// the pod's events carry exactly ONE distinct ctid, match against it -
// same strokes, nothing invented (a multi-document pod keeps exact matching).
function resolveAnnotationCtid(podKey, ctID) {
  const want = String(ctID);
  const set = annotationCtidSet(podKey);
  if (set.has(want) || set.size !== 1) return want;
  return set.values().next().value;
}

// Resolved content spaces are memoized per (podKey, ctid): the fallback chain
// scans the pod's events and renderShareContent runs once per capture frame.
const _annContentCache = new Map();
function annotationContentFor(podKey, ctID) {
  const cacheKey = `${podKey}\u0000${String(ctID)}`;
  if (_annContentCache.has(cacheKey)) return _annContentCache.get(cacheKey);
  const resolved = _resolveAnnotationContent(podKey, ctID);
  _annContentCache.set(cacheKey, resolved);
  return resolved;
}

function _resolveAnnotationContent(podKey, ctID) {
  const a = state.assets && state.assets.annotations;
  const key = String(ctID);
  const hit = (a && a.content && a.content[key]) || null;
  if (hit && hit.contentW && hit.contentH) return hit;
  // Fallback chain so the old draw formula ALWAYS has a denominator: the
  // scene document's native sizes (setWBSo nativeWidth/Height as resolved by
  // the scene parser), then the least-wrong assumption - the content space
  // tightly bounds the strokes (points are 0..1 inside the shape boxes) -
  // and finally the old project's 960x720 default inside annotationSvgEl.
  const doc = state.scene.documents && state.scene.documents[key];
  if (doc && doc.nativeWidth && doc.nativeHeight) {
    return { contentW: doc.nativeWidth, contentH: doc.nativeHeight };
  }
  let mx = 0, my = 0;
  const ann = annotationsForPod(podKey);
  for (const ev of (ann && ann.events) || []) {
    if (String(ev.ctid) !== key || !ev.shape) continue;
    const b = Array.isArray(ev.shape.box) ? ev.shape.box : [];
    mx = Math.max(mx, (b[0] || 0) + (b[2] || 0));
    my = Math.max(my, (b[1] || 0) + (b[3] || 0));
  }
  if (mx > 0 && my > 0) return { contentW: mx, contentH: my };
  return hit;
}

// The old project's board replay: per (document, page) shape maps, add sets /
// delete removes, exactly the old _PodState semantics (erasers are deletes).
function computeAnnotationShapes(ann, ctID, page, tMs) {
  const shapes = new Map();
  let lastTs = -1;
  if (!ann) return { shapes, lastTs };
  const ctid = String(ctID);
  const pageN = Number(page);
  for (const ev of ann.events) {
    if (ev.t > tMs) break;
    if (String(ev.ctid) !== ctid || Number(ev.page) !== pageN) continue;
    lastTs = ev.t;
    if (ev.action === 'delete') shapes.delete(normShapeId(ev.shapeId));
    else if (ev.shape) shapes.set(normShapeId(ev.shapeId), ev.shape);
  }
  return { shapes, lastTs };
}

// Replay one specific page of the manifest with the same old board semantics
// (used by the page-ruler rescue below).
function computeAnnotationShapesForPage(ann, ctID, pageQ, tMs) {
  const shapes = new Map();
  let lastTs = -1;
  const ctid = String(ctID);
  const pageN = Number(pageQ);
  for (const ev of ann.events) {
    if (ev.t > tMs) break;
    if (String(ev.ctid) !== ctid || Number(ev.page) !== pageN) continue;
    lastTs = ev.t;
    if (ev.action === 'delete') shapes.delete(normShapeId(ev.shapeId));
    else if (ev.shape) shapes.set(normShapeId(ev.shapeId), ev.shape);
  }
  return { shapes, lastTs };
}

// PAGE-RULER DEAD-END RESCUE. The old project drew ONE board per pod: the
// pod's current document + the pod's current slide (from setWBSo
// currentPage IN THE SAME LOG as the shapes). The new player instead asks
// for the scene's displayed page - when the two page rulers disagree
// (PDF-overlay archives where the overlay's set_WB_So_N pages never line
// up with the page_changes the slide timeline uses), every stroke would
// fail the page match and the pod renders empty forever. When the
// document's strokes all live on EXACTLY ONE page, that failure is
// recoverable without inventing anything: a one-page board can never be
// shown on the wrong page, so draw it (the old project's observable
// behavior). Multi-page documents stay strict - showing another page's
// strokes would be wrong, so they log loudly instead.
const _annPageFallbackCache = new Map();
function singlePageBoardRescue(ann, ctID, displayedPage, tMs, doc, podKey) {
  const ctid = String(ctID);
  // manifest evidence first
  if (ann && Array.isArray(ann.events) && ann.events.length) {
    const cacheKey = `m:${podKey}:${ctid}`;
    if (!_annPageFallbackCache.has(cacheKey)) {
      const pages = new Set();
      for (const e of ann.events) {
        if (String(e.ctid) !== ctid) continue;
        if (e.action === 'delete') continue;
        pages.add(Number(e.page));
      }
      _annPageFallbackCache.set(cacheKey, pages);
    }
    const pages = _annPageFallbackCache.get(cacheKey);
    if (pages.size === 1) {
      const q = pages.values().next().value;
      if (Number(displayedPage) !== q) {
        const res = computeAnnotationShapesForPage(ann, ctid, q, tMs);
        if (res.shapes.size > 0) {
          console.debug(`[annotations] pod ${podKey}: page-ruler mismatch - displayed `
            + `page ${displayedPage} has no strokes but ctid ${ctid}'s strokes all `
            + `live on page ${q} (single-page board); drawing it (old pod-board semantics)`);
          return { shapes: res.shapes, lastTs: res.lastTs, source: 'manifest' };
        }
      }
    }
    // multi-page: strict (wrong-page strokes would be worse than none);
    // zero pages for this ctid: fall through to scene evidence below
    if (pages.size >= 1) return null;
  }
  // scene evidence (no manifest / manifest without this ctid)
  const pageData = (doc && doc.pages) || {};
  const cacheKey = `s:${podKey}:${ctid}`;
  if (!_annPageFallbackCache.has(cacheKey)) {
    const pages = new Set();
    for (const [k, pd] of Object.entries(pageData)) {
      if (((pd || {}).shapes || []).some(s => s.action !== 'delete')) pages.add(k);
    }
    _annPageFallbackCache.set(cacheKey, pages);
  }
  const pages = _annPageFallbackCache.get(cacheKey);
  if (pages.size === 1) {
    const q = pages.values().next().value;
    if (String(displayedPage) !== q) {
      const res = computeShapes(doc, q, tMs);
      if (res.shapes.size > 0) {
        console.debug(`[annotations] pod ${podKey}: page-ruler mismatch - displayed `
          + `page ${displayedPage} has no scene shapes but the document's shapes all `
          + `live on page ${q} (single-page board); drawing it`);
        return {
          shapes: new Map([...res.shapes].map(([id, s]) => [id, sceneShapeToOldDict(s)])),
          lastTs: res.lastTs,
          source: 'scene',
        };
      }
    }
  }
  return null;
}

// CLIP GUARD. A content space smaller than the strokes' own box extent maps
// them outside the viewBox where SVG silently clips them - the
// "annotations exist but never show" failure. Validate the resolved space
// against the shapes' boxes; when a shape would land fully outside, fall
// back to the least-wrong space (the boxes' own extent, which always fits
// by construction) instead of drawing nothing.
// identity=true validates against the 1:1 canvas mapping (document path:
// the viewBox IS the content space), identity=false against the 0..100
// contain-fit mapping (whiteboard path).
function contentSpaceClips(shapesMap, content, identity = false) {
  const cw = (content && content.contentW) || 960;
  const ch = (content && content.contentH) || 720;
  if (!cw || !ch) return false;
  if (identity) {
    const tolX = cw * 0.01, tolY = ch * 0.01;
    for (const shape of shapesMap.values()) {
      const box = Array.isArray(shape.box) ? shape.box : [0, 0, 0, 0];
      const x0 = box[0] || 0, y0 = box[1] || 0;
      const x1 = x0 + (box[2] || 0), y1 = y0 + (box[3] || 0);
      if (x1 < -tolX || y1 < -tolY || x0 > cw + tolX || y0 > ch + tolY) return true;
    }
    return false;
  }
  const s = Math.min(100 / cw, 100 / ch);
  const tx = (100 - cw * s) / 2, ty = (100 - ch * s) / 2;
  for (const shape of shapesMap.values()) {
    const box = Array.isArray(shape.box) ? shape.box : [0, 0, 0, 0];
    const x0 = tx + box[0] * s, y0 = ty + box[1] * s;
    const x1 = x0 + box[2] * s, y1 = y0 + box[3] * s;
    if (x1 < -1 || y1 < -1 || x0 > 101 || y0 > 101) return true;
  }
  return false;
}

function boxExtentContent(shapesMap) {
  let mx = 0, my = 0;
  for (const shape of shapesMap.values()) {
    const box = Array.isArray(shape.box) ? shape.box : [0, 0, 0, 0];
    mx = Math.max(mx, (box[0] || 0) + (box[2] || 0));
    my = Math.max(my, (box[1] || 0) + (box[3] || 0));
  }
  return mx > 0 && my > 0 ? { contentW: Math.ceil(mx), contentH: Math.ceil(my) } : null;
}

// VIEWPORT-ASPECT NET (v5). AC composites a PDF share's overlay on the PDF
// VIEWER's own canvas - the setPdfContentSo memento's 'AR' (1.33 = 4:3 in
// the field) - NOT on the setWBSo native canvas. A manifest extracted
// before v5 (or a natives-only fallback) can carry a 16:9 space like
// 1920x1080: every stroke then renders squeezed to ~0.83x and the page
// full-bleeds instead of floating width-fit/v-centered in the viewer
// canvas (field report: "the red circle must be around the x").
// When the scene's memento AR disagrees with the resolved space's aspect,
// re-derive the space AR-anchored from the strokes' own boxes - the page
// meet-fits the space and the strokes draw 1:1 in it, so they scale
// together and their relative geometry is preserved.
function docViewerAr(doc) {
  const ars = new Set();
  const collect = (d) => {
    for (const st of (d && d.pdf_state) || []) {
      const ar = parseFloat((st.memento || {}).AR);
      if (isFinite(ar) && ar > 0.2) ars.add(Math.round(ar * 1000) / 1000);
    }
  };
  collect(doc);
  if (!ars.size) {
    // Overlay whiteboards carry no pdf_state of their own; fall back to
    // the room's PDF viewer(s). Multiple distinct ARs are ambiguous - the
    // median is still the best single guess for a safety net.
    for (const d of Object.values((state.scene && state.scene.documents) || {})) collect(d);
  }
  if (!ars.size) return null;
  const sorted = [...ars].sort((a, b) => a - b);
  return sorted[Math.floor(sorted.length / 2)];
}

function computeCursor(podKey, tMs) {
  let found = null;
  for (const ev of state.scene.events) {
    if (ev.t > tMs) break;
    if (ev.type === 'cursor_move' && ev.podKey === podKey) found = ev;
  }
  return found;
}

function findTrackByStreamId(kind, streamId) {
  if (!state.assets) return null;
  return ((state.assets.tracks || {})[kind] || []).find(t => t.streamId === streamId) || null;
}

function findActiveSegment(sceneTrack, assetsTrack, tMs) {
  if (!sceneTrack || !assetsTrack) return null;
  for (let i = 0; i < sceneTrack.segments.length; i++) {
    const seg = sceneTrack.segments[i];
    if (seg.start_ms !== null && seg.start_ms <= tMs && (seg.end_ms === null || tMs < seg.end_ms)) {
      const resolved = assetsTrack.segments[i];
      if (resolved && resolved.ok) return { scene: seg, file: resolveAssetPath(resolved.file) };
    }
  }
  return null;
}

function findActiveVideoTrack(tMs) {
  for (const track of ((state.scene.tracks || {}).video) || []) {
    const assetsTrack = findTrackByStreamId('video', track.streamId);
    const seg = findActiveSegment(track, assetsTrack, tMs);
    if (seg) return { track, seg };
  }
  return null;
}

// ---------------------------------------------------------------- pod DOM management

function ensurePodEl(podKey) {
  if (state.podEls[podKey]) return state.podEls[podKey];
  const root = document.createElement('div');
  root.className = 'pod';
  root.dataset.podKey = podKey;
  const title = document.createElement('div');
  title.className = 'pod-title';
  title.dir = 'auto';
  // v11: the title text lives in its own span so a (viewer-only) gear button
  // can sit at the inline end of the title bar without being wiped by the
  // per-frame textContent writes below. Capture mode gets no gear at all -
  // the captured room stays byte-identical to v6-v10.
  const titleLabel = document.createElement('span');
  titleLabel.className = 'pod-title-label';
  title.appendChild(titleLabel);
  let gearBtn = null;
  if (!state.captureMode) {
    gearBtn = document.createElement('button');
    gearBtn.type = 'button';
    gearBtn.className = 'pod-gear chrome-ui';
    gearBtn.title = 'Pod settings';
    gearBtn.setAttribute('aria-label', 'Pod settings');
    gearBtn.innerHTML = iconSvg('sliders');
    gearBtn.addEventListener('click', e => {
      e.stopPropagation();
      togglePodMenu(podKey, gearBtn);
    });
    title.appendChild(gearBtn);
  }
  const body = document.createElement('div');
  body.className = 'pod-body';
  root.appendChild(title);
  root.appendChild(body);
  $('#stage').appendChild(root);
  const rec = { root, titleEl: title, titleLabel, gearBtn, bodyEl: body };
  state.podEls[podKey] = rec;
  return rec;
}

function removeStalePods(visibleKeys) {
  const keep = new Set(visibleKeys);
  for (const key of Object.keys(state.podEls)) {
    if (!keep.has(key)) {
      state.podEls[key].root.remove();
      delete state.podEls[key];
    }
  }
}

// ---------------------------------------------------------------- content renderers (per pod-body)

async function setVideoTo(el, fileUrl, localTimeSec, isLive = false) {
  if (!fileUrl) {
    el.pause();
    el.removeAttribute('src');
    delete el.dataset.src;
    el.style.display = 'none';
    return;
  }
  el.style.display = 'block';
  const clampedSec = Math.max(0, localTimeSec);

  if (el.dataset.src !== fileUrl) {
    el.dataset.src = fileUrl;
    el.src = fileUrl;
    await new Promise(resolve => {
      const onReady = () => { el.removeEventListener('loadedmetadata', onReady); resolve(); };
      el.addEventListener('error', onReady, { once: true });
      el.addEventListener('loadedmetadata', onReady);
      el.load();
    });
  }

  if (isLive) {
    if (el.playbackRate !== state.playbackRate) el.playbackRate = state.playbackRate;
    if (el.readyState >= 1 && Math.abs(el.currentTime - clampedSec) > 0.35) {
      try { el.currentTime = clampedSec; } catch (_) { /* ignore */ }
    }
    if (el.paused) el.play().catch(() => {});
    return;
  }

  if (!el.paused) el.pause();
  await new Promise(resolve => {
    if (Math.abs(el.currentTime - clampedSec) < 0.005 && el.readyState >= 2) {
      resolve();
      return;
    }
    const onSeeked = () => { el.removeEventListener('seeked', onSeeked); resolve(); };
    el.addEventListener('error', onSeeked, { once: true });
    el.addEventListener('seeked', onSeeked);
    el.currentTime = clampedSec;
  });
}

function colorToHex(c) {
  if (c === null || c === undefined) return '#000000';
  const n = Math.round(c) & 0xFFFFFF;
  return '#' + n.toString(16).padStart(6, '0');
}

// Scene-document shape dicts (doc.pages, parsed from the SAME ftcontent FLV
// script data by the new project's own parser) carry the AMF0 shape object
// verbatim: type/x/y/width/height/pts[{x,y}]/strokeCol/strokeWeight/alpha/
// htmlText. Convert it to the old project's Shape model so it can be drawn
// by the SAME old draw math as the annotation-manifest path - the original
// scene path mapped pts as 0..100 directly and produced the "junk lines".
function stripHtml(html) {
  const txt = String(html).replace(/<[^>]*>/g, '');
  if (!txt) return '';
  const ta = document.createElement('textarea');
  ta.innerHTML = txt;
  return ta.value;
}

function sceneShapeToOldDict(s) {
  const num = v => (typeof v === 'number' && isFinite(v)) ? v : 0;
  const pts = Array.isArray(s.pts)
    ? s.pts.map(p => (Array.isArray(p) ? [num(p[0]), num(p[1])] : [num(p && p.x), num(p && p.y)]))
    : [];
  return {
    kind: s.type || 'pencil',
    box: [num(s.x), num(s.y), num(s.width), num(s.height)],
    pts,
    color: s.strokeCol,
    weight: s.strokeWeight,
    alpha: s.alpha,
    text: typeof s.htmlText === 'string' ? stripHtml(s.htmlText) : (s.text || ''),
  };
}

// Content coordinate space for the scene-shape fallback, same chain as the
// extractor: the document's setWBSo nativeWidth/Height, else the shapes'
// own box extent (max over every page), else annotationSvgEl's 960x720.
function sceneContentFor(doc) {
  if (doc && doc.nativeWidth && doc.nativeHeight) {
    return { contentW: doc.nativeWidth, contentH: doc.nativeHeight };
  }
  let mx = 0, my = 0;
  for (const pageData of Object.values((doc && doc.pages) || {})) {
    for (const s of (pageData && pageData.shapes) || []) {
      const sh = s.shape || {};
      mx = Math.max(mx, (sh.x || 0) + (sh.width || 0));
      my = Math.max(my, (sh.y || 0) + (sh.height || 0));
    }
  }
  return mx > 0 && my > 0 ? { contentW: mx, contentH: my } : null;
}

// EXACT port of the old connect2mp4 project's draw_shapes() semantics (the
// renderer the user confirmed correct) into the pod's SVG viewBox:
//   - a shape's points are 0..1 inside the shape's own box; the box lives in
//     the document's contentW x contentH coordinate space (mainstream.xml
//     contentW/H, backfilled from setWBSo nativeWidth/Height)
//   - old mapping:  px = (bx + x*bw) * sx,  py = (by + y*bh) * sy
//     with sx = W/content_w.
//   - identity=false (WHITEBOARD path, the original behavior): the content
//     space contain-fits into the viewBox 0..100 (s = min(100/cw, 100/ch),
//     centered).
//   - identity=true (DOCUMENT path): the viewBox IS the content space - the
//     old project rendering on a canvas built at the content space's own
//     resolution (sx = sy = 1). The page <image> is laid out inside the SAME
//     canvas with the old SlideImages rule (thumbnail + center paste), so
//     strokes and page always share one coordinate system and can never
//     drift apart (the old-project model the user confirmed correct).
//   - stroke width: old lw_px = weight * sx  ==  weight * s in viewBox units
//   - rects/ellipses are OUTLINE-ONLY (the old renderer never fills them),
//   - a lone point is a filled dot of radius lw,
//   - text is drawn at pts[0] at the old size (canvas H/30, floored at 12
//     canvas px on the old 1280-wide canvas),
//   - alpha applies per shape; polylines get round caps/joins (old joint="curve").
function annotationSvgEl(shape, content, identity = false) {
  const cw = (content && content.contentW) || 960;
  const ch = (content && content.contentH) || 720;
  if (!cw || !ch) return null;
  const s = identity ? 1 : Math.min(100 / cw, 100 / ch);
  const tx = identity ? 0 : (100 - cw * s) / 2;
  const ty = identity ? 0 : (100 - ch * s) / 2;
  const box = Array.isArray(shape.box) ? shape.box : [0, 0, 0, 0];
  const pts = (shape.pts || []).map(p => [
    tx + (box[0] + p[0] * box[2]) * s,
    ty + (box[1] + p[1] * box[3]) * s,
  ]);
  if (!pts.length) return null;
  const NS = 'http://www.w3.org/2000/svg';
  const col = colorToHex(shape.color);
  const alpha = (shape.alpha !== undefined && shape.alpha !== null) ? shape.alpha : 1;
  const lw = Math.max(0.1, (shape.weight || 2) * s);
  const kind = String(shape.kind || 'pencil').toLowerCase();
  const xs = pts.map(p => p[0]), ys = pts.map(p => p[1]);
  const bx = Math.min(...xs), by = Math.min(...ys);
  const bw = Math.max(...xs) - bx, bh = Math.max(...ys) - by;
  if (kind === 'rect' || kind === 'rectangle' || kind === 'square') {
    const r = document.createElementNS(NS, 'rect');
    r.setAttribute('x', bx); r.setAttribute('y', by);
    r.setAttribute('width', bw); r.setAttribute('height', bh);
    r.setAttribute('fill', 'none'); r.setAttribute('stroke', col);
    r.setAttribute('stroke-width', lw); r.setAttribute('opacity', alpha);
    return r;
  }
  if (kind === 'ellipse' || kind === 'circle' || kind === 'oval') {
    const e = document.createElementNS(NS, 'ellipse');
    e.setAttribute('cx', bx + bw / 2); e.setAttribute('cy', by + bh / 2);
    e.setAttribute('rx', bw / 2); e.setAttribute('ry', bh / 2);
    e.setAttribute('fill', 'none'); e.setAttribute('stroke', col);
    e.setAttribute('stroke-width', lw); e.setAttribute('opacity', alpha);
    return e;
  }
  if (kind === 'text' || kind === 'textbox') {
    const fs = Math.max((12 / 1280) * cw * s, (ch * s) / 30);
    const t = document.createElementNS(NS, 'text');
    // old Pillow d.text() anchors at the TOP-LEFT of the text block; SVG's
    // default anchor is the BASELINE, so shift down by ~0.8em to match
    t.setAttribute('x', pts[0][0]); t.setAttribute('y', pts[0][1] + fs * 0.8);
    t.setAttribute('fill', col); t.setAttribute('opacity', alpha);
    t.setAttribute('font-size', fs);
    t.setAttribute('font-family', '"Vazirmatn", Helvetica, Arial, sans-serif');
    t.textContent = shape.text || '';
    return t;
  }
  if (pts.length === 1) {
    const c = document.createElementNS(NS, 'circle');
    c.setAttribute('cx', pts[0][0]); c.setAttribute('cy', pts[0][1]);
    c.setAttribute('r', lw); c.setAttribute('fill', col); c.setAttribute('opacity', alpha);
    return c;
  }
  const pl = document.createElementNS(NS, 'polyline');
  pl.setAttribute('points', pts.map(p => `${p[0]},${p[1]}`).join(' '));
  pl.setAttribute('fill', 'none'); pl.setAttribute('stroke', col);
  pl.setAttribute('stroke-width', lw);
  pl.setAttribute('stroke-linecap', 'round'); pl.setAttribute('stroke-linejoin', 'round');
  pl.setAttribute('opacity', alpha);
  return pl;
}

function assetBackgroundFor(doc, page) {
  if (!state.assets) return null;
  const docAssets = state.assets.documents[String(doc.ctID)];
  if (!docAssets) return null;
  const pageAsset = docAssets.pages[String(page)];
  return pageAsset ? resolveAssetPath(pageAsset.background) : null;
}

// v6: the page's own point size (assets.py reads it from pdfinfo) - the
// coordinate space a PDF overlay's whiteboard strokes are recorded in.
function assetPageNativeSize(doc, page) {
  if (!state.assets) return null;
  const docAssets = state.assets.documents[String(doc.ctID)];
  const pageAsset = docAssets && docAssets.pages && docAssets.pages[String(page)];
  const w = pageAsset && parseFloat(pageAsset.nativeW);
  const h = pageAsset && parseFloat(pageAsset.nativeH);
  return (w > 0 && h > 0) ? { w, h } : null;
}

// Natural size of an asset raster (page PNGs carry no manifest entry with
// their dimensions). Probed once per URL - the rasters are immutable per
// render - so the document path can lay the page out inside the annotation
// canvas with the old project's exact SlideImages rule (thumbnail + center).
const _imgSizeCache = new Map();
function probeImageSize(url) {
  if (_imgSizeCache.has(url)) return _imgSizeCache.get(url);
  const p = new Promise((resolve) => {
    const im = new Image();
    im.onload = () => resolve((im.naturalWidth > 0 && im.naturalHeight > 0)
      ? { w: im.naturalWidth, h: im.naturalHeight } : null);
    im.onerror = () => resolve(null);
    im.src = url;
  });
  _imgSizeCache.set(url, p);
  return p;
}

// Share-pod SVG palette, scoped by the svg's own room-<name> class. It lives
// INSIDE each svg (not in the mode stylesheets) because captureScreenshot
// serializes the svg standalone - a document stylesheet would be lost and
// the PNG would fall back to the faithful palette in studio mode. Each rule
// keeps the presentation-attribute palette as the no-CSS fallback.
const ROOM_SVG_STYLE = [
  '.room-faithful .ac-hatch-bg{fill:#a1a1a1}',
  '.room-faithful .ac-hatch-line{stroke:#8d8d8d}',
  '.room-faithful .ac-col-stop0{stop-color:#646464}',
  '.room-faithful .ac-col-stop1{stop-color:#3f3f3f}',
  '.room-studio .ac-hatch-bg{fill:#171c26}',
  '.room-studio .ac-hatch-line{stroke:#1e2531}',
  '.room-studio .ac-col-stop0{stop-color:#272f3d}',
  '.room-studio .ac-col-stop1{stop-color:#1a202b}',
].join('');

async function renderShareContent(podKey, bodyEl, tMs, isLive = false) {
  bodyEl.classList.add('pod-share-body');
  const shareEv = computeActiveShareForPod(podKey, tMs);
  if (!shareEv) {
    if (bodyEl.dataset.shareKey !== 'none') {
      bodyEl.innerHTML = `<div class="no-share-placeholder">${escapeHtml(t('nothing_shared'))}</div>`;
      bodyEl.dataset.shareKey = 'none';
      bodyEl.style.background = '';
    }
    return;
  }

  if (shareEv.shareType === 'screen') {
    bodyEl.style.background = '';
    if (bodyEl.dataset.shareKey !== 'screen' || !bodyEl.querySelector('video')) {
      bodyEl.innerHTML = '<video muted playsinline disablePictureInPicture disableRemotePlayback></video><div class="cursor-dot"></div>';
      bodyEl.dataset.shareKey = 'screen';
    }
    const videoEl = bodyEl.querySelector('video');
    const cursorEl = bodyEl.querySelector('.cursor-dot');
    const sceneTrack = ((state.scene.tracks || {}).screenshare || []).find(t => t.streamId === shareEv.label);
    const assetsTrack = findTrackByStreamId('screenshare', shareEv.label);
    const active = findActiveSegment(sceneTrack, assetsTrack, tMs);
    if (active) {
      await setVideoTo(videoEl, active.file, (tMs - active.scene.start_ms) / 1000, isLive);
    } else {
      videoEl.pause();
      videoEl.removeAttribute('src');
      delete videoEl.dataset.src;
      videoEl.style.display = 'none';
    }
    const cursor = computeCursor(podKey, tMs);
    if (cursor && cursor.x !== null && cursor.x !== undefined) {
      cursorEl.classList.add('visible');
      cursorEl.classList.toggle('clicking', !!cursor.btn);
      cursorEl.style.left = (cursor.x * 100) + '%';
      cursorEl.style.top = (cursor.y * 100) + '%';
    } else {
      cursorEl.classList.remove('visible');
    }
    return;
  }

  // wb / document: SVG canvas with optional page background + vector strokes
  const doc = state.scene.documents[String(shareEv.ctID)];
  if (!doc) {
    if (bodyEl.dataset.shareKey !== 'unavail') {
      bodyEl.innerHTML = `<div class="no-share-placeholder">${escapeHtml(t('doc_unavailable'))}</div>`;
      bodyEl.dataset.shareKey = 'unavail';
    }
    return;
  }
  const page = computeCurrentPage(doc, tMs);
  // Annotations: the old project's exact engine when the manifest exists
  // (extraction found ftcontent/mainstream/FLV share events). When it does
  // NOT, the scene-document shapes (the SAME AMF0 shape objects, attributed
  // by the scene's own parser) are converted to the old Shape model and
  // drawn with the SAME old draw math - every stroke on screen is always
  // laid out by the old project's formula, never the junk 0..100 mapping.
  // All paths below normalize shapes to the old Shape dict ONCE, so the
  // draw loop, the clip guard and the page rescue share one data model.
  const ann = annotationsForPodResolving(podKey, shareEv.ctID);
  let shapes, lastTs, content;
  if (ann) {
    const annCtid = resolveAnnotationCtid(podKey, shareEv.ctID);
    ({ shapes, lastTs } = computeAnnotationShapes(ann, annCtid, page, tMs));
    content = annotationContentFor(podKey, annCtid);
    // PAGE-RULER RESCUE: manifest matched nothing for the displayed page -
    // when the document's strokes all live on one page, draw that board
    // (the old project's pod-board semantics) instead of an empty pod.
    if (shapes.size === 0) {
      const rescue = singlePageBoardRescue(ann, annCtid, page, tMs, doc, podKey);
      if (rescue) {
        shapes = rescue.shapes;
        lastTs = rescue.lastTs;
        if (rescue.source === 'scene') content = sceneContentFor(doc);
      }
    }
    if (shapes.size === 0 && ann.events.length > 0
        && bodyEl.dataset.annMiss !== `${annCtid}:${page}`) {
      bodyEl.dataset.annMiss = `${annCtid}:${page}`;
      const annPages = (ann.pagesByCtid || {})[String(annCtid)];
      console.debug(`[annotations] pod ${podKey}: manifest has ${ann.events.length} event(s) `
        + `but none matched ctid=${annCtid} page=${page} at t=${Math.round(tMs)}ms `
        + `(stroke pages: [${annPages || '?'}], content space: `
        + `${content ? `${content.contentW}x${content.contentH}` : 'none'})`);
    }
    // SAFETY NET: the manifest matched nothing, but the SCENE carries shapes
    // for this (document, page) - draw those instead of an empty pod. The
    // scene path is the same old draw math on the player's own clock, so a
    // stale/mismatched manifest can never blank the strokes when the scene
    // has them (field report: "only 1 annotation shows at the start").
    if (shapes.size === 0) {
      const sceneRes = computeShapes(doc, page, tMs);
      if (sceneRes.shapes.size > 0) {
        shapes = new Map([...sceneRes.shapes].map(([id, s]) => [id, sceneShapeToOldDict(s)]));
        lastTs = sceneRes.lastTs;
        content = sceneContentFor(doc);
        console.debug(`[annotations] pod ${podKey}: manifest empty for `
          + `ctid=${annCtid} page=${page} at t=${Math.round(tMs)}ms - `
          + `using ${shapes.size} scene shape(s) instead`);
      }
    }
  } else {
    ({ shapes, lastTs } = computeShapes(doc, page, tMs));
    shapes = new Map([...shapes].map(([id, s]) => [id, sceneShapeToOldDict(s)]));
    content = sceneContentFor(doc);
    // Last-resort page rescue for the scene-only path too (single-page boards).
    if (shapes.size === 0) {
      const rescue = singlePageBoardRescue(null, shareEv.ctID, page, tMs, doc, podKey);
      if (rescue) {
        shapes = rescue.shapes;
        lastTs = rescue.lastTs;
        content = sceneContentFor(doc);
      }
    }
  }
  // Document path = the OLD project's single-canvas model: the SVG viewBox
  // IS the annotation content space and the page image is laid out INSIDE it
  // (old SlideImages rule: thumbnail + center paste). Strokes then map 1:1
  // onto that canvas - page and strokes can never drift apart, whatever
  // aspect the pod body has (field report: slide size/position mismatched
  // the annotations because page and strokes were fitted separately).
  const bg = doc.shareType === 'document' ? assetBackgroundFor(doc, page) : null;
  // CLIP GUARD: a content space smaller than the strokes' own boxes maps
  // them outside the viewBox where SVG silently clips them (invisible
  // strokes). Re-derive the space from the boxes themselves when the
  // resolved one provably cannot show them.
  if (shapes.size > 0 && contentSpaceClips(shapes, content, !!bg)) {
    const extent = boxExtentContent(shapes);
    if (extent) {
      console.debug(`[annotations] pod ${podKey}: content space `
        + `${content ? `${content.contentW}x${content.contentH}` : 'none'} clips the `
        + `strokes (boxes exceed it) - re-deriving from the boxes' own extent `
        + `${extent.contentW}x${extent.contentH}`);
      content = extent;
    }
  }
  const dims = bg ? await probeImageSize(bg) : null;
  // VIEWPORT-ASPECT NET (document path only - whiteboards keep their
  // original 0..100 contain-fit and no memento exists for them anyway).
  if (bg && shapes.size > 0 && content) {
    const ar = docViewerAr(doc);
    if (ar) {
      const aspect = content.contentW / content.contentH;
      if (Math.abs(aspect / ar - 1.0) > 0.12) {
        const extent = boxExtentContent(shapes);
        if (extent) {
          const w = Math.max(extent.contentW, extent.contentH * ar);
          console.debug(`[annotations] pod ${podKey}: content space `
            + `${content.contentW}x${content.contentH} (aspect ${aspect.toFixed(3)}) `
            + `disagrees with the PDF viewer's memento AR ${ar} - re-deriving `
            + `${Math.ceil(w)}x${Math.ceil(w / ar)} from the strokes' boxes`);
          content = { contentW: Math.ceil(w), contentH: Math.ceil(w / ar) };
        }
      }
    }
  }
  let pageRect = null;
  if (bg && dims) {
    const cw = (content && content.contentW) || 0;
    const ch = (content && content.contentH) || 0;
    if (cw > 0 && ch > 0) {
      // old SlideImages.get(): im.thumbnail((W, H)) + center paste
      const s = Math.min(cw / dims.w, ch / dims.h);
      const bw = dims.w * s, bh = dims.h * s;
      pageRect = { x: (cw - bw) / 2, y: (ch - bh) / 2, w: bw, h: bh };
    } else {
      // no content space resolved (no strokes anywhere): the page IS the canvas
      pageRect = { x: 0, y: 0, w: dims.w, h: dims.h };
    }
  }
  const vbW = pageRect ? (((content && content.contentW) || (dims && dims.w) || 100)) : 100;
  const vbH = pageRect ? (((content && content.contentH) || (dims && dims.h) || 100)) : 100;
  // v6 PAGE-ANCHORED STROKES (document path only). Pixel registration of a
  // real archive (scene.json + timeline.json from the field) against the AC
  // reference screenshot proved the PDF overlay's strokes are recorded in
  // the PDF PAGE's own coordinate space (960x540 pt for a 16:9 deck) - NOT
  // in the 800x600 setWBSo native canvas: drawing them 1:1 into the canvas
  // stretched every stroke by canvasW/pageW = the measured 0.83x offset
  // ("the red circle must be around the x"). Mapping the recorded circle
  // through the page rect reproduces AC's own layout to 1.6px. So the
  // strokes are transformed EXACTLY like the page image: x' = pageRect.x +
  // x * pageRect.w / pageW. Points are 0..1 inside the shape box, so
  // transforming the box moves the whole stroke. Whiteboards (no bg) are
  // untouched - the user confirmed those pixel-perfect.
  let pageAnchor = null;
  if (pageRect && dims && shapes.size > 0) {
    const pageNative = assetPageNativeSize(doc, page);
    let spaceW = null, spaceH = null;
    if (pageNative) {
      spaceW = pageNative.w;
      spaceH = pageNative.h;
    } else if (dims.w > 0 && dims.h > 0) {
      // no pdfinfo size (stale assets / placeholder page): anchor the
      // strokes' own box extent to the page image's aspect - the ink is
      // page-glued, so the smallest page-aspect space containing it
      // reconstructs the page space up to the ink's margin error.
      const extent = boxExtentContent(shapes);
      if (extent) {
        const ar = dims.w / dims.h;
        spaceW = Math.max(extent.contentW, extent.contentH * ar);
        spaceH = spaceW / ar;
      }
    }
    if (spaceW > 0 && spaceH > 0) {
      pageAnchor = { sx: pageRect.w / spaceW, sy: pageRect.h / spaceH,
                     tx: pageRect.x, ty: pageRect.y };
      const wScale = (pageAnchor.sx + pageAnchor.sy) / 2;
      shapes = new Map([...shapes].map(([id, sh]) => {
        const b = Array.isArray(sh.box) ? sh.box : [0, 0, 0, 0];
        return [id, Object.assign({}, sh, {
          box: [pageAnchor.tx + (b[0] || 0) * pageAnchor.sx,
                pageAnchor.ty + (b[1] || 0) * pageAnchor.sy,
                (b[2] || 0) * pageAnchor.sx,
                (b[3] || 0) * pageAnchor.sy],
          weight: (sh.weight || 2) * wScale,
        })];
      }));
      console.debug(`[annotations] pod ${podKey}: page-anchored strokes mapped ` +
        `through the page rect (space ${+spaceW.toFixed(1)}x${+spaceH.toFixed(1)}, ` +
        `scale ${+pageAnchor.sx.toFixed(4)}, ${pageNative ? 'pdfinfo page size' : 'ink-extent fallback'})`);
    }
  }
  const svgKey = `svg:${doc.ctID}:${page}:${shapes.size}:${lastTs}:${bg || ''}`
    + `:${Math.round(vbW)}x${Math.round(vbH)}`
    + `:${pageRect ? [pageRect.x, pageRect.y, pageRect.w, pageRect.h].map(n => Math.round(n * 10) / 10).join('_') : 'na'}`
    + `:${pageAnchor ? 'pa' + pageAnchor.sx.toFixed(4) : 'na'}`;

  if (isLive && bodyEl.dataset.shareKey === svgKey) {
    return;
  }
  bodyEl.dataset.shareKey = svgKey;

  const svgNs = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(svgNs, 'svg');
  svg.setAttribute('viewBox', `0 0 ${vbW} ${vbH}`);
  svg.setAttribute('preserveAspectRatio', 'xMidYMid meet');
  svg.classList.add(`room-${state.roomTheme === 'faithful' ? 'faithful' : 'studio'}`);
  // v11 DARK BOARD: the PAGE + STROKES invert inside a dedicated group
  // (white page -> near-black surface, dark ink -> white strokes). The AC
  // hatch / viewer column keep their room palette - inverting the whole svg
  // turned them into clashing light-gray bands. The filter is an INLINE
  // style on the <g> so the frame-screenshot path (which serializes the svg
  // standalone and loses document CSS) keeps the dark look too. Viewer
  // preference; capture honors it solely via ?board=dark (deterministic).
  const darkBoard = boardDark();
  const darkGroup = darkBoard ? document.createElementNS(svgNs, 'g') : null;
  if (darkGroup) darkGroup.style.filter = BOARD_DARK_FILTER;
  const roomStyle = document.createElementNS(svgNs, 'style');
  roomStyle.textContent = ROOM_SVG_STYLE;
  svg.appendChild(roomStyle);

  if (pageRect) {
    // Adobe Connect share-pod look (user report: the slide must float on
    // AC's gray surface instead of filling the pod with white): hatched pod
    // surface + the darker full-height PDF-viewer column behind the page.
    // Colors sampled from a real AC recording (reference screenshot 617):
    // hatch stripes #a1a1a1/#8d8d8d, viewer column #646464 -> #3f3f3f.
    const defs = document.createElementNS(svgNs, 'defs');
    const pat = document.createElementNS(svgNs, 'pattern');
    const pid = `ac-hatch-${String(doc.ctID).replace(/[^a-zA-Z0-9_-]/g, '')}-${page}`;
    const cell = Math.max(6, Math.round(Math.min(vbW, vbH) / 110));
    pat.setAttribute('id', pid);
    pat.setAttribute('patternUnits', 'userSpaceOnUse');
    pat.setAttribute('width', cell); pat.setAttribute('height', cell);
    pat.setAttribute('patternTransform', 'rotate(45)');
    const pbg = document.createElementNS(svgNs, 'rect');
    pbg.setAttribute('width', cell); pbg.setAttribute('height', cell);
    pbg.setAttribute('fill', '#a1a1a1');
    pbg.classList.add('ac-hatch-bg');
    const pln = document.createElementNS(svgNs, 'line');
    pln.setAttribute('x1', 0); pln.setAttribute('y1', 0);
    pln.setAttribute('x2', 0); pln.setAttribute('y2', cell);
    pln.setAttribute('stroke', '#8d8d8d');
    pln.setAttribute('stroke-width', Math.max(1, Math.round(cell / 3)));
    pln.classList.add('ac-hatch-line');
    pat.appendChild(pbg); pat.appendChild(pln);
    defs.appendChild(pat);

    const gid = `${pid}-col`;
    const lg = document.createElementNS(svgNs, 'linearGradient');
    lg.setAttribute('id', gid);
    lg.setAttribute('x1', 0); lg.setAttribute('y1', 0);
    lg.setAttribute('x2', 0); lg.setAttribute('y2', 1);
    const st0 = document.createElementNS(svgNs, 'stop');
    st0.setAttribute('offset', '0'); st0.setAttribute('stop-color', '#646464');
    st0.classList.add('ac-col-stop0');
    const st1 = document.createElementNS(svgNs, 'stop');
    st1.setAttribute('offset', '1'); st1.setAttribute('stop-color', '#3f3f3f');
    st1.classList.add('ac-col-stop1');
    lg.appendChild(st0); lg.appendChild(st1);
    defs.appendChild(lg);
    svg.appendChild(defs);

    const bgRect = document.createElementNS(svgNs, 'rect');
    bgRect.setAttribute('x', 0); bgRect.setAttribute('y', 0);
    bgRect.setAttribute('width', vbW); bgRect.setAttribute('height', vbH);
    bgRect.setAttribute('fill', `url(#${pid})`);
    svg.appendChild(bgRect);

    const col = document.createElementNS(svgNs, 'rect');
    col.setAttribute('x', pageRect.x); col.setAttribute('y', 0);
    col.setAttribute('width', pageRect.w); col.setAttribute('height', vbH);
    col.setAttribute('fill', `url(#${gid})`);
    svg.appendChild(col);

    const img = document.createElementNS(svgNs, 'image');
    img.setAttributeNS('http://www.w3.org/1999/xlink', 'href', bg);
    img.setAttribute('x', pageRect.x); img.setAttribute('y', pageRect.y);
    img.setAttribute('width', pageRect.w); img.setAttribute('height', pageRect.h);
    img.setAttribute('preserveAspectRatio', 'xMidYMid meet');
    if (darkGroup) svg.appendChild(darkGroup);
    (darkGroup || svg).appendChild(img);

    // the root-meet letterbox area (outside the viewBox) wears the same hatch
    bodyEl.style.background = darkBoard
      ? 'repeating-linear-gradient(45deg, #12161f 0 3px, #0f131b 3px 6px)'
      : 'repeating-linear-gradient(45deg, #a1a1a1 0 3px, #8d8d8d 3px 6px)';
  } else {
    // Whiteboard path (and the document-without-raster fallback): the
    // ORIGINAL square viewBox display, byte-identical behavior. Dark board
    // paints the surface itself dark and lets the group filter whiten ink.
    const bgRect = document.createElementNS(svgNs, 'rect');
    bgRect.setAttribute('x', 0); bgRect.setAttribute('y', 0);
    bgRect.setAttribute('width', 100); bgRect.setAttribute('height', 100);
    bgRect.setAttribute('fill', darkBoard ? '#101216' : '#ffffff');
    svg.appendChild(bgRect);

    if (darkGroup) svg.appendChild(darkGroup);
    if (bg) {
      const img = document.createElementNS(svgNs, 'image');
      img.setAttributeNS('http://www.w3.org/1999/xlink', 'href', bg);
      img.setAttribute('x', 0); img.setAttribute('y', 0);
      img.setAttribute('width', 100); img.setAttribute('height', 100);
      img.setAttribute('preserveAspectRatio', 'xMidYMid meet');
      (darkGroup || svg).appendChild(img);
    }
    bodyEl.style.background = '';
  }

  for (const shape of shapes.values()) {
    const el = annotationSvgEl(shape, content, !!pageRect);
    if (el) (darkGroup || svg).appendChild(el);
  }

  bodyEl.innerHTML = '';
  bodyEl.appendChild(svg);
}

async function renderVideoContent(bodyEl, tMs, isLive = false) {
  bodyEl.classList.add('pod-video-body');
  const found = findActiveVideoTrack(tMs);
  if (!found) {
    if (bodyEl.dataset.videoKey !== 'none') {
      bodyEl.innerHTML = `<div class="no-video-placeholder">${escapeHtml(t('no_camera'))}</div>`;
      bodyEl.dataset.videoKey = 'none';
    }
    return;
  }
  if (bodyEl.dataset.videoKey !== 'active' || !bodyEl.querySelector('video')) {
    bodyEl.innerHTML = '<video muted playsinline disablePictureInPicture disableRemotePlayback></video>';
    bodyEl.dataset.videoKey = 'active';
  }
  const videoEl = bodyEl.querySelector('video');
  const assetsTrack = findTrackByStreamId('video', found.track.streamId);
  const active = findActiveSegment(found.track, assetsTrack, tMs);
  if (active) await setVideoTo(videoEl, active.file, (tMs - active.scene.start_ms) / 1000, isLive);
}

function renderChatContent(bodyEl, tMs, isLive = false) {
  bodyEl.classList.add('pod-chat-body');
  const msgs = computeChat(tMs);
  const lastTs = msgs.length ? msgs[msgs.length - 1].t : -1;
  const key = `${msgs.length}:${lastTs}`;
  if (isLive && bodyEl.dataset.chatKey === key) return;
  bodyEl.dataset.chatKey = key;
  bodyEl.innerHTML = msgs.map(m =>
    // --sc: per-sender hue shared with the index drawer (SEG_HUES); the
    // faithful room stylesheet ignores it, the studio one colors with it.
    // The per-message time span is always in the DOM; the viewer's chat
    // "message times" preference shows it via CSS (capture never does).
    `<div class="chat-msg" dir="auto" style="--sc:${SEG_HUES[hashHueIndex(m.name)]}"><span class="sender">${escapeHtml(m.name)}:</span> <span class="text">${escapeHtml(m.text)}</span><span class="msg-time">${state.captureMode ? fmtHms(m.t) : fmtT(m.t)}</span></div>`
  ).join('');
  bodyEl.scrollTop = bodyEl.scrollHeight;
}

function renderAttendeesContent(bodyEl, tMs, titleEl, podTitle, isLive = false) {
  bodyEl.classList.add('pod-attendees-body');
  const names = computeParticipants(tMs);
  const showCount = !(state.prefs && state.prefs.att && state.prefs.att.count === false);
  titleEl.textContent = showCount ? `${podTitle} (${names.length})` : podTitle;
  const key = names.join('\u0001');
  if (isLive && bodyEl.dataset.peopleKey === key) return;
  bodyEl.dataset.peopleKey = key;
  // v11: a participant icon in front of every name (viewer CSS decides
  // whether it is shown - prefs.att.icons; capture keeps the plain list).
  bodyEl.innerHTML = names.map(n =>
    `<div class="attendee" dir="auto"><svg class="ic att-ic" aria-hidden="true"><use href="#i-user"/></svg><span class="att-name">${escapeHtml(n)}</span></div>`).join('');
}

function renderGenericContent(bodyEl, podType) {
  bodyEl.classList.add('pod-generic-body');
  if (!bodyEl.dataset.rendered) {
    bodyEl.innerHTML = `<div>${escapeHtml(podType || t('pod_generic'))}</div>`;
    bodyEl.dataset.rendered = '1';
  }
}

async function renderPodContent(podKey, podType, pod, tMs, isLive = false) {
  pod.root.dataset.podType = podType || 'generic'; // lets room themes type-code the title dot
  switch (podType) {
    case 'FtContent': return renderShareContent(podKey, pod.bodyEl, tMs, isLive);
    case 'FtStage': return renderVideoContent(pod.bodyEl, tMs, isLive);
    case 'FtChat': return renderChatContent(pod.bodyEl, tMs, isLive);
    case 'FtPeopleList': return renderAttendeesContent(pod.bodyEl, tMs, pod.titleLabel, pod.titleLabel.textContent, isLive);
    default: return renderGenericContent(pod.bodyEl, podType);
  }
}

// ---------------------------------------------------------------- public deterministic & live API

async function renderAt(tMs, isLive = false) {
  if (!state.scene) throw new Error('call load() first');
  const clampedMs = Math.max(0, Math.min(state.durationMs || Infinity, Number(tMs) || 0));
  state.currentMs = clampedMs;

  const scale = computeRoomScale();
  const visible = visiblePodKeysSorted(clampedMs);
  removeStalePods(visible);

  const renderPromises = [];
  for (const podKey of visible) {
    const pod = ensurePodEl(podKey);
    const geo = computePodGeometry(podKey, clampedMs);
    pod.root.style.left = (geo.x * scale.sx) + 'px';
    pod.root.style.top = (geo.y * scale.sy) + 'px';
    pod.root.style.width = (geo.w * scale.sx) + 'px';
    pod.root.style.height = (geo.h * scale.sy) + 'px';
    pod.root.style.zIndex = Math.round(geo.depth || 0);

    const podType = state.scene.pods[podKey].podType;
    pod.titleLabel.textContent = computePodTitle(podKey, clampedMs);
    renderPromises.push(renderPodContent(podKey, podType, pod, clampedMs, isLive));
  }
  await Promise.all(renderPromises);
  $('#stage').dataset.state = 'ready';

  if (!state.captureMode) {
    const speakers = syncAudioAt(clampedMs, isLive && state.playing);
    updateViewerHud(clampedMs, speakers);
  }
}

async function seek(tMs) {
  return renderAt(tMs, false);
}

function getStageSize() {
  const rect = $('#stage').getBoundingClientRect();
  return { width: rect.width, height: rect.height };
}

// ---------------------------------------------------------------- live playback controller

// ---------------------------------------------------------------- viewer HUD
// Called from renderAt() on every rendered frame (viewer mode only). All
// element lookups are cached in state.ui (setupViewerUI); writes are guarded
// so capture mode and pre-setup frames are no-ops.

const _hud = {
  cur: '', total: '', npKey: '', speakers: '',
  segIdx: -2, slideIdx: -2, chatIdx: -2, peopleT: -1, resumeT: 0,
};

function segAt(tMs) {
  for (const s of state.segments) {
    if (tMs >= s.t0 && tMs < s.t1) return s;
  }
  return null;
}

function segIndexAt(tMs) {
  const s = segAt(tMs);
  return s ? state.segments.indexOf(s) : -1;
}

function slideIndexAt(tMs) {
  let idx = -1;
  for (let i = 0; i < state.slideIndex.length; i++) {
    if (state.slideIndex[i].t <= tMs) idx = i; else break;
  }
  return idx;
}

function chatIndexAt(tMs) {
  let idx = -1;
  for (let i = 0; i < state.chatItems.length; i++) {
    if (state.chatItems[i].t <= tMs) idx = i; else break;
  }
  return idx;
}

function highlightIdx(root, attr, idx, scroll = false) {
  if (!root) return;
  for (const el of root.querySelectorAll(`[${attr}]`)) el.classList.remove('current');
  if (idx < 0) return;
  const el = root.querySelector(`[${attr}="${idx}"]`);
  if (el) {
    el.classList.add('current');
    if (scroll) el.scrollIntoView({ block: 'nearest' });
  }
}

// Any pod's active share at tMs (the Now-Playing chip + stats panel).
function activeShareAt(tMs) {
  if (!state.scene) return null;
  for (const podKey of Object.keys(state.scene.pods)) {
    const ev = computeActiveShareForPod(podKey, tMs);
    if (ev) return { ev, podKey };
  }
  return null;
}

function updateNowPlaying(tMs) {
  const u = state.ui;
  if (!u.nowPlaying) return;
  const share = activeShareAt(tMs);
  if (!share) {
    if (_hud.npKey !== '') { _hud.npKey = ''; u.nowPlaying.classList.add('hidden'); }
    return;
  }
  const ev = share.ev;
  let page = null;
  if (ev.shareType !== 'screen') {
    const doc = state.scene.documents && state.scene.documents[String(ev.ctID)];
    if (doc) page = computeCurrentPage(doc, tMs);
  }
  const key = `${ev.ctID}:${page}:${ev.shareType}`;
  if (key === _hud.npKey) return;
  _hud.npKey = key;
  const label = ev.label || docLabelFor(ev.ctID);
  const icon = ev.shareType === 'screen' ? 'screen' : (ev.shareType === 'wb' ? 'pen' : 'doc');
  const use = u.nowPlaying.querySelector('.np-icon use');
  if (use) use.setAttribute('href', `#i-${icon}`);
  const labelEl = u.nowPlaying.querySelector('.np-label');
  if (labelEl) labelEl.textContent = label;
  const pageEl = u.nowPlaying.querySelector('.np-page');
  if (pageEl) {
    if (page !== null && !isNaN(page)) { pageEl.textContent = `${t('page_short')}${num(page + 1)}`; pageEl.classList.remove('hidden'); }
    else pageEl.classList.add('hidden');
  }
  u.nowPlaying.classList.remove('hidden');
}

function updateViewerHud(tMs, speakers) {
  const u = state.ui;
  if (!u.ready) return;

  if (!state.scrubbing) {
    const pct = state.durationMs ? Math.min(100, Math.max(0, (tMs / state.durationMs) * 100)) : 0;
    if (u.tlFill) u.tlFill.style.width = pct + '%';
    if (u.tlHead) u.tlHead.style.left = pct + '%';
    const cur = fmtT(tMs);
    if (cur !== _hud.cur) { _hud.cur = cur; if (u.timeCur) u.timeCur.textContent = cur; }
  }
  const total = fmtT(state.durationMs);
  if (total !== _hud.total) { _hud.total = total; if (u.timeTotal) u.timeTotal.textContent = total; }

  updateNowPlaying(tMs);

  const sp = (speakers || []).join(', ');
  if (sp !== _hud.speakers) {
    _hud.speakers = sp;
    if (u.speakerPill) {
      if (sp) {
        if (u.speakerName) u.speakerName.textContent = sp;
        u.speakerPill.classList.remove('hidden');
      } else {
        u.speakerPill.classList.add('hidden');
      }
    }
  }

  // Drawer follow-highlights (only touch DOM when the index actually moves).
  const segIdx = segIndexAt(tMs);
  if (segIdx !== _hud.segIdx) {
    _hud.segIdx = segIdx;
    state.currentSegIdx = segIdx;
    if (state.drawerTab === 'chapters') highlightIdx(u.drawerList, 'data-seg-idx', segIdx, true);
  }
  const slideIdx = slideIndexAt(tMs);
  if (slideIdx !== _hud.slideIdx) {
    _hud.slideIdx = slideIdx;
    if (state.drawerTab === 'slides') highlightIdx(u.drawerList, 'data-slide-idx', slideIdx, true);
  }
  const chatIdx = chatIndexAt(tMs);
  if (chatIdx !== _hud.chatIdx) {
    _hud.chatIdx = chatIdx;
    if (state.drawerTab === 'chat') highlightIdx(u.drawerList, 'data-chat-idx', chatIdx, state.chatFollow);
  }
  if (state.drawerTab === 'people' && Math.abs(tMs - _hud.peopleT) > 5000) {
    _hud.peopleT = tMs;
    renderDrawer();
  }

  if (state.statsOpen) renderStats(tMs);
  if (state.playing) saveResumeThrottled(tMs);
}

function updatePlayButton() {
  const u = state.ui;
  if (!u.ready) return;
  if (u.playUse) u.playUse.setAttribute('href', state.playing ? '#i-pause' : '#i-play');
  if (u.playBtn) {
    u.playBtn.classList.toggle('paused', !state.playing);
    u.playBtn.setAttribute('aria-label', state.playing ? t('pause') : t('play'));
  }
}

function stopLivePlayback() {
  state.playing = false;
  if (state.rafId !== null) {
    cancelAnimationFrame(state.rafId);
    state.rafId = null;
  }
  pauseAllAudio();
  updatePlayButton();
}

function startLivePlayback() {
  if (!state.scene) return;
  const prompt = $('#autoplay-prompt');
  if (prompt) prompt.classList.add('hidden');

  if (state.currentMs >= state.durationMs) {
    state.currentMs = 0;
  }
  state.playing = true;
  state.anchorSessionMs = state.currentMs;
  state.anchorWallMs = performance.now();
  updatePlayButton();
  hideNextEpisodePrompt();

  const loop = async () => {
    if (!state.playing) return;
    // While the user is scrubbing the timeline, the wall clock keeps running
    // but the loop yields rendering to the scrub coalescer (below).
    if (!state.tickBusy && !state.scrubbing) {
      state.tickBusy = true;
      try {
        const elapsed = (performance.now() - state.anchorWallMs) * state.playbackRate;
        const nextMs = Math.min(state.durationMs, state.anchorSessionMs + elapsed);
        await renderAt(nextMs, true);
        if (nextMs >= state.durationMs) {
          stopLivePlayback();
          saveCourseProgress(state.durationMs, true);
          showNextEpisodePrompt();
          return;
        }
      } finally {
        state.tickBusy = false;
      }
    }
    if (state.playing) {
      state.rafId = requestAnimationFrame(loop);
    }
  };
  state.rafId = requestAnimationFrame(loop);
}

async function togglePlay() {
  if (!state.scene) return;
  if (state.playing) {
    stopLivePlayback();
    await renderAt(state.currentMs, false);
  } else {
    startLivePlayback();
  }
}

async function jumpTo(ms) {
  if (!state.scene) return;
  const clamped = Math.max(0, Math.min(state.durationMs, Number(ms) || 0));
  if (state.playing) {
    state.anchorSessionMs = clamped;
    state.anchorWallMs = performance.now();
    await renderAt(clamped, true);
  } else {
    await renderAt(clamped, false);
  }
}

function setSpeed(rate) {
  const clean = Math.max(0.25, Math.min(4, Number(rate) || 1));
  if (state.playing) {
    state.anchorSessionMs = state.currentMs;
    state.anchorWallMs = performance.now();
  }
  state.playbackRate = clean;
  const sel = $('#speed-select');
  if (sel) sel.value = String(clean);
  for (const entry of state.audioEntries) {
    if (entry.el) entry.el.playbackRate = clean;
  }
}

window.player = {
  load: loadScene,
  seek,
  getStageSize,
  play: startLivePlayback,
  pause: stopLivePlayback,
  togglePlay,
  setSpeed,
  jumpTo,                    // convenience for embedders/tests
  saveProgress: () => saveResumeThrottled(state.currentMs, true),   // v12: also flushes course progress
  screenshot: () => captureScreenshot(),
  getState: () => ({
    currentMs: state.currentMs,
    durationMs: state.durationMs,
    playing: state.playing,
    playbackRate: state.playbackRate,
    audioSegments: state.audioEntries.length,
    chapters: state.chapters.length,
    segments: state.segments.length,
    slides: state.slideIndex.length,
  }),
};

// ---------------------------------------------------------------- viewer UI wiring

// ================================================================
// Viewer UI kit - chrome only, the room engine above is untouched.
// ================================================================

// Muted categorical hues for timeline share segments (per document ctID).
const SEG_HUES = ['#5aa9a0', '#d9a05b', '#c67e8b', '#948bce', '#8fb86e', '#6c9bd2', '#b889c9', '#c9b45f'];

function hexToRgba(hex, a) {
  const n = parseInt(hex.slice(1), 16);
  return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${a})`;
}

function hashHueIndex(s) {
  let h = 0;
  const str = String(s || '?');
  for (let i = 0; i < str.length; i++) h = (h * 31 + str.charCodeAt(i)) | 0;
  return Math.abs(h) % SEG_HUES.length;
}

// Stable ctID -> hue map shared by the timeline DOM and the Shares tab.
function segHueMap() {
  const map = new Map();
  for (const seg of state.segments) {
    const k = String(seg.ctID);
    if (!map.has(k)) map.set(k, SEG_HUES[map.size % SEG_HUES.length]);
  }
  return map;
}

function fmtDur(ms) {
  const s = Math.max(0, Math.round(ms / 1000));
  const m = Math.round(s / 60);
  if (m < 1) return t('dur_lt1m');
  if (m < 60) return t('dur_min', { n: num(m) });
  return t('dur_hr_min', { h: num(Math.floor(m / 60)), m: num(m % 60) });
}

function docLabelFor(ctID) {
  const doc = state.scene && state.scene.documents && state.scene.documents[String(ctID)];
  return (doc && doc.label) || `${t('document_word')} ${ctID}`;
}

// localized titles resolved at RENDER time (labels stored raw in the model,
// so a language switch re-renders everything without rebuilding the model)
function segTitle(seg) { return seg.label || docLabelFor(seg.ctID); }
function slideTitle(s) { return s.docLabel || docLabelFor(s.ctID); }

function iconSvg(name, cls = 'ic') {
  return `<svg class="${cls}" aria-hidden="true"><use href="#i-${name}"/></svg>`;
}

// ---------------------------------------------------------------- timeline model

// Derives everything the chrome needs from the scene: one segment per
// continuous share period (share_start -> share_stop, reconnect splits of
// the same document merged), the page-turn slide index with raster
// thumbnails from assets.json, and the people join/leave ledger.
function buildTimelineModel() {
  state.segments = [];
  state.slideIndex = [];
  state.peopleIndex = [];
  if (!state.scene) return;
  const dur = state.durationMs || Infinity;

  const openShares = new Map();
  const rawSegs = [];
  for (const ev of state.scene.events) {
    if (ev.type === 'share_start') {
      openShares.set(`${ev.podKey}|${ev.ctID}`, ev);
    } else if (ev.type === 'share_stop') {
      const k = `${ev.podKey}|${ev.ctID}`;
      const st = openShares.get(k);
      if (st) {
        rawSegs.push({ t0: st.t, t1: ev.t, label: st.label || '', kind: st.shareType || 'share', ctID: ev.ctID });
        openShares.delete(k);
      }
    }
  }
  for (const [, st] of openShares) {
    rawSegs.push({ t0: st.t, t1: dur, label: st.label || '', kind: st.shareType || 'share', ctID: st.ctID });
  }
  rawSegs.sort((a, b) => a.t0 - b.t0);
  for (const s of rawSegs) {
    const last = state.segments[state.segments.length - 1];
    if (last && String(last.ctID) === String(s.ctID) && s.t0 - last.t1 < 2000) last.t1 = s.t1;
    else state.segments.push(s);
  }

  const docs = (state.scene && state.scene.documents) || {};
  for (const [key, doc] of Object.entries(docs)) {
    if (key === '_unresolved_streams' || !doc || !Array.isArray(doc.page_changes)) continue;
    const label = doc.label || '';
    for (const pc of doc.page_changes) {
      let thumb = null;
      const docAssets = state.assets && state.assets.documents && state.assets.documents[String(doc.ctID || key)];
      const pa = docAssets && docAssets.pages && docAssets.pages[String(pc.page)];
      if (pa && pa.background) thumb = resolveAssetPath(pa.background);
      state.slideIndex.push({ t: pc.t, ctID: doc.ctID || key, docLabel: label, page: pc.page, thumb });
    }
  }
  state.slideIndex.sort((a, b) => a.t - b.t);

  const ledger = new Map();
  for (const ev of state.scene.events) {
    if (ev.type === 'participant_join') {
      if (ledger.has(ev.personKey)) continue;
      const person = state.scene.people && state.scene.people[ev.personKey];
      ledger.set(ev.personKey, { key: ev.personKey, name: (person && person.fullName) || ev.personKey, joinT: ev.t, leftT: null });
    } else if (ev.type === 'participant_leave' && ledger.has(ev.personKey)) {
      const rec = ledger.get(ev.personKey);
      if (rec.leftT === null) rec.leftT = ev.t;
    }
  }
  state.peopleIndex = [...ledger.values()].sort((a, b) => a.joinT - b.joinT);
}

function buildTimelineDOM() {
  const u = state.ui;
  if (!u.tlBand || !u.tlChats) return;
  u.tlBand.innerHTML = '';
  u.tlChats.innerHTML = '';
  if (!state.durationMs) return;

  const hues = segHueMap();
  for (const seg of state.segments) {
    const hue = hues.get(String(seg.ctID)) || SEG_HUES[0];
    const el = document.createElement('div');
    el.className = 'tl-seg';
    const l = Math.max(0, (seg.t0 / state.durationMs) * 100);
    const r = Math.min(100, (seg.t1 / state.durationMs) * 100);
    el.style.left = l.toFixed(3) + '%';
    el.style.width = Math.max(0.14, r - l).toFixed(3) + '%';
    el.style.setProperty('--seg-bg', hexToRgba(hue, 0.20));
    el.style.setProperty('--seg-bg-hot', hexToRgba(hue, 0.45));
    el.style.setProperty('--seg-line', hexToRgba(hue, 0.62));
    u.tlBand.appendChild(el);
  }

  let lastBucket = -Infinity;
  const minGap = Math.max(state.durationMs / 160, 250);
  for (const cm of state.chatItems) {
    if (cm.t - lastBucket < minGap) continue;
    lastBucket = cm.t;
    const el = document.createElement('div');
    el.className = 'tl-tick';
    el.style.left = Math.min(100, (cm.t / state.durationMs) * 100).toFixed(3) + '%';
    u.tlChats.appendChild(el);
  }
}

function renderTimelineMarkers() {
  buildTimelineModel();
  buildTimelineDOM();
}

// ---------------------------------------------------------------- drawer tabs

function sharesTabHtml(q) {
  if (!state.segments.length) {
    return `<div class="drawer-empty">${t('no_shares')}</div>`;
  }
  const hues = segHueMap();
  let html = '';
  state.segments.forEach((seg, i) => {
    if (q && !(`${seg.label} ${seg.kind}`.toLowerCase().includes(q))) return;
    const hue = hues.get(String(seg.ctID)) || SEG_HUES[0];
    const pages = state.slideIndex.filter(s =>
      String(s.ctID) === String(seg.ctID) && s.t >= seg.t0 - 500 && s.t <= seg.t1 + 500);
    html += `
      <div class="drawer-item seg-card" data-seg-idx="${i}">
        <div class="seg-head" data-seek-ms="${seg.t0}" role="button" tabindex="0">
          <span class="seg-dot" style="background:${hue}"></span>
          <span class="seg-titles">
            <span class="seg-name">${escapeHtml(segTitle(seg))}</span>
            <span class="seg-meta">${fmtT(seg.t0)} → ${fmtT(seg.t1)} · ${fmtDur(seg.t1 - seg.t0)}</span>
          </span>
          <span class="kind-chip">${kindLabel(seg.kind)}</span>
        </div>
        ${pages.length ? `<div class="seg-pages">${pages.map(p =>
          `<button class="page-chip" type="button" data-seek-ms="${p.t}">${t('page_short')}${num(p.page + 1)} · ${fmtT(p.t)}</button>`).join('')}</div>` : ''}
      </div>`;
  });
  return html;
}

function slidesTabHtml(q) {
  if (!state.slideIndex.length) {
    return `<div class="drawer-empty">${escapeHtml(t('no_page_turns'))}</div>`;
  }
  const items = [];
  state.slideIndex.forEach((s, i) => {
    if (!q || `${slideTitle(s)} ${t('page_word')} ${s.page + 1}`.toLowerCase().includes(q)) items.push({ s, i });
  });
  if (!items.length) return `<div class="drawer-empty">${escapeHtml(t('no_slides_match'))}</div>`;
  return `<div class="slides-grid">${items.map(({ s, i }) => {
    const thumb = s.thumb ? String(s.thumb).replace(/"/g, '%22') : '';
    return `
    <button class="slide-card" type="button" data-slide-idx="${i}" data-seek-ms="${s.t}"
            title="${escapeHtml(slideTitle(s))} — ${t('page_word')} ${num(s.page + 1)} — ${fmtT(s.t)}">
      ${thumb ? `<img class="slide-thumb" loading="lazy" src="${thumb}" alt="">`
              : `<span class="slide-thumb-miss">${escapeHtml(t('no_raster'))}</span>`}
      <span class="slide-meta">
        <span class="p">${t('page_short')}${num(s.page + 1)}</span>
        <span class="d">${escapeHtml(slideTitle(s))}</span>
        <span class="t">${fmtT(s.t)}</span>
      </span>
    </button>`;
  }).join('')}</div>`;
}

function chatTabHtml(q) {
  if (!state.chatItems.length) return `<div class="drawer-empty">${escapeHtml(t('no_chats'))}</div>`;
  let html = '';
  state.chatItems.forEach((m, i) => {
    if (q && !(`${m.name} ${m.text}`.toLowerCase().includes(q))) return;
    const hue = SEG_HUES[hashHueIndex(m.name)];
    const init = (String(m.name || '?').trim().charAt(0) || '?').toUpperCase();
    html += `
      <button class="chat-card" type="button" data-chat-idx="${i}" data-seek-ms="${m.t}">
        <span class="avatar" style="background:${hue}">${escapeHtml(init)}</span>
        <span class="chat-main">
          <span class="chat-top"><span class="chat-name">${escapeHtml(m.name)}</span><span class="chat-time">${fmtT(m.t)}</span></span>
          <span class="chat-text">${escapeHtml(m.text)}</span>
        </span>
      </button>`;
  });
  return html || `<div class="drawer-empty">${escapeHtml(t('no_chats_match'))}</div>`;
}

function peopleTabHtml(q) {
  if (!state.peopleIndex.length) return `<div class="drawer-empty">${escapeHtml(t('no_people'))}</div>`;
  const tm = state.currentMs;
  let html = '';
  state.peopleIndex.forEach((p) => {
    if (q && !p.name.toLowerCase().includes(q)) return;
    const present = tm >= p.joinT && (p.leftT === null || tm < p.leftT);
    const hue = SEG_HUES[hashHueIndex(p.name || p.key)];
    const init = (String(p.name || '?').trim().charAt(0) || '?').toUpperCase();
    const meta = p.leftT !== null ? `${fmtT(p.joinT)} → ${fmtT(p.leftT)}` : `${t('from_time')} ${fmtT(p.joinT)}`;
    html += `
      <button class="person-card" type="button" data-seek-ms="${p.joinT}">
        <span class="avatar" style="background:${hue}">${escapeHtml(init)}</span>
        <span class="person-name">${escapeHtml(p.name)}</span>
        <span class="person-meta">${meta}</span>
        <span class="presence-chip ${present ? 'on' : 'off'}">${present ? t('in_room') : t('out_room')}</span>
      </button>`;
  });
  return html || `<div class="drawer-empty">${escapeHtml(t('no_people_match'))}</div>`;
}

function renderDrawer() {
  const u = state.ui;
  if (!u.drawerList || !state.scene) return;
  const q = state.drawerFilter.trim().toLowerCase();

  const labels = { chapters: t('tab_shares'), slides: t('tab_slides'), chat: t('tab_chat'), people: t('tab_people') };
  const counts = { chapters: state.segments.length, slides: state.slideIndex.length, chat: state.chatItems.length, people: state.peopleIndex.length };
  for (const [tab, n] of Object.entries(counts)) {
    const btn = u.tabBtns && u.tabBtns[tab];
    const span = btn && btn.querySelector('span');
    if (span) span.textContent = `${labels[tab]} (${num(n)})`;
  }

  let html = '';
  if (state.drawerTab === 'chapters') html = sharesTabHtml(q);
  else if (state.drawerTab === 'slides') html = slidesTabHtml(q);
  else if (state.drawerTab === 'chat') html = chatTabHtml(q);
  else html = peopleTabHtml(q);
  u.drawerList.innerHTML = html || `<div class="drawer-empty">${escapeHtml(t('nothing_matches'))}</div>`;

  // restore the follow-highlight on freshly rendered tabs
  if (!q) {
    if (state.drawerTab === 'chapters' && _hud.segIdx >= 0) highlightIdx(u.drawerList, 'data-seg-idx', _hud.segIdx, false);
    if (state.drawerTab === 'slides' && _hud.slideIdx >= 0) highlightIdx(u.drawerList, 'data-slide-idx', _hud.slideIdx, false);
    if (state.drawerTab === 'chat' && _hud.chatIdx >= 0) highlightIdx(u.drawerList, 'data-chat-idx', _hud.chatIdx, true);
  }
}

// ---------------------------------------------------------------- toasts / feedback

function showToast(msg, kind = 'info', icon = 'check') {
  const wrap = state.ui.toasts;
  if (!wrap) return;
  const el = document.createElement('div');
  el.className = `toast ${kind}`;
  el.innerHTML = `${iconSvg(icon)}<span></span>`;
  el.querySelector('span').textContent = msg;
  wrap.appendChild(el);
  while (wrap.children.length > 4) wrap.firstChild.remove();
  setTimeout(() => {
    el.classList.add('out');
    setTimeout(() => el.remove(), 300);
  }, 2600);
}

function seekFeedback(text) {
  const el = state.ui.seekBubble;
  if (!el) return;
  el.textContent = text;
  el.classList.remove('pop');
  void el.offsetWidth; // restart the animation
  el.classList.add('pop');
}

// ---------------------------------------------------------------- stats panel

function renderStats(tMs) {
  const u = state.ui;
  if (!u.statsRows || !state.scene) return;
  const tm = tMs || state.currentMs;
  const share = activeShareAt(tm);
  let page = null;
  if (share && share.ev.shareType !== 'screen') {
    const doc = state.scene.documents && state.scene.documents[String(share.ev.ctID)];
    if (doc) page = computeCurrentPage(doc, tm);
  }
  const modeLink = document.getElementById('mode-stylesheet');
  const modeMatch = modeLink && modeLink.href ? (modeLink.href.match(/modes\/([a-z0-9_-]+)\.css/i) || [])[1] : null;
  const activeAudio = state.audioEntries.filter(e => e.el && !e.el.paused).length;
  const rows = [
    [t('st_clock'), fmtT(tm, true)],
    [t('st_duration'), fmtT(state.durationMs)],
    [t('st_speed'), `${num(state.playbackRate)}x`],
    [t('st_state'), state.scrubbing ? t('v_scrubbing') : (state.playing ? t('v_playing') : t('v_paused'))],
    [t('st_scale'), state.scaleFit ? t('v_fit') : t('v_one2one')],
    [t('st_mode'), modeMatch ? themeLabel(modeMatch) : themeLabel('faithful')],
    [t('st_board'), boardDark() ? t('v_dark') : t('v_light')],
    [t('st_pods'), num(visiblePodKeysSorted(tm).length)],
    [t('st_share'), share ? (share.ev.label || docLabelFor(share.ev.ctID)) : '—'],
  ];
  if (page !== null && !isNaN(page)) rows.push([t('st_page'), `${t('page_short')}${num(page + 1)}`]);
  rows.push(
    [t('st_audio'), `${num(activeAudio)}/${num(state.audioEntries.length)}`],
    [t('st_chat'), num(state.chatItems.filter(m => m.t <= tm).length)],
    [t('st_people'), num(computeParticipants(tm).length)],
    [t('st_events'), num(state.scene.events.length)],
  );
  u.statsRows.innerHTML = rows.map(([k, v]) =>
    `<div class="stat-row"><span class="k">${escapeHtml(k)}</span><span class="v">${escapeHtml(v)}</span></div>`).join('');
}

// ---------------------------------------------------------------- command palette

let _palSel = 0;
let _palResults = [];

function paletteItems() {
  const items = [];
  items.push({ kind: 'export', t: 0, title: t('pal_export'), sub: t('pal_export_sub'), action: 'export' });
  items.push({ kind: 'ui', t: 0, title: t('pal_hideui'), sub: 'H', action: 'uihide' });
  items.push({ kind: 'board', t: 0, title: t('pal_board'), sub: 'B', action: 'board' });
  for (const seg of state.segments) {
    items.push({ kind: `share-${seg.kind}`, t: seg.t0, title: segTitle(seg), sub: `${fmtT(seg.t0)} · ${fmtDur(seg.t1 - seg.t0)}` });
  }
  for (const s of state.slideIndex) {
    items.push({ kind: 'slide', t: s.t, title: `${slideTitle(s)} — ${t('page_word')} ${num(s.page + 1)}`, sub: fmtT(s.t) });
  }
  for (const m of state.chatItems) {
    items.push({ kind: 'chat', t: m.t, title: `${m.name}: ${m.text}`, sub: fmtT(m.t) });
  }
  for (const p of state.peopleIndex) {
    items.push({ kind: 'people', t: p.joinT, title: p.name, sub: `${t('joined')} ${fmtT(p.joinT)}` });
  }
  return items;
}

const PAL_ICONS = { slide: 'grid', chat: 'chat', people: 'users', 'share-document': 'doc', 'share-screen': 'screen', 'share-wb': 'pen', 'share-share': 'index', export: 'export', ui: 'eye-off', board: 'board' };

function runPaletteAction(it) {
  if (!it) return;
  if (it.action === 'export') { closePalette(); openExportCenter(); }
  else if (it.action === 'uihide') { closePalette(); setUiClean(true); }
  else if (it.action === 'board') { closePalette(); toggleBoardDark(); }
  else uiJump(it.t);
}

function paletteFilter(qRaw) {
  const q = qRaw.trim().toLowerCase();
  const all = paletteItems();
  if (!q) {
    _palResults = all.slice(0, 40);
  } else {
    const scored = [];
    for (const it of all) {
      const title = it.title.toLowerCase();
      let score = -1;
      if (title.startsWith(q)) score = 0;
      else if (title.includes(q)) score = 1;
      else if (it.sub.toLowerCase().includes(q)) score = 2;
      if (score >= 0) scored.push([score, scored.length, it]);
    }
    scored.sort((a, b) => a[0] - b[0]);
    _palResults = scored.slice(0, 40).map(([, , it]) => it);
  }
  _palSel = 0;
  renderPalette();
}

function renderPalette() {
  const u = state.ui;
  if (!u.paletteList) return;
  if (!_palResults.length) {
    u.paletteList.innerHTML = `<div class="palette-empty">${escapeHtml(t('pal_empty'))}</div>`;
    return;
  }
  u.paletteList.innerHTML = _palResults.map((it, i) => `
    <button class="palette-item ${i === _palSel ? 'sel' : ''}" type="button" data-pal-idx="${i}">
      ${iconSvg(PAL_ICONS[it.kind] || 'index')}
      <span class="pi-title">${escapeHtml(it.title)}</span>
      <span class="pi-sub">${it.sub}</span>
    </button>`).join('');
}

function paletteMoveSel(delta) {
  if (!_palResults.length) return;
  _palSel = Math.max(0, Math.min(_palResults.length - 1, _palSel + delta));
  const u = state.ui;
  for (const el of u.paletteList.querySelectorAll('.palette-item')) {
    el.classList.toggle('sel', Number(el.dataset.palIdx) === _palSel);
  }
  const el = u.paletteList.querySelector(`[data-pal-idx="${_palSel}"]`);
  if (el) el.scrollIntoView({ block: 'nearest' });
}

function openPalette() {
  const u = state.ui;
  if (!u.paletteModal || !state.scene) return;
  u.paletteModal.classList.remove('hidden');
  state.paletteOpen = true;
  u.paletteInput.value = '';
  paletteFilter('');
  setTimeout(() => u.paletteInput.focus(), 0);
}

function closePalette() {
  const u = state.ui;
  if (!u.paletteModal) return;
  u.paletteModal.classList.add('hidden');
  state.paletteOpen = false;
}

// ---------------------------------------------------------------- frame screenshot
// Same-origin assets only (capture.py serves everything same-origin): SVG
// share pods are re-rasterized with their page rasters inlined as data URLs;
// screen-share/webcam pods are grabbed straight off the <video> element.

const _shotDataUrlCache = new Map();

function toDataUrl(url) {
  if (_shotDataUrlCache.has(url)) return _shotDataUrlCache.get(url);
  const p = fetch(url)
    .then(r => { if (!r.ok) throw new Error(String(r.status)); return r.blob(); })
    .then(b => new Promise((resolve, reject) => {
      const fr = new FileReader();
      fr.onload = () => resolve(fr.result);
      fr.onerror = reject;
      fr.readAsDataURL(b);
    }));
  _shotDataUrlCache.set(url, p.catch(() => null));
  return p;
}

function rasterizeSvgMarkup(xml, w, h) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => {
      const c = document.createElement('canvas');
      c.width = w; c.height = h;
      const ctx = c.getContext('2d');
      ctx.fillStyle = '#ffffff';
      ctx.fillRect(0, 0, w, h);
      ctx.drawImage(img, 0, 0, w, h);
      resolve(c.toDataURL('image/png'));
    };
    img.onerror = () => reject(new Error('svg raster failed'));
    img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(xml);
  });
}

async function captureScreenshot() {
  const stage = $('#stage');
  if (!stage) return null;
  const svg = stage.querySelector('.pod-share-body svg');
  if (svg) {
    const clone = svg.cloneNode(true);
    for (const img of clone.querySelectorAll('image')) {
      const href = img.getAttribute('href') || img.getAttributeNS('http://www.w3.org/1999/xlink', 'href');
      if (href && !href.startsWith('data:')) {
        const abs = new URL(href, state.assetsBaseUrl || state.sceneBaseUrl || window.location.href).toString();
        const du = await toDataUrl(abs);
        if (du) {
          img.setAttribute('href', du);
          img.setAttributeNS('http://www.w3.org/1999/xlink', 'href', du);
        }
      }
    }
    const vb = (svg.getAttribute('viewBox') || '0 0 100 100').split(/\s+/).map(Number);
    const W = Math.max(2, Math.round(vb[2]) || 1280);
    const H = Math.max(2, Math.round(vb[3]) || 906);
    clone.setAttribute('width', W);
    clone.setAttribute('height', H);
    const xml = new XMLSerializer().serializeToString(clone);
    return rasterizeSvgMarkup(xml, W, H);
  }
  const video = [...stage.querySelectorAll('video')].find(v => v.readyState >= 2 && v.videoWidth > 0);
  if (video) {
    const c = document.createElement('canvas');
    c.width = video.videoWidth;
    c.height = video.videoHeight;
    c.getContext('2d').drawImage(video, 0, 0);
    return c.toDataURL('image/png');
  }
  return null;
}

function downloadDataUrl(dataUrl, name) {
  const a = document.createElement('a');
  a.href = dataUrl;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
}

// ---------------------------------------------------------------- resume position

function resumeKeyFor() {
  try {
    const base = state.sceneBaseUrl ? state.sceneBaseUrl.pathname : (location.pathname + location.search);
    return 'c2mp4.resume:' + base;
  } catch (_) { return null; }
}

function saveResumeThrottled(tMs, force = false) {
  const key = resumeKeyFor();
  if (!key) return;
  const now = performance.now();
  if (!force && now - _hud.resumeT < 5000) return;
  _hud.resumeT = now;
  try {
    localStorage.setItem(key, JSON.stringify({ t: Math.round(tMs), dur: state.durationMs, at: Date.now() }));
  } catch (_) { /* private mode / disabled storage */ }
  saveCourseProgress(tMs, force);
}

let _pendingResumeT = 0;

function maybeShowResume() {
  const u = state.ui;
  const key = resumeKeyFor();
  if (!key || !u.resumeChip) return;
  let rec = null;
  try { rec = JSON.parse(localStorage.getItem(key) || 'null'); } catch (_) { /* ignore */ }
  if (!rec || !rec.t) return;
  if (rec.t < 20000 || (state.durationMs && rec.t > state.durationMs - 30000)) return;
  _pendingResumeT = rec.t;
  if (u.resumeAt) u.resumeAt.textContent = fmtT(rec.t);
  u.resumeChip.classList.remove('hidden');
}

// ---------------------------------------------------------------- course pack (v12)
// Episodes + course identity arrive via window.__C2MP4_BOOT__ (written by
// `connect2mp4.py course`). Watch progress goes to canonical per-course keys
// the shelf page reads back: c2mp4.course:progress:<courseId>:<NN>

const _courseHud = { savedT: -1e9, endShown: false };

function courseEpisodes() {
  return (state.course && state.course.episodes) || null;
}

function courseProgressKey(epN) {
  if (!state.course || !state.course.id) return null;
  return `c2mp4.course:progress:${state.course.id}:${String(epN).padStart(2, '0')}`;
}

function saveCourseProgress(tMs, force = false) {
  if (!state.course || state.captureMode) return;
  const key = courseProgressKey(state.course.episode);
  if (!key) return;
  const now = performance.now();
  if (!force && now - _courseHud.savedT < 5000) return;
  _courseHud.savedT = now;
  const dur = state.durationMs || 0;
  const clamped = Math.max(0, Math.min(tMs, dur));
  const done = dur > 0 && clamped >= dur - 60000;
  try {
    localStorage.setItem(key, JSON.stringify({
      t: Math.round(clamped), dur: Math.round(dur), done, at: Date.now(),
    }));
  } catch (_) { /* storage disabled */ }
}

function goToEpisode(delta) {
  const eps = courseEpisodes();
  if (!eps) return;
  const cur = state.course.episode || 1;
  const target = cur + delta;
  if (target < 1 || target > eps.length) {
    showToast(delta > 0 ? t('last_ep') : t('first_ep'), 'info', 'check');
    return;
  }
  saveCourseProgress(state.currentMs, true);
  const ep = eps[target - 1];
  if (!ep || !ep.url) return;
  const sep = String(ep.url).includes('?') ? '&' : '?';
  window.location.href = `${ep.url}${sep}autoplay=1`;
}

function updateCourseNav() {
  const u = state.ui;
  if (!u.courseWrap) return;
  const eps = courseEpisodes();
  if (!eps) { u.courseWrap.classList.add('hidden'); return; }
  u.courseWrap.classList.remove('hidden');
  const cur = state.course.episode || 1;
  if (u.coursePos) u.coursePos.textContent = `${num(cur)} / ${num(eps.length)}`;
  const prev = eps[cur - 2], next = eps[cur];
  if (u.coursePrev) {
    u.coursePrev.disabled = cur <= 1;
    if (prev) u.coursePrev.title = t('ep_prev_tip', { t: prev.title || t('episode_word') + ' ' + num(prev.n) });
  }
  if (u.courseNext) {
    u.courseNext.disabled = cur >= eps.length;
    if (next) u.courseNext.title = t('ep_next_tip', { t: next.title || t('episode_word') + ' ' + num(next.n) });
  }
}

function showNextEpisodePrompt() {
  const chip = state.ui && state.ui.nextEpChip;
  if (!chip || _courseHud.endShown) return;
  const eps = courseEpisodes();
  if (!eps) return;
  _courseHud.endShown = true;
  const next = eps[state.course.episode]; // 1-based current -> next lives at index `episode`
  if (!next) {
    showToast(t('course_complete'), 'ok', 'check');
    return;
  }
  const tEl = chip.querySelector('#next-ep-title');
  const img = chip.querySelector('#next-ep-poster');
  if (tEl) tEl.textContent = next.title || `${t('episode_word')} ${num(next.n)}`;
  if (img) {
    if (next.poster) { img.src = next.poster; img.hidden = false; }
    else { img.removeAttribute('src'); img.hidden = true; }
  }
  chip.classList.remove('hidden');
}

function hideNextEpisodePrompt() {
  const chip = state.ui && state.ui.nextEpChip;
  if (chip) chip.classList.add('hidden');
  _courseHud.endShown = false;
}

// ---------------------------------------------------------------- cinema mode

function setCinema(on) {
  state.cinema = !!on;
  document.body.classList.toggle('cinema', state.cinema);
  const u = state.ui;
  if (u.cinemaBtn) u.cinemaBtn.classList.toggle('active', state.cinema);
  if (state.cinema && u.drawer && !u.drawer.classList.contains('hidden')) {
    u.drawer.classList.add('hidden');
    if (u.drawerToggleBtn) u.drawerToggleBtn.classList.remove('active');
  }
  updateStageScale();
  bumpAutohide();
}

function bumpAutohide() {
  document.body.classList.remove('ui-hidden');
  if (state.autohideTimer) { clearTimeout(state.autohideTimer); state.autohideTimer = null; }
  const drawerOpen = state.ui.drawer && !state.ui.drawer.classList.contains('hidden');
  const sourceOpen = state.ui.sourceBar && !state.ui.sourceBar.classList.contains('hidden');
  const hideable = (state.cinema || document.fullscreenElement) && state.playing
    && !state.paletteOpen && !state.statsOpen && !state.exportOpen && !state.podMenuOpen
    && !drawerOpen && !sourceOpen;
  if (hideable) {
    state.autohideTimer = setTimeout(() => document.body.classList.add('ui-hidden'), 2600);
  }
}

// ---------------------------------------------------------------- room theme

const ROOM_THEMES = ['studio', 'faithful'];

function applyRoomTheme(name) {
  if (!ROOM_THEMES.includes(name) || name === state.roomTheme) return;
  state.roomTheme = name;
  const link = document.getElementById('mode-stylesheet');
  if (link) link.href = `modes/${name}.css`;
  document.body.dataset.room = name;
  // Existing share svgs restyle live (their palette is room-class-scoped);
  // no re-render/seek needed.
  for (const svg of document.querySelectorAll('.pod-share-body svg.room-studio, .pod-share-body svg.room-faithful')) {
    svg.classList.toggle('room-studio', name === 'studio');
    svg.classList.toggle('room-faithful', name === 'faithful');
  }
  const btn = state.ui && state.ui.themeBtn;
  if (btn) {
    btn.classList.toggle('active', name !== 'studio');
    btn.title = t('room_toast', { n: themeLabel(name) });
  }
}

function toggleRoomTheme() {
  if (state.captureMode) return;
  const next = state.roomTheme === 'studio' ? 'faithful' : 'studio';
  applyRoomTheme(next);
  try { localStorage.setItem('c2mp4.room', next); } catch (_) { /* private mode */ }
  showToast(t('room_toast_short', { n: themeLabel(next) }), 'ok', 'check');
}

// ---------------------------------------------------------------- v11 session preferences
// One persistent settings blob for everything the user configures about the
// PLAYER and the SESSION LAYOUT: pod text sizes / spacing, attendee icons,
// dark whiteboard, clean (hidden) interface. Saved to localStorage under
// 'c2mp4.prefs' and restored on every boot until changed again.
// Capture mode NEVER reads storage or applies pref classes - MP4 renders
// stay deterministic (an explicit ?board=dark URL param is honored there).

const POD_PREFS_KEY = 'c2mp4.prefs';
const BOARD_DARK_FILTER = 'invert(0.915) hue-rotate(180deg)';
const DEFAULT_PREFS = {
  board: 'light',                                     // whiteboard surface: light | dark
  chat: { size: 'native', spacing: 'native', colors: true, times: false },
  att:  { size: 'native', spacing: 'native', icons: true, count: true },
  uiClean: false,
};
const VALID_PREFS = {
  size: ['native', 'xs', 's', 'm', 'l', 'xl'],
  spacing: ['native', 'c', 'n', 'r'],
};

function boardDark() {
  return !!(state.prefs && state.prefs.board === 'dark');
}

function loadPrefs() {
  const d = JSON.parse(JSON.stringify(DEFAULT_PREFS));
  try {
    const raw = JSON.parse(localStorage.getItem(POD_PREFS_KEY) || 'null');
    if (raw && typeof raw === 'object') {
      if (raw.board === 'dark' || raw.board === 'light') d.board = raw.board;
      for (const grp of ['chat', 'att']) {
        if (raw[grp] && typeof raw[grp] === 'object') {
          if (VALID_PREFS.size.includes(raw[grp].size)) d[grp].size = raw[grp].size;
          if (VALID_PREFS.spacing.includes(raw[grp].spacing)) d[grp].spacing = raw[grp].spacing;
          if (typeof raw[grp].colors === 'boolean') d[grp].colors = raw[grp].colors;
          if (typeof raw[grp].times === 'boolean') d[grp].times = raw[grp].times;
          if (typeof raw[grp].icons === 'boolean') d[grp].icons = raw[grp].icons;
          if (typeof raw[grp].count === 'boolean') d[grp].count = raw[grp].count;
        }
      }
      if (typeof raw.uiClean === 'boolean') d.uiClean = raw.uiClean;
    }
  } catch (_) { /* private mode / disabled storage */ }
  state.prefs = d;
}

function savePrefs() {
  if (!state.prefs) return;
  try { localStorage.setItem(POD_PREFS_KEY, JSON.stringify(state.prefs)); } catch (_) { /* private mode */ }
}

function applyBoardToSvgs() {
  // The dark-board filter lives on a per-render <g> inside each share svg
  // (see renderShareContent), so a board toggle re-renders the frame instead
  // of patching existing nodes. Kept as an explicit no-arg hook.
}

// Push the whole preference set onto the document (body classes only - the
// CSS layer in player.css is scoped to body.viewer-mode so capture frames
// never change). Every value except att.count is instant CSS; att.count
// needs a pod re-render (title text) which the callers trigger.
function applyPrefs() {
  if (state.captureMode || !state.prefs) return;
  const cl = document.body.classList;
  for (const name of [...cl]) {
    if (/^(pchat-|patt-|prefs-)/.test(name)) cl.remove(name);
  }
  if (state.prefs.chat.size !== 'native') cl.add(`pchat-fs-${state.prefs.chat.size}`);
  if (state.prefs.chat.spacing !== 'native') cl.add(`pchat-sp-${state.prefs.chat.spacing}`);
  if (!state.prefs.chat.colors) cl.add('prefs-chat-plain');
  if (state.prefs.chat.times) cl.add('prefs-chat-times');
  if (state.prefs.att.size !== 'native') cl.add(`patt-fs-${state.prefs.att.size}`);
  if (state.prefs.att.spacing !== 'native') cl.add(`patt-sp-${state.prefs.att.spacing}`);
  if (state.prefs.att.icons) cl.add('prefs-att-icons');
  cl.toggle('prefs-board-dark', state.prefs.board === 'dark');
  cl.toggle('ui-clean', !!state.prefs.uiClean);
  applyBoardToSvgs();
  updateBoardBtn();
  updateHideuiBtn();
}

function updateBoardBtn() {
  const u = state.ui;
  if (!u.boardBtn) return;
  const dark = boardDark();
  u.boardBtn.classList.toggle('active', dark);
  u.boardBtn.title = dark ? t('wb_dark_tip') : t('wb_light_tip');
}

function updateHideuiBtn() {
  const u = state.ui;
  if (u.hideuiBtn && state.prefs) u.hideuiBtn.classList.toggle('active', !!state.prefs.uiClean);
}

function setBoardTheme(v, { toast = true } = {}) {
  if (state.captureMode || !state.prefs) return;
  const next = v === 'dark' ? 'dark' : 'light';
  if (state.prefs.board === next) return;
  state.prefs.board = next;
  savePrefs();
  applyPrefs();
  // Rebuild the current frame so the letterbox hatch (inline style) follows.
  if (state.scene) renderAt(state.currentMs, false);
  if (toast) showToast(next === 'dark' ? t('wb_dark') : t('wb_light'), 'ok', 'board');
}

function toggleBoardDark() {
  if (!state.prefs) return;
  setBoardTheme(state.prefs.board === 'dark' ? 'light' : 'dark');
}

// Clean interface: hide ALL player chrome (header, seekbar, transport,
// drawer) until toggled back with H / the floating restore pill.
function setUiClean(on, { toast = true } = {}) {
  if (state.captureMode || !state.prefs) return;
  state.prefs.uiClean = !!on;
  savePrefs();
  document.body.classList.toggle('ui-clean', !!on);
  updateHideuiBtn();
  if (on && toast) showToast(t('ui_hidden'), 'info', 'eye-off');
  updateStageScale();
  bumpAutohide();
}

function toggleUiClean() {
  if (!state.prefs) return;
  setUiClean(!state.prefs.uiClean, { toast: !state.prefs.uiClean });
}

// ---------------------------------------------------------------- v11 pod settings menu
// The gear at the inline end of a pod title opens this floating menu.
// One shared element (#pod-menu), rebuilt per pod kind.

function podMenuModel(podKey) {
  if (!state.scene || !state.scene.pods[podKey]) return null;
  const type = state.scene.pods[podKey].podType;
  if (type === 'FtChat') return { kind: 'chat' };
  if (type === 'FtPeopleList') return { kind: 'att' };
  if (type === 'FtContent') return { kind: 'board' };
  return null;
}

function pmSeg(set, options, current) {
  return `<div class="pm-seg" data-set="${set}">${options.map(o =>
    `<button type="button" data-v="${o.v}" class="${o.v === current ? 'sel' : ''}" title="${o.tip || o.label}">${o.label}</button>`).join('')}</div>`;
}

function pmRow(set, label, on) {
  return `<button type="button" class="pm-row ${on ? 'on' : ''}" data-set="${set}" data-on="${on ? 1 : 0}">`
    + `<span>${label}</span>${iconSvg('check')}</button>`;
}

function pmNativeNote(p) {
  return (p === 'native') ? `<div class="pm-note">${t('pm_native_note')}</div>` : '';
}

function buildPodMenuHtml(kind) {
  const p = state.prefs;
  if (!p) return '';
  const head = {
    chat: ['chat', t('pm_chat_head')],
    att: ['users', t('pm_att_head')],
    board: ['board', t('pm_board_head')],
  }[kind];
  let body = '';
  if (kind === 'chat') {
    body = `
      <div class="pm-group"><div class="pm-label">${t('pm_text_size')}</div>
        ${pmSeg('chat.size', [
          { v: 'xs', label: 'XS' }, { v: 's', label: 'S' }, { v: 'm', label: 'M' },
          { v: 'l', label: 'L' }, { v: 'xl', label: 'XL' },
        ], p.chat.size)}${pmNativeNote(p.chat.size)}</div>
      <div class="pm-group"><div class="pm-label">${t('pm_line_spacing')}</div>
        ${pmSeg('chat.spacing', [
          { v: 'c', label: t('pm_tight') }, { v: 'n', label: t('pm_normal') }, { v: 'r', label: t('pm_roomy') },
        ], p.chat.spacing)}${pmNativeNote(p.chat.spacing)}</div>
      <div class="pm-group">
        ${pmRow('chat.colors', t('pm_sender_colors'), p.chat.colors)}
        ${pmRow('chat.times', t('pm_msg_times'), p.chat.times)}
      </div>`;
  } else if (kind === 'att') {
    body = `
      <div class="pm-group"><div class="pm-label">${t('pm_text_size')}</div>
        ${pmSeg('att.size', [
          { v: 'xs', label: 'XS' }, { v: 's', label: 'S' }, { v: 'm', label: 'M' },
          { v: 'l', label: 'L' }, { v: 'xl', label: 'XL' },
        ], p.att.size)}${pmNativeNote(p.att.size)}</div>
      <div class="pm-group"><div class="pm-label">${t('pm_row_spacing')}</div>
        ${pmSeg('att.spacing', [
          { v: 'c', label: t('pm_tight') }, { v: 'n', label: t('pm_normal') }, { v: 'r', label: t('pm_roomy') },
        ], p.att.spacing)}${pmNativeNote(p.att.spacing)}</div>
      <div class="pm-group">
        ${pmRow('att.icons', t('pm_part_icons'), p.att.icons)}
        ${pmRow('att.count', t('pm_count_title'), p.att.count)}
      </div>`;
  } else {
    body = `
      <div class="pm-group"><div class="pm-label">${t('pm_board_theme')}</div>
        ${pmSeg('board', [
          { v: 'light', label: t('pm_light'), tip: t('pm_light_tip') },
          { v: 'dark', label: t('pm_dark'), tip: t('pm_dark_tip') },
        ], p.board)}</div>
      <div class="pm-note">${t('pm_board_note')}</div>`;
  }
  return `
    <div class="pm-head">${iconSvg(head[0])}<span>${head[1]}</span></div>
    ${body}
    <div class="pm-foot"><span>${t('pm_saved_note')}</span>
      <button type="button" class="chip-btn" data-pm-reset>${t('pm_reset')}</button></div>`;
}

function refreshPodMenu() {
  const u = state.ui;
  if (!u.podMenu || !state.podMenuOpen || !state.podMenuKey) return;
  const model = podMenuModel(state.podMenuKey);
  if (!model) { closePodMenu(); return; }
  u.podMenu.innerHTML = buildPodMenuHtml(model.kind);
}

function openPodMenu(podKey, anchor) {
  if (state.captureMode || !state.scene || !state.prefs) return;
  const model = podMenuModel(podKey);
  if (!model) { showToast(t('pod_no_settings'), 'info', 'sliders'); return; }
  const u = state.ui;
  if (!u.podMenu) return;
  u.podMenu.innerHTML = buildPodMenuHtml(model.kind);
  u.podMenu.classList.remove('hidden');
  state.podMenuOpen = true;
  state.podMenuKey = podKey;
  const r = anchor.getBoundingClientRect();
  const mw = u.podMenu.offsetWidth || 230;
  const mh = u.podMenu.offsetHeight || 200;
  let x = r.left - mw - 6;              // RTL titles put the gear on the left
  if (x < 8) x = r.right + 6;
  if (x + mw > window.innerWidth - 8) x = window.innerWidth - mw - 8;
  let y = r.bottom + 6;
  if (y + mh > window.innerHeight - 8) y = Math.max(8, r.top - mh - 6);
  u.podMenu.style.left = `${Math.max(8, Math.round(x))}px`;
  u.podMenu.style.top = `${Math.max(8, Math.round(y))}px`;
}

function closePodMenu() {
  const u = state.ui;
  if (u.podMenu) u.podMenu.classList.add('hidden');
  state.podMenuOpen = false;
  state.podMenuKey = null;
}

function togglePodMenu(podKey, anchor) {
  if (state.podMenuOpen && state.podMenuKey === podKey) closePodMenu();
  else openPodMenu(podKey, anchor);
}

function applyPodMenuSet(set, v) {
  const p = state.prefs;
  if (!p) return;
  const needsRender = set === 'att.count';
  if (set === 'board') {
    setBoardTheme(v, { toast: false });
  } else if (set.startsWith('chat.')) {
    const k = set.slice(5);
    if (k === 'size' || k === 'spacing') p.chat[k] = v;
    else p.chat[k] = v === '1';
  } else if (set.startsWith('att.')) {
    const k = set.slice(4);
    if (k === 'size' || k === 'spacing') p.att[k] = v;
    else p.att[k] = v === '1';
  }
  savePrefs();
  applyPrefs();
  refreshPodMenu();
  if (needsRender && state.scene) renderAt(state.currentMs, false);
}

function resetPodMenuGroup(kind) {
  const p = state.prefs;
  if (!p) return;
  if (kind === 'chat') Object.assign(p.chat, JSON.parse(JSON.stringify(DEFAULT_PREFS.chat)));
  else if (kind === 'att') Object.assign(p.att, JSON.parse(JSON.stringify(DEFAULT_PREFS.att)));
  else p.board = DEFAULT_PREFS.board;
  savePrefs();
  applyPrefs();
  refreshPodMenu();
  if (kind !== 'board' && state.scene) renderAt(state.currentMs, false);
  showToast(t('pod_reset'), 'info', 'sliders');
}

// ---------------------------------------------------------------- export center
// Configure + run (or plan) a real render of THIS session: MP4/MKV/FLV/WebM/
// M4A/MP3/GIF. When the player is served by `connect2mp4.py play` the Export
// API (cli/export_api.py) runs the same 5-stage pipeline as `render` and the
// file downloads straight from the player; anywhere else the modal produces
// the exact CLI commands / .sh / .bat so nothing is ever a fake button.

const EXPORT_FORMATS = [
  { id: 'mp4',  name: 'MP4',  ext: 'mp4',  kind: 'video', badge: 'rec' },
  { id: 'mkv',  name: 'MKV',  ext: 'mkv',  kind: 'video' },
  { id: 'flv',  name: 'FLV',  ext: 'flv',  kind: 'video' },
  { id: 'webm', name: 'WebM', ext: 'webm', kind: 'video' },
  { id: 'm4a',  name: 'M4A',  ext: 'm4a',  kind: 'audio' },
  { id: 'mp3',  name: 'MP3',  ext: 'mp3',  kind: 'audio' },
  { id: 'gif',  name: 'GIF',  ext: 'gif',  kind: 'video' },
];
// per-language format subtitles + tooltips (v16 - dedicated fa/en, no mixing)
const EXPORT_TEXT = {
  fa: {
    mp4:  { sub: 'H.264 + AAC',              tip: 'پوشه‌ی همگانی — پیشنهاد می‌شود' },
    mkv:  { sub: 'H.264 + AAC',              tip: 'Matroska — برای آرشیو عالی است' },
    flv:  { sub: 'H.264 + AAC · قدیمی',      tip: 'خط لوله‌ی دوران Flash' },
    webm: { sub: 'VP9 + Opus',               tip: 'پوشه‌ی باز (تبدیل‌شده)' },
    m4a:  { sub: 'فقط صدا · AAC',            tip: 'فقط صدای میکس‌شده‌ی جلسه — سریع' },
    mp3:  { sub: 'فقط صدا · همگانی',         tip: 'واقعاً همه‌جا پخش می‌شود' },
    gif:  { sub: 'بی‌صدا · بریده‌ی ≤۶۰ ثانیه', tip: 'GIF متحرک — فقط لحظه‌های کوتاه' },
  },
  en: {
    mp4:  { sub: 'H.264 + AAC',              tip: 'Universal container - recommended' },
    mkv:  { sub: 'H.264 + AAC',              tip: 'Matroska - great for archiving' },
    flv:  { sub: 'H.264 + AAC · legacy',     tip: 'Flash-era pipelines' },
    webm: { sub: 'VP9 + Opus',               tip: 'Open container (transcoded)' },
    m4a:  { sub: 'audio only · AAC',         tip: 'Just the mixed session audio - fast' },
    mp3:  { sub: 'audio only · universal',   tip: 'Plays literally everywhere' },
    gif:  { sub: 'silent · ≤60s clip',       tip: 'Animated GIF - short moments only' },
  },
};
function fmtText(id) { return (EXPORT_TEXT[_lang] || EXPORT_TEXT.fa)[id] || EXPORT_TEXT.fa[id]; }
function fmtBadge(b) { return b === 'rec' ? t('fmt_badge_rec') : b; }
function qLabel(id) { return t('exp_q_' + id); }
const EXPORT_FPS_OPTIONS = [5, 10, 15, 24];
const EXPORT_QUALITY_OPTIONS = [
  { id: 'high' },
  { id: 'balanced' },
  { id: 'fast' },
];
const EXPORT_GIF_MAX_MS = 60000;
const EXPORT_KBPS = { 5: 340, 10: 560, 15: 820, 24: 1300 }; // h264 1280x906 slide-style content
const EXPORT_Q_MULT = { high: 1.3, balanced: 1.0, fast: 0.72 };

const exportPrefs = {
  format: 'mp4', range: 'full', fps: 10, quality: 'balanced',
  mode: 'as-watched', customStart: '', customEnd: '',
};
let exportDomReady = false;
let exportServerInfo = null;
let exportPingDone = false;
let exportJobState = null;
let exportPollTimer = null;

function exportLoadPrefs() {
  try {
    const raw = JSON.parse(localStorage.getItem('c2mp4.export') || 'null');
    if (raw && typeof raw === 'object') Object.assign(exportPrefs, raw);
  } catch (_) { /* private mode */ }
  if (!EXPORT_FORMATS.some(f => f.id === exportPrefs.format)) exportPrefs.format = 'mp4';
  if (!EXPORT_FPS_OPTIONS.includes(Number(exportPrefs.fps))) exportPrefs.fps = 10;
  exportPrefs.fps = Number(exportPrefs.fps);
  if (!EXPORT_QUALITY_OPTIONS.some(o => o.id === exportPrefs.quality)) exportPrefs.quality = 'balanced';
  if (!['full', 'share', 'custom'].includes(exportPrefs.range)) exportPrefs.range = 'full';
  if (!['as-watched', 'faithful', 'studio'].includes(exportPrefs.mode)) exportPrefs.mode = 'as-watched';
}

function exportSavePrefs() {
  try { localStorage.setItem('c2mp4.export', JSON.stringify(exportPrefs)); } catch (_) { /* private mode */ }
}

function parseTimeToMs(v) {
  const s = String(v || '').trim().toLowerCase();
  if (!s) return NaN;
  const mMs = s.match(/^(\d+(?:\.\d+)?)ms$/);
  if (mMs) return Math.round(Number(mMs[1]));
  if (s.includes(':')) {
    const parts = s.split(':');
    if (parts.length < 2 || parts.length > 3) return NaN;
    let total = 0;
    for (const p of parts) {
      if (!/^\d+(?:\.\d+)?$/.test(p.trim())) return NaN;
      total = total * 60 + Number(p);
    }
    return Math.round(total * 1000);
  }
  if (!/^\d+(?:\.\d+)?$/.test(s)) return NaN;
  return Math.round(Number(s) * 1000);
}

function humanSize(bytes) {
  const b = Number(bytes) || 0;
  if (b <= 0) return '0 MB';
  if (b < 1024 * 1024) return `${Math.max(1, Math.round(b / 1024))} KB`;
  if (b < 1024 ** 3) return `${(b / 1024 ** 2).toFixed(b < 100 * 1024 * 1024 ? 1 : 0)} MB`;
  return `${(b / 1024 ** 3).toFixed(2)} GB`;
}

function exportWindow() {
  const dur = state.durationMs || 0;
  if (exportPrefs.range === 'custom') {
    const s = parseTimeToMs(exportPrefs.customStart);
    const e = parseTimeToMs(exportPrefs.customEnd);
    const start = isNaN(s) ? 0 : Math.max(0, Math.min(s, dur));
    const end = isNaN(e) ? dur : Math.min(dur, Math.max(0, e));
    const valid = !isNaN(s) && !isNaN(e) && end - start >= 250;
    return { start, end, dur: Math.max(0, end - start), valid, custom: true };
  }
  if (exportPrefs.range === 'share') {
    const seg = segAt(state.currentMs);
    if (seg && seg.t1 - seg.t0 >= 250) return { start: seg.t0, end: seg.t1, dur: seg.t1 - seg.t0, valid: true };
    return { start: 0, end: dur, dur, valid: true, shareFallback: true };
  }
  return { start: 0, end: dur, dur, valid: true };
}

function exportEstimateBytes(fmt, durMs, fps, quality) {
  const sec = Math.max(0, durMs || 0) / 1000;
  if (fmt === 'gif') return sec * 300 * 1024;
  if (fmt === 'mp3') return sec * 160 / 8 * 1024;
  if (fmt === 'm4a') return sec * 128 / 8 * 1024;
  let kbps = (EXPORT_KBPS[fps] || 560) * (EXPORT_Q_MULT[quality] || 1);
  if (fmt === 'webm') kbps *= 0.85;
  return sec * (kbps + 64) / 8 * 1024;
}

function exportOutputBase(win) {
  const title = (state.ui.sessionTitle && state.ui.sessionTitle.textContent) || 'session';
  const slug = String(title).replace(/[^\w-]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 48) || 'session';
  let tag = 'full';
  if (exportPrefs.range !== 'full') {
    const p = n => String(n).padStart(2, '0');
    const h = ms => { ms = Math.max(0, ms | 0); return `${p(Math.floor(ms / 3600000))}-${p(Math.floor(ms / 60000) % 60)}-${p(Math.floor(ms / 1000) % 60)}`; };
    tag = `${h(win.start)}_${h(win.end)}`;
  }
  const fmt = EXPORT_FORMATS.find(f => f.id === exportPrefs.format) || EXPORT_FORMATS[0];
  return `${slug}__${tag}.${fmt.ext}`;
}

function exportResolvedMode() {
  return exportPrefs.mode === 'as-watched' ? (state.roomTheme || 'studio') : exportPrefs.mode;
}

function buildExportPlan() {
  const win = exportWindow();
  const finalName = exportOutputBase(win);
  const needsMp4Stage = ['webm', 'm4a', 'mp3', 'gif'].includes(exportPrefs.format);
  const cliRenderName = needsMp4Stage ? finalName.replace(/\.[a-z0-9]+$/i, '.mp4') : finalName;
  const target = (exportServerInfo && exportServerInfo.archive_basename) || 'recording.zip';
  const py = /win/i.test(navigator.platform || '') ? 'python' : 'python3';
  const shq = s => /[^\w.-]/.test(s) ? `"${s}"` : s;

  const args = ['render', shq(target), shq(cliRenderName), '--fps', String(exportPrefs.fps)];
  if (win.start > 0) args.push('--start-ms', String(Math.round(win.start)));
  if (exportPrefs.range !== 'full') args.push('--end-ms', String(Math.round(win.end)));
  args.push('--mode', exportResolvedMode());
  if (exportPrefs.quality === 'high') args.push('--x264-crf', '19', '--x264-preset', 'medium');
  if (exportPrefs.quality === 'fast') args.push('--x264-crf', '27', '--x264-preset', 'veryfast');

  const lines = [`${py} connect2mp4.py ${args.join(' ')}`];
  if (exportPrefs.format === 'webm') {
    lines.push(`ffmpeg -i ${shq(cliRenderName)} -c:v libvpx-vp9 -crf 30 -b:v 0 -deadline realtime -cpu-used 8 -row-mt 1 -c:a libopus -b:a 96k ${shq(finalName)}`);
  } else if (exportPrefs.format === 'm4a') {
    lines.push(`ffmpeg -i ${shq(cliRenderName)} -vn -c:a aac -b:a 128k ${shq(finalName)}`);
  } else if (exportPrefs.format === 'mp3') {
    lines.push(`ffmpeg -i ${shq(cliRenderName)} -vn -c:a libmp3lame -q:a 3 ${shq(finalName)}`);
  } else if (exportPrefs.format === 'gif') {
    const t = Math.min(60, Math.max(1, Math.round(win.dur / 1000)));
    lines.push(`ffmpeg -t ${t} -i ${shq(cliRenderName)} -filter_complex "fps=12,scale='min(720,iw)':-2:flags=lanczos,split[a][b];[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=4" -loop 0 ${shq(finalName)}`);
  }
  return { lines, finalName, cliRenderName, target, win };
}

function exportServerCanRun() {
  if (!exportServerInfo || !exportServerInfo.ok) return false;
  const t = exportServerInfo.tools || {};
  if (!t.ffmpeg) return false;
  const fmt = EXPORT_FORMATS.find(f => f.id === exportPrefs.format) || EXPORT_FORMATS[0];
  if (fmt.kind === 'video' && exportPrefs.format !== 'gif' && !(t.node && t.playwright)) return false;
  return true;
}

function ensureExportDom() {
  if (exportDomReady) return;
  const u = state.ui;
  const body = u.exportBody;
  const fmtHtml = EXPORT_FORMATS.map(f => {
    const xt = fmtText(f.id);
    return `
    <button type="button" class="exp-fmt" data-fmt="${f.id}" title="${escapeHtml(xt.tip)}">
      <span class="fmt-name">${f.name}${iconSvg('check')}</span>
      <span class="fmt-sub">${escapeHtml(xt.sub)}</span>
      ${f.badge ? `<span class="fmt-badge">${escapeHtml(fmtBadge(f.badge))}</span>` : ''}
    </button>`;
  }).join('');
  body.innerHTML = `
    <div class="exp-section">
      <div class="sg-title">${t('exp_format')}</div>
      <div class="exp-formats" id="export-formats">${fmtHtml}</div>
    </div>
    <div class="exp-cols">
      <div class="exp-section">
        <div class="sg-title">${t('exp_range')}</div>
        <div class="seg-control" id="export-range">
          <button type="button" data-range="full">${t('exp_full')}</button>
          <button type="button" data-range="share">${t('exp_share')}</button>
          <button type="button" data-range="custom">${t('exp_custom')}</button>
        </div>
        <div class="exp-custom hidden" id="export-custom-row">
          <input type="text" class="exp-time" id="export-t0" placeholder="00:00" spellcheck="false" aria-label="${t('exp_frame_rate')}">
          <span class="exp-dash">\u2192</span>
          <input type="text" class="exp-time" id="export-t1" placeholder="end" spellcheck="false" aria-label="${t('exp_room_look')}">
          <button type="button" class="chip-btn" id="export-playhead-btn" title="${t('exp_use_playhead')}">${t('exp_use_playhead')}</button>
        </div>
        <div class="exp-note" id="export-range-note"></div>
      </div>
      <div class="exp-section">
        <div class="sg-title">${t('exp_options')}</div>
        <div class="exp-opts">
          <label class="exp-opt"><span>${t('exp_frame_rate')}</span>
            <select class="exp-select" id="export-fps">${EXPORT_FPS_OPTIONS.map(v => `<option value="${v}"${v === exportPrefs.fps ? ' selected' : ''}>${num(v)} ${t('exp_fps_unit')}</option>`).join('')}</select>
          </label>
          <label class="exp-opt"><span>${t('exp_quality')}</span>
            <select class="exp-select" id="export-quality">${EXPORT_QUALITY_OPTIONS.map(o => `<option value="${o.id}"${o.id === exportPrefs.quality ? ' selected' : ''}>${qLabel(o.id)}</option>`).join('')}</select>
          </label>
          <label class="exp-opt"><span>${t('exp_room_look')}</span>
            <select class="exp-select" id="export-mode">
              <option value="as-watched">${t('exp_m_watched')}</option>
              <option value="faithful">${t('exp_m_faithful')}</option>
              <option value="studio">${t('exp_m_studio')}</option>
            </select>
          </label>
        </div>
      </div>
    </div>
    <div class="exp-summary" id="export-summary"></div>
    <div class="exp-section">
      <div class="sg-title">${t('exp_command')}</div>
      <pre class="exp-cmd-box" id="export-cmd"></pre>
    </div>`;

  $('#export-mode').value = exportPrefs.mode;

  body.querySelector('#export-formats').addEventListener('click', e => {
    const b = e.target.closest('[data-fmt]');
    if (!b || b.disabled) return;
    exportPrefs.format = b.dataset.fmt;
    exportSavePrefs();
    refreshExportUI();
  });
  body.querySelector('#export-range').addEventListener('click', e => {
    const b = e.target.closest('[data-range]');
    if (!b) return;
    exportPrefs.range = b.dataset.range;
    if (exportPrefs.range === 'custom' && !exportPrefs.customStart && !exportPrefs.customEnd) {
      exportPrefs.customStart = fmtHms(state.currentMs);
      exportPrefs.customEnd = fmtHms(Math.min(state.durationMs, state.currentMs + 300000));
    }
    exportSavePrefs();
    refreshExportUI();
  });
  const t0 = $('#export-t0');
  const t1 = $('#export-t1');
  t0.addEventListener('input', () => { exportPrefs.customStart = t0.value; exportSavePrefs(); refreshExportUI(); });
  t1.addEventListener('input', () => { exportPrefs.customEnd = t1.value; exportSavePrefs(); refreshExportUI(); });
  $('#export-playhead-btn').addEventListener('click', () => {
    exportPrefs.customStart = fmtHms(state.currentMs);
    exportSavePrefs();
    refreshExportUI();
  });
  $('#export-fps').addEventListener('change', e => { exportPrefs.fps = Number(e.target.value); exportSavePrefs(); refreshExportUI(); });
  $('#export-quality').addEventListener('change', e => { exportPrefs.quality = e.target.value; exportSavePrefs(); refreshExportUI(); });
  $('#export-mode').addEventListener('change', e => { exportPrefs.mode = e.target.value; exportSavePrefs(); refreshExportUI(); });

  exportDomReady = true;
}

function refreshExportUI() {
  if (!exportDomReady || !state.scene) return;
  const u = state.ui;
  const win = exportWindow();
  const tooLongForGif = win.dur > EXPORT_GIF_MAX_MS;

  for (const b of u.exportBody.querySelectorAll('[data-fmt]')) {
    b.disabled = b.dataset.fmt === 'gif' && tooLongForGif;
    b.classList.toggle('sel', b.dataset.fmt === exportPrefs.format);
  }
  for (const b of u.exportBody.querySelectorAll('[data-range]')) {
    b.classList.toggle('sel', b.dataset.range === exportPrefs.range);
  }
  $('#export-custom-row').classList.toggle('hidden', exportPrefs.range !== 'custom');
  const t0 = $('#export-t0');
  const t1 = $('#export-t1');
  if (document.activeElement !== t0) t0.value = exportPrefs.customStart;
  if (document.activeElement !== t1) t1.value = exportPrefs.customEnd;

  // range note
  const noteEl = $('#export-range-note');
  let note = '', noteErr = false;
  if (exportPrefs.range === 'custom' && !win.valid) {
    note = t('note_bad_range');
    noteErr = true;
    t0.classList.toggle('err', isNaN(parseTimeToMs(exportPrefs.customStart)));
    t1.classList.toggle('err', isNaN(parseTimeToMs(exportPrefs.customEnd)));
  } else {
    t0.classList.remove('err');
    t1.classList.remove('err');
    if (win.shareFallback) { note = t('note_share_fallback'); }
    else if (exportPrefs.format === 'gif' && tooLongForGif) { note = t('note_gif_cap'); noteErr = true; }
    else if (exportPrefs.range !== 'full') note = t('note_rendering', { a: fmtT(win.start), b: fmtT(win.end) });
    else note = t('note_full', { d: fmtDur(state.durationMs) });
  }
  noteEl.textContent = note;
  noteEl.classList.toggle('err', noteErr);

  // summary
  const bytes = exportEstimateBytes(exportPrefs.format, win.dur, exportPrefs.fps, exportPrefs.quality);
  const plan = buildExportPlan();
  const engine = exportServerCanRun() ? t('engine_server') : t('engine_cli');
  u.exportBody.querySelector('#export-summary').innerHTML = `
    <div class="exp-sum"><span class="k">${t('exp_duration')}</span><span class="v">${fmtDur(win.dur)}</span></div>
    <div class="exp-sum"><span class="k">${t('exp_est_size')}</span><span class="v">~${humanSize(bytes)}</span></div>
    <div class="exp-sum"><span class="k">${t('exp_output')}</span><span class="v">${escapeHtml(plan.finalName)}</span></div>
    <div class="exp-sum"><span class="k">${t('exp_engine')}</span><span class="v">${engine}</span></div>`;

  // command box
  u.exportBody.querySelector('#export-cmd').textContent = plan.lines.join('\n');

  updateExportProgressDom();
  renderExportActions();
}

function renderExportActions() {
  const u = state.ui;
  if (!u.exportActions) return;
  const job = exportJobState;
  const running = job && job.state === 'running';
  const serverOk = !!(exportServerInfo && exportServerInfo.ok);
  let hint;
  if (serverOk && exportServerCanRun()) hint = t('hint_server');
  else if (serverOk) hint = t('hint_server_nocap');
  else hint = t('hint_browser');

  let html = '';
  if (running) {
    html = `<button type="button" class="chip-btn" data-act="cancel-job">${t('btn_cancel')}</button>`;
  } else if (job && job.state === 'done') {
    html = `<button type="button" class="chip-btn primary" data-act="download">${t('btn_download')}</button>
            <button type="button" class="chip-btn" data-act="start">${t('btn_export_again')}</button>`;
  } else {
    const canStart = serverOk && exportServerCanRun();
    html = `${canStart ? `<button type="button" class="chip-btn primary" data-act="start">${t('btn_start_export')}</button>` : ''}
            <button type="button" class="chip-btn${canStart ? '' : ' primary'}" data-act="copy">${t('btn_copy_cmd')}</button>
            <button type="button" class="chip-btn" data-act="sh" title="Download a ready-to-run shell script">.sh</button>
            <button type="button" class="chip-btn" data-act="bat" title="Download a ready-to-run Windows script">.bat</button>`;
  }
  u.exportActions.innerHTML = `<span class="exp-hint">${hint}</span>${html}`;
}

function downloadText(name, text, mime) {
  const blob = new Blob([text], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
}

function copyExportCommand() {
  const plan = buildExportPlan();
  const text = plan.lines.join('\n');
  const done = () => showToast(t('toast_cmd_copied'), 'ok', 'check');
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(done, () => window.prompt(t('prompt_copy_cmd'), text));
  } else {
    window.prompt(t('prompt_copy_cmd'), text);
  }
}

function downloadExportScript(kind) {
  const plan = buildExportPlan();
  if (kind === 'sh') {
    const body = plan.lines.map(l => l.replace(/^python\b/, 'python3')).join('\n');
    downloadText('export_session.sh',
      '#!/bin/sh\n# connect2mp4 export - generated by the in-player Export Center\n# run from the connect2mp4 project folder\nset -e\n' + body + '\n',
      'text/x-shellscript');
  } else {
    const body = plan.lines.map(l => l.replace(/^python3?\b/, 'python')).join('\r\n');
    downloadText('export_session.bat',
      '@echo off\r\nREM connect2mp4 export - generated by the in-player Export Center\r\nREM run from the connect2mp4 project folder\r\n' + body + '\r\n',
      'application/x-bat');
  }
  showToast(t('toast_script_saved', { k: kind }), 'ok', 'check');
}

async function pingExportServer() {
  try {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 2500);
    const r = await fetch('/api/export/ping', { cache: 'no-store', signal: ctrl.signal });
    clearTimeout(timer);
    exportServerInfo = r.ok ? await r.json() : null;
  } catch (_) {
    exportServerInfo = null;
  }
  exportPingDone = true;
  return exportServerInfo;
}

async function startExportJob() {
  if (!exportServerInfo || !exportServerInfo.ok) return;
  const win = exportWindow();
  if (!win.valid) { showToast(t('toast_fix_range'), 'err', 'x'); return; }
  if (exportPrefs.format === 'gif' && win.dur > EXPORT_GIF_MAX_MS) { showToast(t('toast_gif_cap'), 'err', 'x'); return; }
  const payload = {
    format: exportPrefs.format,
    fps: Number(exportPrefs.fps),
    quality: exportPrefs.quality,
    mode: exportResolvedMode(),
    start_ms: exportPrefs.range === 'full' ? null : Math.round(win.start),
    end_ms: exportPrefs.range === 'full' ? null : Math.round(win.end),
  };
  try {
    const r = await fetch('/api/export/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await r.json().catch(() => ({}));
    if (!r.ok || !data.state) { showToast(data.error || t('toast_export_nostart'), 'err', 'x'); return; }
    exportJobState = data;
    showToast(t('toast_export_started'), 'ok', 'export');
    startExportPolling();
    refreshExportUI();
  } catch (_) {
    showToast(t('toast_export_req_fail'), 'err', 'x');
  }
}

async function cancelExportJob() {
  try { await fetch('/api/export/cancel', { method: 'POST', body: '{}' }); } catch (_) { /* ignore */ }
  showToast(t('toast_canceling'), 'info', 'x');
}

function downloadExportFile() {
  const a = document.createElement('a');
  a.href = '/api/export/download';
  a.download = '';
  document.body.appendChild(a);
  a.click();
  a.remove();
}

function startExportPolling() {
  stopExportPolling();
  exportPollTimer = setInterval(pollExportStatus, 900);
  pollExportStatus();
}

function stopExportPolling() {
  if (exportPollTimer) { clearInterval(exportPollTimer); exportPollTimer = null; }
}

async function pollExportStatus() {
  try {
    const r = await fetch('/api/export/status', { cache: 'no-store' });
    if (!r.ok) return;
    const data = await r.json();
    exportJobState = (!data || data.state === 'idle') ? null : data;
    updateExportProgressDom();
    if (exportJobState && ['done', 'error', 'cancelled'].includes(exportJobState.state)) {
      stopExportPolling();
      refreshExportUI();
      if (exportJobState.state === 'done') showToast(t('toast_export_ready', { s: humanSize(exportJobState.size) }), 'ok', 'export');
      else if (exportJobState.state === 'error') showToast(t('toast_export_failed', { e: exportJobState.error || '?' }), 'err', 'x');
      else showToast(t('toast_export_cancelled'), 'info', 'x');
    }
  } catch (_) { /* transient network hiccup - next tick retries */ }
}

function updateExportProgressDom() {
  const u = state.ui;
  if (!u.exportProgress) return;
  const job = exportJobState;
  u.exportProgress.classList.toggle('hidden', !job || job.state === 'idle');
  if (!job) return;
  u.exportProgressFill.style.width = `${Math.max(0, Math.min(100, job.pct || 0))}%`;
  const note = job.state === 'done' ? t('prog_done')
    : job.state === 'error' ? t('prog_failed')
    : job.state === 'cancelled' ? t('prog_cancelled')
    : `${num(Math.round(job.pct || 0))}% · ${job.note || ''}`;
  u.exportProgressNote.textContent = note;
}

function openExportCenter() {
  if (state.captureMode) return;
  if (!state.scene) { showToast(t('toast_load_first'), 'err', 'x'); return; }
  const u = state.ui;
  ensureExportDom();
  refreshExportUI();
  u.exportModal.classList.remove('hidden');
  state.exportOpen = true;
  bumpAutohide();
  pingExportServer().then(info => {
    // refresh the action row once we know whether the local server can run jobs
    if (state.exportOpen) refreshExportUI();
    if (info && info.job && info.job.state === 'running') {
      exportJobState = info.job;
      startExportPolling();
      refreshExportUI();
    }
  });
}

function closeExportCenter() {
  const u = state.ui;
  if (!u.exportModal) return;
  u.exportModal.classList.add('hidden');
  state.exportOpen = false;
  bumpAutohide();
}

function setupViewerUI() {
  const params = new URLSearchParams(window.location.search);
  state.captureMode = params.get('chrome') === '0';
  document.body.classList.add(state.captureMode ? 'capture-mode' : 'viewer-mode');

  // v16 language: capture stays en/ltr so MP4 renders stay deterministic;
  // the viewer honors the persisted choice (default fa). applyLang() syncs
  // <html> attrs, every data-i18n node and the localized dynamic surfaces.
  if (state.captureMode) _lang = 'en';
  applyLang();

  // v11 persistent player/session settings. Viewer: load from localStorage
  // and apply (body classes + svg filters) - they persist until changed.
  // Capture: storage is NEVER read; only the explicit deterministic
  // ?board=dark|light URL param is honored, everything else stays default.
  const boardParam = params.get('board');
  if (state.captureMode) {
    if (boardParam === 'dark' || boardParam === 'light') {
      state.prefs = Object.assign(JSON.parse(JSON.stringify(DEFAULT_PREFS)), { board: boardParam });
    }
  } else {
    loadPrefs();
    if (boardParam === 'dark' || boardParam === 'light') state.prefs.board = boardParam;
    applyPrefs();
  }

  if (params.get('mode')) {
    applyRoomTheme(params.get('mode'));
  } else if (!state.captureMode) {
    // Viewer only: restore the user's last room theme. Capture mode never
    // reads localStorage so MP4 renders stay fully deterministic.
    let stored = null;
    try { stored = localStorage.getItem('c2mp4.room'); } catch (_) { /* ignore */ }
    if (stored && stored !== state.roomTheme) applyRoomTheme(stored);
  }
  if (state.captureMode) {
    // Capture driver invokes `window.player.load(...)` explicitly, while the
    // regression smoke test passes `?scene=...&assets=...&chrome=0`.
    if (params.get('scene')) {
      loadScene(params.get('scene'), params.get('assets')).then(() => seek(0));
    }
    return;
  }

  // ---- cache the chrome (one lookup per element, forever) ----
  const $id = (id) => document.getElementById(id);
  const u = state.ui;
  u.ready = false;
  u.sessionTitle = $id('session-title');
  u.speakerPill = $id('speaker-pill');
  u.speakerName = $id('speaker-name');
  u.paletteBtn = $id('palette-btn');
  u.statsBtn = $id('stats-btn');
  u.statsPanel = $id('stats-panel');
  u.statsRows = $id('stats-rows');
  u.scaleBtn = $id('scale-mode-btn');
  u.sourceBtn = $id('source-toggle-btn');
  u.sourceBar = $id('source-bar');
  u.helpBtn = $id('help-toggle-btn');
  u.helpModal = $id('shortcuts-modal');
  u.closeHelpBtn = $id('close-help-btn');
  u.fsBtn = $id('fullscreen-btn');
  u.viewport = $id('stage-viewport');
  u.splash = $id('load-splash');
  u.splashCard = u.splash ? u.splash.querySelector('.splash-card') : null;
  u.splashTitle = u.splash ? u.splash.querySelector('.splash-title') : null;
  u.splashStatus = $id('splash-status');
  u.busyBar = $id('busy-bar');
  u.seekBubble = $id('seek-bubble');
  u.resumeChip = $id('resume-chip');
  u.resumeAt = $id('resume-at');
  u.drawer = $id('inspector-drawer');
  u.drawerToggleBtn = $id('drawer-toggle-btn');
  u.drawerList = $id('drawer-list');
  u.drawerSearch = $id('drawer-search');
  u.tabBtns = { chapters: $id('tab-btn-chapters'), slides: $id('tab-btn-slides'), chat: $id('tab-btn-chat'), people: $id('tab-btn-people') };
  u.sceneInput = $id('scene-url');
  u.assetsInput = $id('assets-url');
  u.loadBtn = $id('load-btn');
  u.tlTrack = $id('tl-track');
  u.tlBand = $id('tl-band');
  u.tlChats = $id('tl-chats');
  u.tlFill = $id('tl-fill');
  u.tlHead = $id('tl-head');
  u.tlTip = $id('tl-tip');
  u.skipBackBtn = $id('skip-back-btn');
  u.playBtn = $id('play-btn');
  u.playUse = $id('play-use');
  u.skipFwdBtn = $id('skip-fwd-btn');
  u.timeCur = $id('time-cur');
  u.timeTotal = $id('time-total');
  u.nowPlaying = $id('now-playing');
  u.muteBtn = $id('mute-btn');
  u.volUse = $id('vol-use');
  u.volSlider = $id('volume-slider');
  u.speedSelect = $id('speed-select');
  u.copyLinkBtn = $id('copy-link-btn');
  u.shotBtn = $id('screenshot-btn');
  u.cinemaBtn = $id('cinema-btn');
  u.themeBtn = $id('theme-btn');
  u.paletteModal = $id('palette-modal');
  u.paletteInput = $id('palette-input');
  u.paletteList = $id('palette-list');
  u.toasts = $id('toasts');
  u.autoplayPrompt = $id('autoplay-prompt');
  u.exportBtn = $id('export-btn');
  u.exportModal = $id('export-modal');
  u.exportBody = $id('export-body');
  u.exportActions = $id('export-actions');
  u.exportProgress = $id('export-progress');
  u.exportProgressFill = $id('export-progress-fill');
  u.exportProgressNote = $id('export-progress-note');
  u.exportClose = $id('export-close');
  u.langBtn = $id('lang-btn');
  u.boardBtn = $id('board-btn');
  u.hideuiBtn = $id('hideui-btn');
  u.uiRestore = $id('ui-restore');
  u.podMenu = $id('pod-menu');
  // v12 course pack
  u.courseWrap = $id('course-nav');
  u.coursePrev = $id('ep-prev-btn');
  u.courseNext = $id('ep-next-btn');
  u.coursePos = $id('ep-pos');
  u.shelfBtn = $id('shelf-btn');
  u.nextEpChip = $id('next-ep-chip');
  u.nextEpGo = $id('next-ep-go');
  u.nextEpDismiss = $id('next-ep-dismiss');

  const bootData = window.__C2MP4_BOOT__ || null;
  const effTitle = params.get('title') || (bootData && bootData.title);
  if (effTitle) {
    u.sessionTitle.textContent = effTitle;
    document.title = `${effTitle} — connect2mp4`;
  }

  u.sceneInput.value = params.get('scene') || (bootData && bootData.scene) || 'scene.json';
  u.assetsInput.value = params.get('assets') || (bootData && bootData.assets) || 'assets.json';

  if (params.get('speed')) {
    const reqSpeed = Number(params.get('speed'));
    if (reqSpeed > 0) {
      if (![...u.speedSelect.options].some(o => Number(o.value) === reqSpeed)) {
        const opt = document.createElement('option');
        opt.value = String(reqSpeed);
        opt.textContent = `${reqSpeed}×`;
        u.speedSelect.appendChild(opt);
      }
      setSpeed(reqSpeed);
    }
  }

  const ro = new ResizeObserver(() => updateStageScale());
  ro.observe(u.viewport);

  // ---- busy bar + wrapped navigation helpers ----
  let busyTimer = null;
  function busyStart() {
    if (busyTimer) return;
    busyTimer = setTimeout(() => { if (u.busyBar) u.busyBar.classList.add('show'); }, 120);
  }
  function busyEnd() {
    if (busyTimer) { clearTimeout(busyTimer); busyTimer = null; }
    if (u.busyBar) u.busyBar.classList.remove('show');
  }
  async function uiJump(ms, feedback = null) {
    if (!state.scene) return;
    busyStart();
    try { await jumpTo(ms); } finally { busyEnd(); }
    if (feedback) seekFeedback(feedback);
  }

  // ---- load pipeline (splash -> ready, with a real error card) ----
  function resetSplash() {
    if (!u.splashCard) return;
    u.splashCard.classList.remove('error');
    if (u.splashTitle) u.splashTitle.textContent = t('splash_loading');
    const retry = u.splashCard.querySelector('.splash-retry');
    if (retry) retry.remove();
    if (u.splashStatus) u.splashStatus.textContent = t('splash_parsing');
    document.body.classList.remove('ready');
  }
  function showLoadError(msg) {
    if (!u.splashCard) return;
    u.splashCard.classList.add('error');
    if (u.splashTitle) u.splashTitle.textContent = t('splash_cant_load');
    if (u.splashStatus) u.splashStatus.textContent = msg;
    let retry = u.splashCard.querySelector('.splash-retry');
    if (!retry) {
      retry = document.createElement('button');
      retry.className = 'chip-btn primary splash-retry';
      retry.type = 'button';
      retry.textContent = t('retry');
      retry.addEventListener('click', () => loadAndPrepare(0, false));
      u.splashCard.appendChild(retry);
    }
  }

  async function loadAndPrepare(initialMs = 0, autoPlay = false) {
    resetSplash();
    try {
      const durationMs = await loadScene(u.sceneInput.value.trim(), u.assetsInput.value.trim() || null);
      if (u.timeTotal) u.timeTotal.textContent = fmtHms(durationMs);
      u.playBtn.disabled = false;
      u.skipBackBtn.disabled = false;
      u.skipFwdBtn.disabled = false;
      await uiJump(initialMs);
      document.body.classList.add('ready');
      maybeShowResume();
      if (autoPlay) startLivePlayback();
      bumpAutohide();
    } catch (err) {
      showLoadError((err && err.message) ? err.message : String(err));
    }
  }

  // ---- transport wiring ----
  u.loadBtn.addEventListener('click', () => loadAndPrepare(0, false));
  u.playBtn.addEventListener('click', () => togglePlay());
  u.autoplayPrompt.addEventListener('click', () => startLivePlayback());
  u.skipBackBtn.addEventListener('click', () => uiJump(state.currentMs - 10000, '−10s'));
  u.skipFwdBtn.addEventListener('click', () => uiJump(state.currentMs + 10000, '+10s'));
  u.nowPlaying.addEventListener('click', () => {
    const seg = segAt(state.currentMs);
    if (seg) uiJump(seg.t0);
    else { openDrawerTab('slides'); }
  });

  function updateVolIcon() {
    const name = (state.muted || state.volume === 0) ? 'vol-mute' : (state.volume < 0.5 ? 'vol-lo' : 'vol-hi');
    if (u.volUse) u.volUse.setAttribute('href', `#${name}`);
  }
  u.muteBtn.addEventListener('click', () => {
    state.muted = !state.muted;
    for (const entry of state.audioEntries) {
      if (entry.el) entry.el.muted = state.muted;
    }
    updateVolIcon();
  });
  u.volSlider.addEventListener('input', () => {
    state.volume = Number(u.volSlider.value);
    if (state.volume > 0 && state.muted) state.muted = false;
    for (const entry of state.audioEntries) {
      if (entry.el) {
        entry.el.volume = state.volume;
        entry.el.muted = state.muted;
      }
    }
    updateVolIcon();
  });

  u.speedSelect.addEventListener('change', () => setSpeed(Number(u.speedSelect.value)));

  u.scaleBtn.addEventListener('click', () => {
    state.scaleFit = !state.scaleFit;
    u.scaleBtn.textContent = state.scaleFit ? t('fit') : '1:1';
    u.scaleBtn.classList.toggle('active', !state.scaleFit);
    updateStageScale();
  });

  // ---- v16 language toggle (viewer only; capture stays en/ltr) ----
  if (u.langBtn) {
    u.langBtn.addEventListener('click', () => {
      setLang(_lang === 'fa' ? 'en' : 'fa');
      _hud.npKey = 'force-refresh';   // Now-Playing chip re-renders on the next frame
    });
  }

  // ---- drawer ----
  function toggleDrawer() {
    u.drawer.classList.toggle('hidden');
    u.drawerToggleBtn.classList.toggle('active', !u.drawer.classList.contains('hidden'));
    updateStageScale();
    bumpAutohide();
  }
  function openDrawerTab(tab) {
    u.drawer.classList.remove('hidden');
    u.drawerToggleBtn.classList.add('active');
    state.drawerTab = tab;
    for (const b of document.querySelectorAll('.drawer-tab')) b.classList.toggle('active', b.dataset.tab === tab);
    renderDrawer();
    updateStageScale();
  }
  u.drawerToggleBtn.addEventListener('click', toggleDrawer);

  for (const btn of document.querySelectorAll('.drawer-tab')) {
    btn.addEventListener('click', () => {
      for (const b of document.querySelectorAll('.drawer-tab')) b.classList.remove('active');
      btn.classList.add('active');
      state.drawerTab = btn.dataset.tab;
      state.chatFollow = true;
      renderDrawer();
    });
  }

  u.drawerSearch.addEventListener('input', e => {
    state.drawerFilter = e.target.value;
    renderDrawer();
  });

  u.drawerList.addEventListener('click', e => {
    const item = e.target.closest('[data-seek-ms]');
    if (item) uiJump(Number(item.dataset.seekMs));
  });
  u.drawerList.addEventListener('scroll', () => {
    const el = u.drawerList;
    state.chatFollow = el.scrollTop + el.clientHeight >= el.scrollHeight - 48;
  }, { passive: true });

  // ---- custom segmented timeline (pointer scrubbing + hover tooltip) ----
  function msFromPointer(e) {
    const rect = u.tlTrack.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    return { t: ratio * state.durationMs, pct: ratio * 100 };
  }
  function scrubPaint(pct, t) {
    if (u.tlFill) u.tlFill.style.width = pct + '%';
    if (u.tlHead) u.tlHead.style.left = pct + '%';
    if (u.timeCur) u.timeCur.textContent = fmtT(t);
  }
  function scrubRender(t) {
    state.scrubTargetMs = t;
    if (state.scrubInFlight) return;
    state.scrubInFlight = true;
    const step = () => {
      const target = state.scrubTargetMs;
      state.scrubTargetMs = null;
      renderAt(target, false).catch(() => {}).then(() => {
        if (state.scrubbing && state.scrubTargetMs !== null) step();
        else state.scrubInFlight = false;
      });
    };
    step();
  }
  function updateTip(e) {
    if (!state.durationMs || !u.tlTip) return;
    const { t, pct } = msFromPointer(e);
    const seg = segAt(t);
    if (seg) {
      u.tlTip.innerHTML =
        `<span class="tt-time">${fmtT(seg.t0)} – ${fmtT(seg.t1)}</span>` +
        `<span class="tt-name">${escapeHtml(segTitle(seg))}</span>` +
        `<span class="tt-sub">${kindLabel(seg.kind)} · ${fmtDur(seg.t1 - seg.t0)}</span>`;
    } else {
      u.tlTip.innerHTML = `<span class="tt-time">${fmtT(t)}</span>`;
    }
    u.tlTip.style.left = Math.max(9, Math.min(91, pct)) + '%';
    u.tlTip.classList.remove('hidden');
    if (u.tlBand) {
      const idx = seg ? state.segments.indexOf(seg) : -1;
      [...u.tlBand.children].forEach((c, i) => c.classList.toggle('hot', i === idx));
    }
  }
  function hideTip() {
    if (u.tlTip) u.tlTip.classList.add('hidden');
    if (u.tlBand) [...u.tlBand.children].forEach(c => c.classList.remove('hot'));
  }
  u.tlTrack.addEventListener('pointerdown', e => {
    if (!state.durationMs) return;
    e.preventDefault();
    try { u.tlTrack.setPointerCapture(e.pointerId); } catch (_) { /* ignore */ }
    state.scrubbing = true;
    hideTip();
    const { t, pct } = msFromPointer(e);
    scrubPaint(pct, t);
    scrubRender(t);
  });
  u.tlTrack.addEventListener('pointermove', e => {
    if (state.scrubbing) {
      const { t, pct } = msFromPointer(e);
      scrubPaint(pct, t);
      scrubRender(t);
      return;
    }
    updateTip(e);
  });
  const endScrub = e => {
    if (!state.scrubbing) return;
    state.scrubbing = false;
    const { t } = msFromPointer(e);
    uiJump(t);
  };
  u.tlTrack.addEventListener('pointerup', endScrub);
  u.tlTrack.addEventListener('pointercancel', endScrub);
  u.tlTrack.addEventListener('pointerleave', () => { if (!state.scrubbing) hideTip(); });

  // ---- source / help / palette / stats / tools ----
  u.sourceBtn.addEventListener('click', () => {
    u.sourceBar.classList.toggle('hidden');
    u.sourceBtn.classList.toggle('active', !u.sourceBar.classList.contains('hidden'));
    updateStageScale();
    bumpAutohide();
  });

  u.helpBtn.addEventListener('click', () => u.helpModal.classList.toggle('hidden'));
  u.closeHelpBtn.addEventListener('click', () => u.helpModal.classList.add('hidden'));
  u.helpModal.addEventListener('click', e => {
    if (e.target === u.helpModal) u.helpModal.classList.add('hidden');
  });

  function togglePalette() { state.paletteOpen ? closePalette() : openPalette(); }
  u.paletteBtn.addEventListener('click', togglePalette);
  u.paletteModal.addEventListener('click', e => { if (e.target === u.paletteModal) closePalette(); });
  u.paletteInput.addEventListener('input', () => paletteFilter(u.paletteInput.value));
  u.paletteInput.addEventListener('keydown', e => {
    if (e.key === 'ArrowDown') { e.preventDefault(); paletteMoveSel(1); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); paletteMoveSel(-1); }
    else if (e.key === 'Enter') {
      const it = _palResults[_palSel];
      if (it) runPaletteAction(it);
    } else if (e.key === 'Escape') {
      closePalette();
    }
  });
  u.paletteList.addEventListener('click', e => {
    const item = e.target.closest('[data-pal-idx]');
    if (!item) return;
    const it = _palResults[Number(item.dataset.palIdx)];
    if (it) runPaletteAction(it);
  });

  function toggleStats() {
    state.statsOpen = !state.statsOpen;
    u.statsPanel.classList.toggle('hidden', !state.statsOpen);
    u.statsBtn.classList.toggle('active', state.statsOpen);
    if (state.statsOpen) renderStats(state.currentMs);
    bumpAutohide();
  }
  u.statsBtn.addEventListener('click', toggleStats);
  $id('stats-close').addEventListener('click', toggleStats);
  setInterval(() => { if (state.statsOpen && !state.scrubbing) renderStats(state.currentMs); }, 500);

  u.fsBtn.addEventListener('click', () => {
    if (!document.fullscreenElement) document.documentElement.requestFullscreen().catch(() => {});
    else document.exitFullscreen().catch(() => {});
  });
  document.addEventListener('fullscreenchange', () => {
    const fs = !!document.fullscreenElement;
    const use = u.fsBtn && u.fsBtn.querySelector('use');
    if (use) use.setAttribute('href', fs ? '#i-shrink' : '#i-expand');
    updateStageScale();
    bumpAutohide();
  });

  u.cinemaBtn.addEventListener('click', () => setCinema(!state.cinema));

    if (u.themeBtn) {
    u.themeBtn.addEventListener('click', toggleRoomTheme);
    u.themeBtn.classList.toggle('active', state.roomTheme !== 'studio');
    u.themeBtn.title = t('room_toast', { n: themeLabel(state.roomTheme) });
  }

  // ---- v11 board theme / clean UI / pod settings menu ----
  if (u.boardBtn) u.boardBtn.addEventListener('click', toggleBoardDark);
  if (u.hideuiBtn) u.hideuiBtn.addEventListener('click', () => setUiClean(!state.prefs.uiClean));
  if (u.uiRestore) u.uiRestore.addEventListener('click', () => setUiClean(false, { toast: false }));
  if (u.podMenu) {
    u.podMenu.addEventListener('click', e => {
      const segBtn = e.target.closest('.pm-seg button');
      if (segBtn) {
        applyPodMenuSet(segBtn.closest('.pm-seg').dataset.set, segBtn.dataset.v);
        return;
      }
      const row = e.target.closest('.pm-row');
      if (row) {
        applyPodMenuSet(row.dataset.set, row.dataset.on === '1' ? '0' : '1');
        return;
      }
      if (e.target.closest('[data-pm-reset]')) {
        const model = state.podMenuKey && podMenuModel(state.podMenuKey);
        if (model) resetPodMenuGroup(model.kind);
      }
    });
    document.addEventListener('pointerdown', e => {
      if (!state.podMenuOpen) return;
      if (u.podMenu.contains(e.target)) return;
      if (e.target.closest && e.target.closest('.pod-gear')) return;
      closePodMenu();
    });
  }
  applyPrefs(); // now that the chrome refs are cached, sync button states

  // ---- export center ----
  exportLoadPrefs();
  u.exportBtn.addEventListener('click', () => (state.exportOpen ? closeExportCenter() : openExportCenter()));
  u.exportClose.addEventListener('click', closeExportCenter);
  u.exportModal.addEventListener('click', e => { if (e.target === u.exportModal) closeExportCenter(); });
  u.exportActions.addEventListener('click', e => {
    const b = e.target.closest('[data-act]');
    if (!b) return;
    const act = b.dataset.act;
    if (act === 'start') startExportJob();
    else if (act === 'cancel-job') cancelExportJob();
    else if (act === 'download') downloadExportFile();
    else if (act === 'copy') copyExportCommand();
    else if (act === 'sh') downloadExportScript('sh');
    else if (act === 'bat') downloadExportScript('bat');
  });

  u.copyLinkBtn.addEventListener('click', () => {
    const url = new URL(window.location.href);
    url.searchParams.set('t', String(Math.round(state.currentMs)));
    const s = url.toString();
    const done = () => showToast(t('copy_link_toast'), 'ok', 'link');
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(s).then(done, () => window.prompt(t('copy_link_prompt'), s));
    } else {
      window.prompt(t('copy_link_prompt'), s);
    }
  });

  const titleSlug = (params.get('title') || 'session').replace(/[^\w-]+/g, '_').slice(0, 40);
  async function onScreenshot() {
    showToast(t('shot_capturing'), 'info', 'cam');
    try {
      const dataUrl = await captureScreenshot();
      if (!dataUrl) { showToast(t('shot_nothing'), 'err', 'x'); return; }
      const name = `connect2mp4_${titleSlug}_${fmtHms(state.currentMs).replace(/:/g, '-')}.png`;
      downloadDataUrl(dataUrl, name);
      showToast(t('shot_saved'), 'ok', 'check');
    } catch (err) {
      showToast(t('shot_failed'), 'err', 'x');
    }
  }
  u.shotBtn.addEventListener('click', onScreenshot);

  // ---- resume position ----
  $id('resume-yes').addEventListener('click', () => {
    u.resumeChip.classList.add('hidden');
    uiJump(_pendingResumeT);
  });
  $id('resume-no').addEventListener('click', () => {
    u.resumeChip.classList.add('hidden');
    const key = resumeKeyFor();
    if (key) { try { localStorage.removeItem(key); } catch (_) { /* ignore */ } }
  });

  // ---- course pack navigation (v12) ----
  if (u.coursePrev) u.coursePrev.addEventListener('click', () => goToEpisode(-1));
  if (u.courseNext) u.courseNext.addEventListener('click', () => goToEpisode(1));
  if (u.shelfBtn) u.shelfBtn.addEventListener('click', () => {
    if (state.course && state.course.shelf) window.location.href = state.course.shelf;
  });
  if (u.nextEpGo) u.nextEpGo.addEventListener('click', () => { hideNextEpisodePrompt(); goToEpisode(1); });
  if (u.nextEpDismiss) u.nextEpDismiss.addEventListener('click', hideNextEpisodePrompt);
  window.addEventListener('beforeunload', () => {
    if (state.scene) saveResumeThrottled(state.currentMs, true);
  });

  // ---- keyboard ----
  window.addEventListener('keydown', e => {
    if ((e.ctrlKey || e.metaKey) && (e.key === 'k' || e.key === 'K')) {
      e.preventDefault();
      togglePalette();
      return;
    }
    if (e.target && ['INPUT', 'TEXTAREA', 'SELECT'].includes(e.target.tagName)) return;
    if (e.key === ' ' || e.key === 'k' || e.key === 'K') {
      e.preventDefault();
      togglePlay();
    } else if (e.key === 'ArrowLeft') {
      e.preventDefault();
      uiJump(state.currentMs - (e.shiftKey ? 10000 : 5000), e.shiftKey ? '−10s' : '−5s');
    } else if (e.key === 'ArrowRight') {
      e.preventDefault();
      uiJump(state.currentMs + (e.shiftKey ? 10000 : 5000), e.shiftKey ? '+10s' : '+5s');
    } else if (e.key === 'j' || e.key === 'J') {
      uiJump(state.currentMs - 10000, '−10s');
    } else if (e.key === 'l' || e.key === 'L') {
      uiJump(state.currentMs + 10000, '+10s');
    } else if (e.key === ',') {
      uiJump(state.currentMs - 1000, '−1s');
    } else if (e.key === '.') {
      uiJump(state.currentMs + 1000, '+1s');
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      u.volSlider.value = Math.min(1, state.volume + 0.1).toFixed(2);
      u.volSlider.dispatchEvent(new Event('input'));
    } else if (e.key === 'ArrowDown') {
      e.preventDefault();
      u.volSlider.value = Math.max(0, state.volume - 0.1).toFixed(2);
      u.volSlider.dispatchEvent(new Event('input'));
    } else if (e.key === '[' || e.key === '<') {
      const idx = SPEED_STEPS.findIndex(v => v >= state.playbackRate);
      setSpeed(SPEED_STEPS[Math.max(0, (idx === -1 ? SPEED_STEPS.length - 1 : idx) - 1)]);
    } else if (e.key === ']' || e.key === '>') {
      const idx = SPEED_STEPS.findIndex(v => v > state.playbackRate);
      setSpeed(SPEED_STEPS[idx === -1 ? SPEED_STEPS.length - 1 : idx]);
    } else if (e.key === 'm' || e.key === 'M') {
      u.muteBtn.click();
    } else if (e.key === 'c' || e.key === 'C') {
      toggleDrawer();
    } else if (e.key === 'f' || e.key === 'F') {
      u.fsBtn.click();
    } else if (e.key === 't' || e.key === 'T') {
      setCinema(!state.cinema);
    } else if (e.key === 'r' || e.key === 'R') {
      toggleRoomTheme();
    } else if (e.key === 'b' || e.key === 'B') {
      toggleBoardDark();
    } else if (e.key === 'h' || e.key === 'H') {
      toggleUiClean();
    } else if (e.key === 's' || e.key === 'S') {
      onScreenshot();
    } else if (e.key === 'd' || e.key === 'D') {
      toggleStats();
    } else if (e.key === 'e' || e.key === 'E') {
      openExportCenter();
    } else if (e.shiftKey && (e.key === 'N' || e.key === 'n')) {
      goToEpisode(1);
    } else if (e.shiftKey && (e.key === 'P' || e.key === 'p')) {
      goToEpisode(-1);
    } else if (e.key === '/') {
      e.preventDefault();
      if (u.drawer.classList.contains('hidden')) toggleDrawer();
      u.drawerSearch.focus();
    } else if (e.key === '?') {
      u.helpModal.classList.toggle('hidden');
    } else if (e.key === 'Escape') {
      closePodMenu();
      if (state.paletteOpen) closePalette();
      if (!u.helpModal.classList.contains('hidden')) u.helpModal.classList.add('hidden');
      if (state.exportOpen) closeExportCenter();
      if (!u.sourceBar.classList.contains('hidden')) { u.sourceBar.classList.add('hidden'); u.sourceBtn.classList.remove('active'); updateStageScale(); }
      if (state.statsOpen) toggleStats();
      if (state.cinema) setCinema(false);
      if (state.prefs && state.prefs.uiClean) setUiClean(false, { toast: false });
    } else if (e.key >= '0' && e.key <= '9' && state.durationMs > 0) {
      uiJump(state.durationMs * (Number(e.key) / 10));
    }
  });

  // ---- auto-hide chrome (cinema / fullscreen while playing) ----
  for (const evt of ['pointermove', 'pointerdown', 'keydown']) {
    window.addEventListener(evt, () => bumpAutohide(), { passive: true });
  }

  // ---- boot ----
  const bootDataBoot = window.__C2MP4_BOOT__ || null;
  if (params.get('scene')) {
    const startParam = Number(params.get('t') || 0);
    const autoPlay = params.get('autoplay') === '1';
    loadAndPrepare(startParam, autoPlay);
  } else if (bootDataBoot && bootDataBoot.scene) {
    // v12 course pack: the session page carries its own boot payload (no URL
    // params needed) - works identically over HTTP and file://
    if (bootDataBoot.course) {
      state.course = bootDataBoot.course;
      document.body.classList.add('has-course');
    }
    updateCourseNav();
    loadAndPrepare(Number(bootDataBoot.t) || 0, bootDataBoot.autoplay !== false);
  } else {
    u.sourceBar.classList.remove('hidden');
    u.sourceBtn.classList.add('active');
    if (u.splashTitle) u.splashTitle.textContent = t('splash_open');
    if (u.splashStatus) u.splashStatus.textContent = t('splash_paste');
    setTimeout(() => u.sceneInput.focus(), 60);
  }

  u.ready = true;
}

setupViewerUI();
