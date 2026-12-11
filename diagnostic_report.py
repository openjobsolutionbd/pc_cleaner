"""
diagnostic_report.py
--------------
Builds a plain-text "diagnostic report" about this PC and the app, so a
user can email it to the developer and the app can be fixed / made
faster using REAL data from real machines.

Privacy and safety rules:
  * The report is only ever written to a local file. Nothing is sent
    anywhere by this module (the user decides whether to share it).
  * It contains no personal files or file names from the user's folders:
    only category sizes, counts, timings, versions, startup-program
    names, and the app's own recent history/errors. Error messages and
    tracebacks often quote the full path of the file that failed, so any
    file path in them is replaced by "<path>" (see _redact_paths()).
  * The user's name, home folder and computer name are scrubbed out of
    the whole text before it is written (see scrub()).
  * Nothing here ever raises: each section is built independently, and a
    section that fails just says "(unavailable: ...)" instead.
"""

import os
import platform
import re
import sys
import tempfile
import time
from datetime import datetime

import browser_cleaner
import junk_cleaner
import error_log
import cleanup_history
import startup_manager
import startup_timing
import disk_space

REPORT_PREFIX = "diagnostics_"
KEEP_REPORTS = 5

# User names that don't identify anybody; scrubbing them would only
# damage ordinary words in the report ("Administrator rights").
_GENERIC_NAMES = {"administrator", "admin", "user", "default", "public", "guest", "owner"}


def default_folder() -> str:
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    return os.path.join(base, "PCCleaner")


# ---------------------------------------------------------------------------
# Privacy scrubbing
# ---------------------------------------------------------------------------
def _private_replacements() -> list:
    """[(text_to_find, replacement)], longest first, for anything that
    could identify the person: home folder, user name, computer name."""
    found = []
    home = os.path.expanduser("~")
    if home and home not in ("~", "/", "\\") and len(home) >= 3:
        found.append((home, "%USERPROFILE%"))
    for name in (os.environ.get("USERNAME"), os.environ.get("USER"), os.path.basename(home or "")):
        if name and len(name) >= 3 and name.lower() not in _GENERIC_NAMES:
            found.append((name, "<user>"))
    node = platform.node()
    if node and len(node) >= 3 and node.lower() not in _GENERIC_NAMES:
        found.append((node, "<pc>"))
    unique = {}
    for word, repl in found:
        unique.setdefault(word.lower(), (word, repl))
    return sorted(unique.values(), key=lambda pair: len(pair[0]), reverse=True)


def scrub(text: str, replacements: list = None) -> str:
    """Remove the user's home folder, name and computer name from `text`
    (case-insensitive, whole words for names)."""
    pairs = _private_replacements() if replacements is None else replacements
    for word, repl in pairs:
        if os.sep in word or "/" in word or "\\" in word or ":" in word:
            text = re.sub(re.escape(word), repl, text, flags=re.IGNORECASE)
        else:
            text = re.sub(rf"(?<![\w]){re.escape(word)}(?![\w])", repl, text, flags=re.IGNORECASE)
    return text


# A Windows file path inside an error message: drive-letter form with single
# backslashes, doubled ones (how repr() prints them) or forward slashes, or a
# \\server\share UNC path, up to the closing quote or the end of the line.
_PATH_RE = re.compile(
    r"""(?:(?<![A-Za-z])[A-Za-z]:(?:\\{1,2}|/)|\\{2,4}[\w.$-]+\\{1,2})[^'"\r\n]*"""
)


def _redact_paths(text: str) -> str:
    """Replace every file path in `text` with "<path>".

    Error messages quote the file that failed, for example
    "Access is denied: 'C:\\Users\\Me\\AppData\\Local\\Temp\\Salary_Letter.docx'".
    That file name belongs to the user, not to the app, and scrub() only
    removes the user name and home folder, so the name itself would
    otherwise reach the report. Privacy first: an unquoted path swallows
    the rest of its line too.
    """
    return _PATH_RE.sub("<path>", text)


