"""
speed_test.py
-------------
Measures, on YOUR computer, how fast each way of deleting lots of small files
really is - so PC Cleaner can use the fastest one instead of guessing.

What it does
  1. Makes its own throw-away folder inside your Temp folder and fills it with
     made-up files (it never touches anything that is not its own).
  2. Deletes that test data with each method in turn, timing every one:
       * PC Cleaner's older way (one file after another)
       * PC Cleaner's newer way (several files at the same moment), 2/4/8 at once
       * Windows' own "del" + "rd" commands          (Windows only)
       * Windows' own "robocopy" empty-folder trick   (Windows only)
       * "rmx", a free fast-delete tool                (only if you installed it)
  3. Prints a table and saves it as speed_test_result.txt - send that file.

Safety: every delete is allowed ONLY inside the throw-away folder this run made
(checked before each one, see _guard). Nothing is sent over the network.

Run:  Speed_Test.bat      (or:  python speed_test.py --files 8000 --rounds 2)
"""

import argparse
import datetime
import os
import platform
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

import junk_cleaner

_PREFIX = "pccleaner_speedtest_"
_MARKER = ".pccleaner_speedtest_marker"
_CMD_SPECIAL_CHARS = set('%&^!<>|"')


# ---------------------------------------------------------------------------
# Safety: only ever delete inside the folder this run created itself
# ---------------------------------------------------------------------------
class NotOurFolder(RuntimeError):
    pass


def _guard(path: str, run_root: str) -> None:
    """Raise unless `path` is the throw-away work folder inside this run's own
    root folder (which must carry our marker file). Checked before every delete."""
    real_root = os.path.realpath(run_root)
    real_path = os.path.realpath(path)
    if not os.path.basename(real_root).startswith(_PREFIX):
        raise NotOurFolder(f"not a speed-test folder: {run_root}")
    if not os.path.isfile(os.path.join(real_root, _MARKER)):
        raise NotOurFolder("marker file missing - this folder was not made by this tool")
    if os.path.dirname(real_path) != real_root:
        raise NotOurFolder(f"refusing to delete outside the test folder: {path}")


# ---------------------------------------------------------------------------
# Test data
# ---------------------------------------------------------------------------
def build_tree(work: str, files: int, seed: int = 1) -> int:
    """Fill `work` with `files` small files (1-4 KB) spread over folders two
    levels deep, a bit like a Temp or cache folder. Returns the file count."""
    rng = random.Random(seed)
    per_folder = 40
    folder_count = max(1, files // per_folder)
    folders = []
    for i in range(folder_count):
        top = os.path.join(work, f"d{i % max(1, folder_count // 4)}")
        folder = os.path.join(top, f"s{i}")
        os.makedirs(folder, exist_ok=True)
        folders.append(folder)
    jobs = [(folders[i % folder_count], i, rng.randint(1000, 4000)) for i in range(files)]

    def write(job):
        folder, i, size = job
        with open(os.path.join(folder, f"file_{i}.tmp"), "wb") as handle:
            handle.write(b"x" * size)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(write, jobs))
    return files


def count_left(work: str) -> int:
    return sum(len(names) for _folder, _dirs, names in os.walk(work))


# ---------------------------------------------------------------------------
# The methods being compared. Each takes the work folder and empties it.
# ---------------------------------------------------------------------------
def method_python_one_by_one(work: str, run_root: str) -> None:
    junk_cleaner.delete_dir_contents(work)


def make_python_pooled(file_workers: int):
    def run(work: str, run_root: str) -> None:
        junk_cleaner.delete_many([(work, None)], workers=1, file_workers=file_workers)
    return run


def delbat_text(work: str) -> str:
    """The two commands people use for fast deletes on Windows: `del` for the
    files, then `rd` for the folders left behind (the folder itself stays)."""
    return (
        "@echo off\r\n"
        f'del /f /s /q "{work}\\*" >nul 2>&1\r\n'
        f'for /d %%d in ("{work}\\*") do rd /s /q "%%d"\r\n'
    )


def method_cmd_del_rd(work: str, run_root: str) -> None:
    if _CMD_SPECIAL_CHARS & set(work):
        raise RuntimeError("path contains characters cmd.exe can't take safely - skipped")
    script = os.path.join(run_root, "del_rd.bat")
    with open(script, "w", newline="") as handle:
        handle.write(delbat_text(work))
    subprocess.run(["cmd", "/c", script], capture_output=True, check=False)


def robocopy_args(empty: str, work: str) -> list:
    """Mirror an EMPTY folder onto `work`, which makes robocopy delete everything in it."""
    return ["robocopy", empty, work, "/MIR", "/MT:16", "/R:0", "/W:0", "/NFL", "/NDL", "/NJH", "/NJS", "/NP"]


def method_robocopy(work: str, run_root: str) -> None:
    empty = os.path.join(run_root, "empty")
    os.makedirs(empty, exist_ok=True)
    result = subprocess.run(robocopy_args(empty, work), capture_output=True, check=False)
    if result.returncode >= 8:
        raise RuntimeError(f"robocopy reported an error (exit code {result.returncode})")


def method_rmx(work: str, run_root: str) -> None:
    result = subprocess.run(["rmx", "-rf", work], capture_output=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"rmx exit code {result.returncode}")
    os.makedirs(work, exist_ok=True)   # rmx removes the folder itself; put it back


def _windows_only() -> bool:
    return os.name == "nt"


def _rmx_installed() -> bool:
    return shutil.which("rmx") is not None


