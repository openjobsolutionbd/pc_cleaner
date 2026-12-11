"""
startup_timing.py
-----------------
A tiny stopwatch for the app's own start-up, so the diagnostic report can
show WHERE the time went on a real PC when the window is slow to appear.

It records two different things, because they point at different causes:

  * how long the Python process had already been alive when PC Cleaner's
    own code began - that is Python itself starting up, plus anything
    Windows or an antivirus does to python.exe and its files first. If
    this number is big, the delay is NOT in PC Cleaner;
  * how long each step of PC Cleaner's own start-up took after that
    (loading the modules, creating the window, building the screen,
    showing it, finishing the first scan).

Nothing here is saved or sent anywhere: the numbers only live in memory
for the current run and appear in the local diagnostic report. Nothing
here can raise - a stopwatch must never be the thing that breaks start-up.

Import this module FIRST (before tkinter etc.) so loading the other
modules is counted too.
"""

import os
import time

_T0 = time.perf_counter()
_marks: list[tuple[str, float]] = []   # (label, seconds since this module was loaded)

_WINDOWS_EPOCH_TO_UNIX = 11644473600   # seconds between 1601-01-01 and 1970-01-01


def _age_from_filetime(created_ticks: int, now_unix: float):
    """Seconds since a Windows process-creation time (FILETIME: 100 ns
    ticks since 1601-01-01), or None if the result is not believable
    (clock changes, bad data)."""
    age = now_unix - (created_ticks / 1e7 - _WINDOWS_EPOCH_TO_UNIX)
    return age if 0 <= age < 3600 else None


def _process_age_seconds():
    """How long this process has been alive (Windows only), or None."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined, unused-ignore]
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        kernel32.GetProcessTimes.restype = wintypes.BOOL
        created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
        ok = kernel32.GetProcessTimes(
            kernel32.GetCurrentProcess(),
            ctypes.byref(created), ctypes.byref(exited), ctypes.byref(kernel), ctypes.byref(user),
        )
        if not ok:
            return None
        ticks = (created.dwHighDateTime << 32) | created.dwLowDateTime
        return _age_from_filetime(ticks, time.time())
    except Exception:
        return None


PROCESS_AGE_AT_START = _process_age_seconds()


def mark(label: str) -> None:
    """Record that a start-up step has just finished."""
    _marks.append((label, time.perf_counter() - _T0))


def mark_once(label: str) -> None:
    """Like mark(), but only the first time (later calls are ignored)."""
    if all(existing != label for existing, _ in _marks):
        mark(label)


def report_lines() -> list:
    """Plain-English lines for the diagnostic report."""
    if PROCESS_AGE_AT_START is None:
        lines = ["Before PC Cleaner's own code started (Python start-up, antivirus checks): not measurable"]
    else:
        lines = [
            "Before PC Cleaner's own code started (Python start-up, antivirus checks): "
            f"{PROCESS_AGE_AT_START:.2f}s"
        ]
    if not _marks:
        lines.append("(no start-up steps were recorded for this run)")
        return lines
    lines += [f"{label}: {seconds:.2f}s after PC Cleaner's code started" for label, seconds in _marks]
    shown = dict(_marks).get("window shown")
    if PROCESS_AGE_AT_START is not None and shown is not None:
        lines.append(f"TOTAL from launch to the window being shown: about {PROCESS_AGE_AT_START + shown:.2f}s")
    return lines