def _redact_traceback(tb: str) -> str:
    """Redact paths in a traceback, except the `File "...", line N` lines:
    those name the app's own source files, which the developer needs."""
    return "\n".join(
        line if line.lstrip().startswith('File "') else _redact_paths(line)
        for line in tb.splitlines()
    )


# ---------------------------------------------------------------------------
# Small Windows-only probes (return None anywhere else, or on any failure)
# ---------------------------------------------------------------------------
def _memory_info():
    """(total_bytes, available_bytes) of physical RAM, or None."""
    if not junk_cleaner.is_windows():
        return None
    try:
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        status = MEMORYSTATUSEX()
        status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return None
        return status.ullTotalPhys, status.ullAvailPhys
    except Exception:
        return None


def _uptime_seconds():
    """Seconds since Windows last booted, or None."""
    if not junk_cleaner.is_windows():
        return None
    try:
        import ctypes

        fn = ctypes.windll.kernel32.GetTickCount64
        fn.restype = ctypes.c_ulonglong
        return int(fn()) // 1000
    except Exception:
        return None


def _format_duration(seconds: int) -> str:
    days, rest = divmod(int(seconds), 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    return f"{days}d {hours}h {minutes}m"


# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------
def _section(title: str, build) -> list:
    try:
        lines = list(build())
    except Exception as exc:   # one broken section must never lose the others
        lines = [f"(unavailable: {type(exc).__name__})"]
    return [f"== {title} =="] + lines + [""]


def _system_lines() -> list:
    lines = [
        f"Windows: {platform.platform()}",
        f"Python: {platform.python_version()} ({'packaged .exe' if getattr(sys, 'frozen', False) else 'script'})",
        f"Running as Administrator: {junk_cleaner.is_admin()}",
        f"CPU cores: {os.cpu_count()}",
    ]
    memory = _memory_info()
    if memory:
        total, available = memory
        lines.append(f"RAM: {junk_cleaner.format_size(total)} total, {junk_cleaner.format_size(available)} free")
    uptime = _uptime_seconds()
    if uptime is not None:
        lines.append(f"Up for: {_format_duration(uptime)} since the last full restart")
    drive = os.environ.get("SYSTEMDRIVE", "C:") + "\\"
    usage = disk_space.get_free_space(drive)
    if usage:
        total, used, free = usage
        lines.append(
            f"System drive {drive}: {junk_cleaner.format_size(total)} total, "
            f"{junk_cleaner.format_size(used)} used, {junk_cleaner.format_size(free)} free"
        )
    return lines


def _category_lines(categories) -> list:
    lines = ["id | badge | needs-admin | folders found/total | size | scan time | note"]
    grand_total = 0
    started = time.perf_counter()
    for cat in categories:
        t0 = time.perf_counter()
        paths = cat.get("paths", [])
        found = sum(1 for p in paths if p and os.path.isdir(p))
        note = ""
        if cat.get("special") == "recycle_bin":
            size = junk_cleaner.get_recycle_bin_size()
        else:
            file_filter = cat.get("file_filter")
            size = sum(junk_cleaner.get_dir_size(p, file_filter=file_filter) for p in paths)
            if any(p and junk_cleaner.is_protected_root(p) for p in paths):
                note = "a folder here is protected and will be refused"
        elapsed = time.perf_counter() - t0
        grand_total += size
        lines.append(
            f"{cat.get('id')} | {cat.get('badge', '?')} | {bool(cat.get('needs_admin'))} | "
            f"{found}/{len(paths)} | {junk_cleaner.format_size(size)} | {elapsed:.2f}s | {note}".rstrip(" |")
        )
    lines.append(
        f"TOTAL reclaimable: {junk_cleaner.format_size(grand_total)}  (full scan took "
        f"{time.perf_counter() - started:.2f}s)"
    )
    return lines


def _startup_lines() -> list:
    items = startup_manager.list_startup_items()
    enabled = [i for i in items if i.get("enabled")]
    lines = [f"{len(items)} item(s): {len(enabled)} enabled, {len(items) - len(enabled)} disabled"]
    for item in items:
        state = "enabled" if item.get("enabled") else "disabled"
        lines.append(f"- {item.get('name')} [{item.get('source')}] {state}")
    return lines


def _browser_lines() -> list:
    profiles = browser_cleaner.get_browser_profiles()
    if not profiles:
        return ["No Chrome/Chrome Beta/Edge profiles found."]
    lines = [f"{len(profiles)} profile(s): " + ", ".join(sorted(profiles))]
    for browser in sorted({browser for browser, _path in profiles.values()}):
        lines.append(f"{browser} running now: {browser_cleaner.is_browser_running(browser)}")
    return lines


def _history_lines() -> list:
    entries = cleanup_history.read_history()[-5:]
    if not entries:
        return ["No cleanups recorded yet."]
    lines = []
    for e in reversed(entries):
        cats = ", ".join(e.get("categories", [])) or "-"
        lines.append(
            f"{e.get('timestamp', '?')} | {e.get('mode', '?')} | "
            f"{junk_cleaner.format_size(e.get('bytes_freed', 0))} freed | {cats}"
        )
    return lines


def _error_lines() -> list:
    errors = error_log.read_errors()
    if not errors:
        return ["No errors logged."]
    lines = [f"{len(errors)} error(s) logged; most recent first:"]
    for e in reversed(errors[-10:]):
        lines.append(
            f"- {e.get('timestamp', '?')} | {e.get('context', '?')} | "
            f"{e.get('error_type', '?')}: {_redact_paths(str(e.get('message', '')))[:200]}"
        )
    for e in reversed(errors[-2:]):
        tb = _redact_traceback(str(e.get("traceback", "")).strip())
        if tb:
            lines.append("")
            lines.append(f"Traceback ({e.get('context', '?')}):")
            lines.append(tb[-1200:])
    return lines


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def build_report(app_version: str, categories, language: str = "en", now: datetime = None) -> str:
    started = time.perf_counter()
    now = now or datetime.now()
    out = [
        "PC Cleaner diagnostic report",
        f"App version: {app_version}",
        f"Created: {now.isoformat(timespec='seconds')}",
        f"Screen language: {language}",
        "This file stays on your PC. Nothing is sent automatically - email it to the developer to help fix problems.",
        "",
    ]
    out += _section("System", _system_lines)
    out += _section("Start-up timing (this launch)", startup_timing.report_lines)
    out += _section("Junk categories (size and scan time)", lambda: _category_lines(categories))
    out += _section("Startup programs", _startup_lines)
    out += _section("Browsers", _browser_lines)
    out += _section("Recent cleanups", _history_lines)
    out += _section("Recent errors", _error_lines)
    out.append(f"Report generated in {time.perf_counter() - started:.2f}s")
    return scrub("\n".join(out))


def write_report(text: str, folder: str = None, now: datetime = None) -> str:
    """Write the report into `folder` and keep only the newest few.
    Returns the file path. Raises OSError if the file can't be written."""
    folder = folder or default_folder()
    now = now or datetime.now()
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{REPORT_PREFIX}{now.strftime('%Y%m%d_%H%M%S')}.txt")
    with open(path, "w", encoding="utf-8", newline="\r\n") as f:
        f.write(text + "\n")
    _prune_old_reports(folder)
    return path


def _prune_old_reports(folder: str, keep: int = KEEP_REPORTS) -> None:
    try:
        names = sorted(
            n for n in os.listdir(folder) if n.startswith(REPORT_PREFIX) and n.endswith(".txt")
        )
        for old in names[:-keep]:
            try:
                os.remove(os.path.join(folder, old))
            except OSError:
                pass
    except OSError:
        pass


def generate(app_version: str, categories, language: str = "en", folder: str = None):
    """Build and save a report. Returns the file path, or None if it
    could not be created. Never raises."""
    try:
        return write_report(build_report(app_version, categories, language), folder)
    except Exception:
        return None