# name -> (what to show, can it run here?, function)
METHODS = {
    "python-1": ("PC Cleaner older way: one file at a time", lambda: True, method_python_one_by_one),
    "python-2": ("PC Cleaner newer way: 2 files at once", lambda: True, make_python_pooled(2)),
    "python-4": ("PC Cleaner newer way: 4 files at once", lambda: True, make_python_pooled(4)),
    "python-8": ("PC Cleaner newer way: 8 files at once", lambda: True, make_python_pooled(8)),
    "cmd-del-rd": ("Windows commands: del + rd", _windows_only, method_cmd_del_rd),
    "robocopy": ("Windows robocopy empty-folder trick", _windows_only, method_robocopy),
    "rmx": ("rmx (free tool, only if installed)", _rmx_installed, method_rmx),
}
BASELINE = "python-1"


# ---------------------------------------------------------------------------
# Running and reporting
# ---------------------------------------------------------------------------
def time_method(name: str, run_root: str, files: int, seed: int) -> tuple:
    """Build fresh test data, delete it with method `name`, return
    (seconds, files_left_behind)."""
    _label, _available, function = METHODS[name]
    work = os.path.join(run_root, "work")
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    build_tree(work, files, seed)
    time.sleep(0.5)   # let the file system settle after creating the files
    _guard(work, run_root)
    started = time.perf_counter()
    function(work, run_root)
    seconds = time.perf_counter() - started
    return seconds, count_left(work)


def summarise(results: dict, files: int) -> str:
    """results: {method: {"times": [seconds...], "left": [n...], "error": str|None}}"""
    rows = []
    baseline_times = results.get(BASELINE, {}).get("times") or []
    baseline = min(baseline_times) if baseline_times else None
    for name, info in results.items():
        label = METHODS[name][0]
        if info["error"] or not info["times"]:
            rows.append((float("inf"), f"  {label:<48} did not run: {info['error'] or 'no result'}"))
            continue
        best, middle = min(info["times"]), statistics.median(info["times"])
        speed = f"{files / best:>8,.0f} files/s"
        versus = f"x{baseline / best:4.2f}" if baseline else "   - "
        left = max(info["left"])
        note = f"   ({left} files NOT deleted)" if left else ""
        rows.append((best, f"  {label:<48} best {best:6.2f}s  median {middle:6.2f}s  {speed}  {versus}{note}"))
    rows.sort(key=lambda row: row[0])
    lines = ["  (x = how many times faster than 'one file at a time'; higher is better)", ""] + [text for _, text in rows]
    fastest = next((text for seconds, text in rows if seconds != float("inf")), None)
    if fastest:
        lines += ["", "FASTEST ON THIS PC: " + fastest.strip().split("  best")[0].strip()]
    return "\n".join(lines)


def header(files: int, rounds: int) -> str:
    return "\n".join([
        "PC Cleaner speed test",
        f"Date          : {datetime.datetime.now().isoformat(timespec='seconds')}",
        f"Windows/OS    : {platform.platform()}",
        f"Python        : {platform.python_version()}",
        f"CPU threads   : {os.cpu_count()}",
        f"Test data     : {files:,} small files per run, {rounds} round(s) per method",
    ])


def run_all(methods: list, files: int, rounds: int, out=print) -> dict:
    run_root = tempfile.mkdtemp(prefix=_PREFIX)
    with open(os.path.join(run_root, _MARKER), "w") as handle:
        handle.write("created by speed_test.py; safe to delete\n")
    results: dict[str, dict] = {name: {"times": [], "left": [], "error": None} for name in methods}
    try:
        for round_number in range(rounds):
            shift = round_number % len(methods)
            for name in methods[shift:] + methods[:shift]:    # different order each round, to be fair
                out(f"  round {round_number + 1}/{rounds}: {METHODS[name][0]} ...")
                try:
                    seconds, left = time_method(name, run_root, files, seed=round_number + 1)
                except Exception as exc:    # one method failing must not stop the others
                    results[name]["error"] = f"{type(exc).__name__}: {exc}"
                    continue
                results[name]["times"].append(seconds)
                results[name]["left"].append(left)
    finally:
        if os.path.basename(os.path.realpath(run_root)).startswith(_PREFIX):
            shutil.rmtree(run_root, ignore_errors=True)
    return results


def main(argv=None, out=print) -> int:
    parser = argparse.ArgumentParser(description="Measure how fast each way of deleting many small files is.")
    parser.add_argument("--files", type=int, default=8000, help="small files per test (default 8000)")
    parser.add_argument("--rounds", type=int, default=2, help="how many times each method is timed (default 2)")
    parser.add_argument("--methods", default="", help="comma-separated subset, e.g. python-1,python-4")
    parser.add_argument("--out", default="speed_test_result.txt", help="where to save the result")
    args = parser.parse_args(argv)

    wanted = [m.strip() for m in args.methods.split(",") if m.strip()] or list(METHODS)
    unknown = [m for m in wanted if m not in METHODS]
    if unknown:
        out(f"Unknown method(s): {', '.join(unknown)}. Known: {', '.join(METHODS)}")
        return 2
    methods = [m for m in wanted if METHODS[m][1]()]
    skipped = [m for m in wanted if m not in methods]
    if BASELINE not in methods:
        methods.insert(0, BASELINE)   # everything is compared against it

    out(header(args.files, args.rounds))
    out("")
    if skipped:
        out("Not available on this PC (skipped): " + ", ".join(METHODS[m][0] for m in skipped))
        out("")
    out("Running - this can take a few minutes. Please do not use the PC heavily meanwhile.")
    results = run_all(methods, args.files, args.rounds, out)

    report = header(args.files, args.rounds) + "\n\n" + summarise(results, args.files) + "\n"
    out("")
    out(report)
    try:
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(report)
        out(f"Saved to: {os.path.abspath(args.out)}")
    except OSError as exc:
        out(f"(Could not save the result file: {exc})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
