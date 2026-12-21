"""Small terminal-output and interactive TUI helper for the connect2mp4 CLI.

No dependencies beyond the Python standard library on purpose - this project's
whole point is to be runnable on someone else's machine (Windows, macOS, Linux)
without a fiddly setup, so the CLI itself doesn't get to need `pip install rich`
or `prompt_toolkit` either.

Falls back to plain (uncolored) output automatically when stdout isn't a
real terminal (piped to a file/log) or when NO_COLOR is set, per
https://no-color.org/ convention, and switches interactive menus seamlessly to
numbered line prompts when stdin isn't an interactive TTY.
"""
import os
import re
import shlex
import sys
import time


def _enable_windows_ansi():
    """Enable VT100 ANSI escape processing on Windows consoles (cmd.exe /
    PowerShell 5.1) so box-drawing + color codes render cleanly instead of
    printing raw escape sequences. Returns True on success."""
    if os.name != "nt":
        return True
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_ulong()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        # ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
        return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))
    except Exception:  # noqa: BLE001
        return False


_ANSI_OK = _enable_windows_ansi()
_USE_COLOR = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None and _ANSI_OK

_CODES = {
    "reset": "\033[0m", "bold": "\033[1m", "dim": "\033[2m",
    "italic": "\033[3m", "underline": "\033[4m",
    "red": "\033[31m", "green": "\033[32m", "yellow": "\033[33m",
    "blue": "\033[34m", "magenta": "\033[35m", "cyan": "\033[36m",
    "white": "\033[37m",
}

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")

_VERBOSE = False
_T0 = time.monotonic()
_IN_PROGRESS_LINE = False


def set_verbose(enabled):
    """Enable or disable verbose diagnostic logging across all CLI commands."""
    global _VERBOSE
    _VERBOSE = bool(enabled)


def is_verbose():
    return _VERBOSE


def reset_clock():
    global _T0
    _T0 = time.monotonic()


def _end_progress_if_needed():
    global _IN_PROGRESS_LINE
    if _IN_PROGRESS_LINE:
        sys.stdout.write("\n")
        sys.stdout.flush()
        _IN_PROGRESS_LINE = False


def strip_ansi(text):
    return _ANSI_RE.sub("", str(text))


def visible_len(text):
    return len(strip_ansi(text))


def c(text, *styles):
    if not _USE_COLOR:
        return str(text)
    prefix = "".join(_CODES[s] for s in styles)
    return f"{prefix}{text}{_CODES['reset']}"


def banner(title, subtitle=None):
    _end_progress_if_needed()
    inner_w = max(len(title) + 4, (len(subtitle) + 4) if subtitle else 0, 48)
    line = "═" * inner_w
    print()
    print(c(line, "cyan"))
    print(c(f"  {title}", "cyan", "bold"))
    if subtitle:
        print(c(f"  {subtitle}", "dim"))
    print(c(line, "cyan"))


def box_panel(title, lines, accent="cyan", indent=2):
    """Render a clean Unicode rounded box panel around key-value or text lines."""
    _end_progress_if_needed()
    pad = " " * indent
    content_w = max(
        [visible_len(title) + 4] + [visible_len(line) + 2 for line in lines] + [44]
    )
    title_plain = f" {title} " if title else ""
    top_dash = max(0, content_w - len(title_plain) - 1)
    print(f"{pad}{c('╭─', accent)}{c(title_plain, accent, 'bold')}{c('─' * top_dash + '╮', accent)}")
    for line in lines:
        extra = max(0, content_w - visible_len(line) - 1)
        print(f"{pad}{c('│', accent)} {line}{' ' * extra}{c('│', accent)}")
    print(f"{pad}{c('╰' + '─' * content_w + '╯', accent)}")


def section_header(title):
    _end_progress_if_needed()
    print()
    print(f"  {c('▸', 'cyan', 'bold')} {c(title, 'bold')}")


def step(n, total, title):
    _end_progress_if_needed()
    print()
    print(c(f"[{n}/{total}] ", "blue", "bold") + c(title, "bold"))


def ok(text):
    _end_progress_if_needed()
    print(c("  ✓ ", "green", "bold") + str(text))


def warn(text):
    _end_progress_if_needed()
    print(c("  ! ", "yellow", "bold") + str(text))


def error(text):
    _end_progress_if_needed()
    print(c("  ✗ ", "red", "bold") + str(text))


def info(text):
    _end_progress_if_needed()
    print(c("  · ", "dim") + str(text))


def skipped(text):
    _end_progress_if_needed()
    print(c("  ↷ ", "cyan") + c(str(text), "dim"))


def format_cmd(cmd):
    """Readable shell representation across POSIX and Windows."""
    if isinstance(cmd, str):
        return cmd
    if os.name == "nt":
        return subprocess.list2cmdline([str(x) for x in cmd])
    return shlex.join([str(x) for x in cmd])


import subprocess  # noqa: E402 - kept near format_cmd


def vlog(message, category=None):
    """Emit a timestamped verbose diagnostic line when --verbose is active."""
    if not _VERBOSE:
        return
    _end_progress_if_needed()
    dt = time.monotonic() - _T0
    stamp = f"+{dt:6.2f}s"
    tag = f"[{category}] " if category else ""
    print(f"    {c(stamp, 'dim')} {c(tag, 'magenta')}{message}", flush=True)


def vcmd(cmd, category="exec", cwd=None):
    """Log an exact external command right before running it (in --verbose mode)."""
    if not _VERBOSE:
        return
    suffix = f"  (cwd={cwd})" if cwd else ""
    vlog(f"$ {c(format_cmd(cmd), 'cyan')}{c(suffix, 'dim')}", category=category)


def make_stage_logger(category):
    """Return a clean callback `fn(msg)` bound to `category` when verbose is
    enabled, or `None` when verbose is off so library stages have zero overhead."""
    if not _VERBOSE:
        return None
    return lambda msg: vlog(msg, category=category)


def print_env_diagnostics(repo_root=None):
    """Log full Python / OS / terminal / path diagnostics when --verbose is active."""
    if not _VERBOSE:
        return
    import platform
    vlog(f"Python {sys.version.split()[0]} ({sys.executable})", category="env")
    vlog(f"Platform: {platform.platform()} ({os.name} / {sys.platform})", category="env")
    vlog(
        f"Encoding: stdout={getattr(sys.stdout, 'encoding', None)}, "
        f"fs={sys.getfilesystemencoding()}, tty={sys.stdout.isatty()}, color={_USE_COLOR}",
        category="env",
    )
    vlog(f"Working dir: {os.getcwd()}", category="env")
    if repo_root:
        vlog(f"Repo root:   {repo_root}", category="env")


def progress_line(done, total, prefix="", suffix=""):
    global _IN_PROGRESS_LINE
    width = 28
    frac = 0 if total <= 0 else min(1.0, done / total)
    filled = int(width * frac)
    bar = "█" * filled + "░" * (width - filled)
    pct = f"{frac*100:5.1f}%"
    line = f"\r  {prefix}[{c(bar, 'cyan')}] {pct} {suffix}"
    sys.stdout.write(line)
    sys.stdout.flush()
    if done >= total:
        sys.stdout.write("\n")
        _IN_PROGRESS_LINE = False
    else:
        _IN_PROGRESS_LINE = True


class timed:
    """Context manager: prints 'ok(label)  (Ns)' on clean exit, or
    error(label) with the exception message on failure - doesn't swallow
    the exception, just annotates it with timing before it propagates."""
    def __init__(self, label):
        self.label = label

    def __enter__(self):
        if _VERBOSE:
            vlog(f"starting: {self.label}", category="timer")
        self.t0 = time.time()
        return self

    def __exit__(self, exc_type, exc, tb):
        dt = time.time() - self.t0
        if exc_type is None:
            ok(f"{self.label}  {c(f'({dt:.2f}s)' if _VERBOSE else f'({dt:.1f}s)', 'dim')}")
        else:
            error(f"{self.label} failed after {dt:.1f}s: {exc}")
            if _VERBOSE:
                import traceback
                for line in traceback.format_exception(exc_type, exc, tb):
                    for sub in line.rstrip("\n").splitlines():
                        vlog(c(sub, "red"), category="trace")
        return False


def human_size(num_bytes):
    num = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if num < 1024 or unit == "GB":
            return f"{num:.1f} {unit}" if unit != "B" else f"{int(num)} {unit}"
        num /= 1024
    return f"{num:.1f} GB"


def format_hms(ms):
    if ms is None:
        return "?"
    total_sec = max(0.0, float(ms) / 1000.0)
    h = int(total_sec // 3600)
    m = int((total_sec % 3600) // 60)
    s = total_sec % 60
    if h > 0:
        return f"{h:02d}:{m:02d}:{int(s):02d}"
    return f"{m:02d}:{int(s):02d}"


def parse_time_to_ms(value):
    """Parse flexible human time strings into milliseconds:
      - '2500ms' -> 2500.0
      - '30s' or '30' -> 30000.0
      - '1:30' (MM:SS) -> 90000.0
      - '01:02:03.5' (HH:MM:SS) -> 3723500.0
    Raises ValueError on malformed input.
    """
    raw = str(value).strip().lower()
    if not raw:
        raise ValueError("empty timestamp")
    if raw.endswith("ms"):
        ms = float(raw[:-2].strip())
        if ms < 0:
            raise ValueError("timestamp must be >= 0")
        return ms
    if raw.endswith("s") and ":" not in raw:
        sec = float(raw[:-1].strip())
        if sec < 0:
            raise ValueError("timestamp must be >= 0")
        return sec * 1000.0
    if ":" in raw:
        parts = [p.strip() for p in raw.split(":")]
        if len(parts) == 2:
            mins, secs = float(parts[0]), float(parts[1])
            total_sec = mins * 60.0 + secs
        elif len(parts) == 3:
            hrs, mins, secs = float(parts[0]), float(parts[1]), float(parts[2])
            total_sec = hrs * 3600.0 + mins * 60.0 + secs
        else:
            raise ValueError(f"invalid time format '{value}' (expected HH:MM:SS, MM:SS, seconds, or Nms)")
        if total_sec < 0:
            raise ValueError("timestamp must be >= 0")
        return total_sec * 1000.0
    sec = float(raw)
    if sec < 0:
        raise ValueError("timestamp must be >= 0")
    return sec * 1000.0


def clean_user_path(raw):
    """Normalize a user-typed or drag-and-dropped path (strips outer quotes that
    Windows Terminal / PowerShell / macOS Terminal add around paths with spaces,
    expands `~` and environment variables)."""
    s = (raw or "").strip()
    if len(s) >= 2 and ((s[0] == '"' and s[-1] == '"') or (s[0] == "'" and s[-1] == "'")):
        s = s[1:-1].strip()
    return os.path.expanduser(os.path.expandvars(s))


def kv_table(rows, indent=2):
    """rows: list of (key, value) - aligns the values into a column."""
    if not rows:
        return
    _end_progress_if_needed()
    width = max(len(str(k)) for k, _ in rows)
    pad = " " * indent
    for k, v in rows:
        print(f"{pad}{c(str(k).ljust(width), 'dim')}  {v}")


def command_preview(cmd_parts, label="Equivalent CLI command"):
    """Display the exact CLI command corresponding to an interactive action."""
    rendered = format_cmd(cmd_parts)
    box_panel(label, [c(rendered, "cyan")], accent="blue", indent=2)


# ---------------------------------------------------------------- interactive input primitives

def is_interactive_tty():
    return bool(sys.stdin.isatty() and sys.stdout.isatty() and _ANSI_OK)


def _read_key_windows():
    import msvcrt
    ch = msvcrt.getwch()
    if ch in ("\x00", "\xe0"):
        code = msvcrt.getwch()
        return {"H": "UP", "P": "DOWN", "K": "LEFT", "M": "RIGHT"}.get(code, "")
    if ch == "\x03":
        raise KeyboardInterrupt
    if ch in ("\r", "\n"):
        return "ENTER"
    if ch == "\x1b":
        return "ESC"
    return ch


def _read_utf8_char_unbuffered(fd):
    """Read one UTF-8 codepoint directly from OS file descriptor `fd` without
    Python `TextIOWrapper` lookahead buffering (which would hide trailing ANSI
    escape bytes from `select.select([fd], ...)`)."""
    b0 = os.read(fd, 1)
    if not b0:
        return ""
    first = b0[0]
    if first < 0x80:
        return b0.decode("ascii", errors="replace")
    needed = 1 if (first & 0xE0) == 0xC0 else (2 if (first & 0xF0) == 0xE0 else 3)
    buf = bytearray(b0)
    while len(buf) < 1 + needed:
        more = os.read(fd, (1 + needed) - len(buf))
        if not more:
            break
        buf.extend(more)
    return bytes(buf).decode("utf-8", errors="replace")


import contextlib


@contextlib.contextmanager
def _raw_posix_tty():
    """Hold POSIX `fd` in cbreak/raw mode across the entire menu loop rather
    than toggling `ICANON` off and back on between individual keystrokes
    (which drops/buffers rapid arrow bursts inside the kernel line discipline)."""
    if os.name == "nt":
        yield
        return
    import termios
    import tty
    fd = sys.stdin.fileno()
    old_settings = termios.tcgetattr(fd)
    try:
        new_settings = termios.tcgetattr(fd)
        # Disable canonical line buffering & input echo, keep output `\n`->`\r\n` intact!
        new_settings[3] = new_settings[3] & ~(termios.ICANON | termios.ECHO | termios.ISIG)
        new_settings[6][termios.VMIN] = 1
        new_settings[6][termios.VTIME] = 0
        termios.tcsetattr(fd, termios.TCSADRAIN, new_settings)
        yield
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)


def _read_key_posix():
    import select
    fd = sys.stdin.fileno()
    ch = _read_utf8_char_unbuffered(fd)
    if not ch or ch == "\x04":
        raise EOFError
    if ch == "\x03":
        raise KeyboardInterrupt
    if ch in ("\r", "\n"):
        return "ENTER"
    if ch == "\x1b":
        rlist, _, _ = select.select([fd], [], [], 0.04)
        if rlist:
            ch2 = _read_utf8_char_unbuffered(fd)
            if ch2 == "[":
                rlist2, _, _ = select.select([fd], [], [], 0.04)
                if rlist2:
                    ch3 = _read_utf8_char_unbuffered(fd)
                    return {"A": "UP", "B": "DOWN", "C": "RIGHT", "D": "LEFT"}.get(ch3, "ESC")
        return "ESC"
    return ch


def read_key():
    """Read a single normalized key event on both Windows (msvcrt) and POSIX
    (termios). Raises RuntimeError if raw TTY input is unavailable."""
    if os.name == "nt":
        return _read_key_windows()
    return _read_key_posix()


def select_option(prompt, options, default_index=0, allow_back=False):
    """Interactive selector supporting arrow-key + hotkey navigation on real
    terminals AND clean numbered line input when non-TTY / piped.

    `options`: list of dicts or tuples:
      - `(value, label)` or `(value, label, hint)`
      - or `{"value": ..., "label": ..., "hint": ...}`

    Returns selected `value`, or `None` when `allow_back=True` and user backs out.
    """
    normalized = []
    for item in options:
        if isinstance(item, dict):
            normalized.append((item["value"], item["label"], item.get("hint", "")))
        elif len(item) == 2:
            normalized.append((item[0], item[1], ""))
        else:
            normalized.append((item[0], item[1], item[2]))

    if not normalized:
        return None

    idx = max(0, min(default_index, len(normalized) - 1))

    if is_interactive_tty():
        try:
            nav_help = "↑/↓ move · 1-9 jump · Enter select" + (" · Esc/b back" if allow_back else " · Ctrl+C quit")
            print()
            print(f"  {c('?', 'cyan', 'bold')} {c(prompt, 'bold')}  {c(f'({nav_help})', 'dim')}")
            rendered_lines = 0

            with _raw_posix_tty():
                while True:
                    if rendered_lines:
                        sys.stdout.write(f"\033[{rendered_lines}A")
                    lines_to_draw = []
                    for i, (_, label, hint) in enumerate(normalized):
                        num = f"{i + 1}."
                        if i == idx:
                            pointer = c("❯", "cyan", "bold")
                            lbl = c(f"{num} {label}", "cyan", "bold")
                            hnt = f"  {c(hint, 'dim')}" if hint else ""
                        else:
                            pointer = " "
                            lbl = f"{c(num, 'dim')} {label}"
                            hnt = f"  {c(hint, 'dim')}" if hint else ""
                        lines_to_draw.append(f"  {pointer} {lbl}{hnt}")
                    for line in lines_to_draw:
                        sys.stdout.write(f"\r\033[2K{line}\n")
                    sys.stdout.flush()
                    rendered_lines = len(lines_to_draw)

                    key = read_key()
                    if key in ("UP", "k", "K"):
                        idx = (idx - 1) % len(normalized)
                    elif key in ("DOWN", "j", "J"):
                        idx = (idx + 1) % len(normalized)
                    elif key == "ENTER":
                        chosen_val, chosen_lbl, _ = normalized[idx]
                        sys.stdout.write(f"\033[{rendered_lines}A")
                        for _ in range(rendered_lines):
                            sys.stdout.write("\r\033[2K\n")
                        sys.stdout.write(f"\033[{rendered_lines}A")
                        print(f"    {c('✓', 'green', 'bold')} {chosen_lbl}")
                        return chosen_val
                    elif allow_back and key in ("ESC", "b", "B", "q", "Q", "LEFT"):
                        sys.stdout.write(f"\033[{rendered_lines}A")
                        for _ in range(rendered_lines):
                            sys.stdout.write("\r\033[2K\n")
                        sys.stdout.write(f"\033[{rendered_lines}A")
                        print(f"    {c('↩', 'dim')} {c('Back', 'dim')}")
                        return None
                    elif key and key.isdigit():
                        num_choice = int(key) - 1
                        if 0 <= num_choice < len(normalized):
                            idx = num_choice
                            chosen_val, chosen_lbl, _ = normalized[idx]
                            sys.stdout.write(f"\033[{rendered_lines}A")
                            for _ in range(rendered_lines):
                                sys.stdout.write("\r\033[2K\n")
                            sys.stdout.write(f"\033[{rendered_lines}A")
                            print(f"    {c('✓', 'green', 'bold')} {chosen_lbl}")
                            return chosen_val
        except Exception as exc:  # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, EOFError)):
                raise
            # Any unusual terminal environment falls through cleanly to line input.

    # Non-TTY / line-input mode (works in pipes, IDE runners, CI, SSH without PTY)
    print()
    print(f"  ? {prompt}")
    for i, (_, label, hint) in enumerate(normalized):
        marker = "*" if i == idx else " "
        suffix = f" ({hint})" if hint else ""
        print(f"    {marker} [{i + 1}] {label}{suffix}")
    back_hint = ", b=back" if allow_back else ""
    while True:
        raw = input(f"  Select [1-{len(normalized)}, default={idx + 1}{back_hint}]: ").strip()
        if not raw:
            return normalized[idx][0]
        if allow_back and raw.lower() in ("b", "back", "q", "esc"):
            return None
        if raw.isdigit():
            choice = int(raw) - 1
            if 0 <= choice < len(normalized):
                return normalized[choice][0]
        warn(f"Please enter a number between 1 and {len(normalized)}.")


def prompt_text(prompt, default=None, validator=None, allow_empty=False):
    """Prompt for free-form text with default value and optional validation."""
    default_hint = f" [{c(default, 'cyan')}]" if default not in (None, "") else ""
    while True:
        raw = input(f"  {c('?', 'cyan', 'bold')} {c(prompt, 'bold')}{default_hint}: ").strip()
        val = raw if raw else (default if default is not None else "")
        if not val and not allow_empty:
            warn("A value is required.")
            continue
        if validator is not None:
            ok_val, err_msg = validator(val)
            if not ok_val:
                warn(err_msg)
                continue
        return val


def prompt_confirm(prompt, default=True):
    hint = "Y/n" if default else "y/N"
    while True:
        raw = input(f"  {c('?', 'cyan', 'bold')} {c(prompt, 'bold')} [{hint}]: ").strip().lower()
        if not raw:
            return default
        if raw in ("y", "yes", "1", "true"):
            return True
        if raw in ("n", "no", "0", "false"):
            return False
        warn("Please answer y or n.")
