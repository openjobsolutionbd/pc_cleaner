"""
junk_cleaner.py
----------------
Platform-agnostic core logic for the PC Cleaner app:
- calculating folder sizes
- deleting folder *contents* (never the folder itself)
- formatting byte sizes
- the list of "junk" categories and where they live on a Windows machine

This file has NO Tkinter / GUI code and NO code that only runs on Windows,
except where explicitly guarded by `if os.name == "nt"`. That's what makes
it possible to unit-test the risky parts (deletion) on any OS.
"""

import ntpath
import os
import stat
import threading
import ctypes
import ctypes.wintypes
from concurrent.futures import ThreadPoolExecutor

import browser_cleaner


# ---------------------------------------------------------------------------
# Basic helpers
# ---------------------------------------------------------------------------

def format_size(num_bytes: int) -> str:
    """Human readable size, Bengali-friendly units (KB/MB/GB same as Windows)."""
    if num_bytes < 0:
        num_bytes = 0
    step = 1024.0
    units = ("B", "KB", "MB", "GB", "TB", "PB")
    value = float(num_bytes)
    for i, unit in enumerate(units):
        if unit == "B":
            if value < step:
                return f"{int(value)} B"
        elif i == len(units) - 1 or round(value, 1) < step:
            # Compare the ROUNDED value: 1,048,575 bytes is 1023.999 KB,
            # which prints as "1024.0 KB" - it must roll over to "1.0 MB".
            return f"{value:.1f} {unit}"
        value /= step


# ---------------------------------------------------------------------------
# Root / critical-folder protection
# ---------------------------------------------------------------------------
#
# Used by delete_dir_contents() below (so NO cleaning category can ever
# be pointed at a drive root or a critical folder - e.g. if the TEMP
# environment variable has been set to the user's Documents folder), and
# used by delete_dir_contents().
#
# is_protected_root() rejects:
#   - a drive root itself ("C:\", "C:/", "/")
#   - well-known critical OS/user folders, matched exactly (not just a
#     prefix check) so a *subfolder* of e.g. Documents is still allowed -
#     only the critical folder itself is blocked.

_PROTECTED_FOLDER_NAMES = {
    "windows", "program files", "program files (x86)", "programdata",
    "users", "system32", "syswow64", "boot", "recovery",
    "windows.old", "$recycle.bin", "perflogs",
}

_PROTECTED_USER_FOLDER_NAMES = {
    "documents", "desktop", "pictures", "downloads", "videos", "music",
    "onedrive", "appdata",
}


def is_drive_root(path: str) -> bool:
    """True for "C:\\", "C:/", "D:\\", or POSIX "/" (used in tests).

    Deliberately checks the raw string rather than relying on
    os.path.splitdrive/ntpath, because this app must recognize Windows
    drive letters correctly even in a Linux dev/test sandbox where
    ntpath-specific parsing isn't the default — the app itself only
    ever runs on Windows, but its safety checks are unit-tested here.
    """
    if not path:
        return False
    p = path.strip()
    if p in ("/", "\\"):
        return True
    # Windows drive root: exactly "X:", "X:\", or "X:/"
    if len(p) >= 2 and p[1] == ":" and p[0].isalpha():
        rest = p[2:]
        return rest in ("", "\\", "/")
    return False


def _split_path_parts(path: str) -> list:
    """Splits a path into its component folder names, accepting both
    "\\" and "/" as separators regardless of the current OS — needed
    because these Windows-style paths are also exercised by unit tests
    running on Linux, where os.path wouldn't treat "\\" as a separator.
    """
    normalized = path.replace("\\", "/")
    return [part for part in normalized.split("/") if part]


def _clean_path_text(path: str) -> str:
    """The path as Windows itself would read it, for the protected-folder
    check: "..", "." and mixed "/" "\\" are resolved, and the "\\\\?\\" long-path
    prefix is dropped. Without this, "C:\\Windows\\.." (which IS the C:
    drive root) or "...\\Temp\\..\\Documents" would not look protected."""
    text = ntpath.normpath(path.strip())
    for prefix in ("\\\\?\\", "\\\\.\\"):
        if text.startswith(prefix):
            text = text[len(prefix):]
    return text


def _is_protected_spelling(text: str) -> bool:
    """The name-based check on ONE already-cleaned spelling of a path."""
    if is_drive_root(text):
        return True

    # Windows ignores trailing dots and spaces ("C:\\Windows." is C:\\Windows),
    # so they must not be able to hide a protected name.
    parts = [part.rstrip(". ") for part in _split_path_parts(text)]
    parts = [part for part in parts if part]
    if not parts:
        return True

    base = parts[-1].lower()

    if base in _PROTECTED_FOLDER_NAMES:
        return True

    # User-profile-level folders like Documents/Desktop/Downloads are only
    # protected when they sit directly under a user's home folder
    # (…\Users\<n>\Documents), not if some other folder happens to
    # share that name deeper in a path.
    if base in _PROTECTED_USER_FOLDER_NAMES:
        parent = parts[-2].lower() if len(parts) >= 2 else ""
        grandparent = parts[-3].lower() if len(parts) >= 3 else ""
        if parent == "users" or grandparent == "users":
            return True

    return False


def _long_path_name(path: str) -> str:
    """Windows only: `path` with any 8.3 short names (C:\\PROGRA~1) written
    out in full (C:\\Program Files). Python's own realpath() only does this
    in newer versions, so Windows is asked directly. Returns `path`
    unchanged when not on Windows, when the path doesn't exist, or on any error."""
    if not is_windows():
        return path
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined, unused-ignore]
        buffer = ctypes.create_unicode_buffer(32768)
        length = kernel32.GetLongPathNameW(path, buffer, len(buffer))
        return buffer.value if 0 < length < len(buffer) else path
    except Exception:
        return path


def _followed_link_targets(path: str, max_hops: int = 8) -> list:
    """If `path` is a symlink or a Windows junction, the folders reached by
    following it (and any further links on the way), one entry per hop.
    Empty for an ordinary folder. os.readlink() is used because
    realpath() is not guaranteed to see through a junction on every
    Python/Windows version. A link loop stops after `max_hops`."""
    targets = []
    current = path
    for _ in range(max_hops):
        try:
            target = os.readlink(current)
        except (OSError, ValueError):
            break   # not a link (or unreadable): nothing more to follow
        current = os.path.normpath(os.path.join(os.path.dirname(current), target))
        targets.append(current)
    return targets


def _spellings_to_judge(path: str) -> list:
    """Every way of writing the folder `path` really is: as given, with
    short names expanded, with symlinks resolved, and each place a
    symlink/junction chain leads to."""
    spellings = [path]
    if os.path.lexists(path):
        candidates = [path] + _followed_link_targets(path)
        for candidate in candidates:
            spellings += [candidate, _long_path_name(candidate), os.path.realpath(candidate)]
    return spellings


def is_protected_root(path: str) -> bool:
    """True if `path` is a drive root or a well-known critical folder that
    should never be scanned/emptied/deleted as a whole — e.g. the user's
    own Documents folder, or C:\\Windows.

    A SUBFOLDER of a protected folder (e.g. "C:\\Users\\Me\\Documents\\Old")
    is NOT protected by this check — only the critical folder itself is.
    This matches the app's guarantee ("root folders/drives are never
    deleted") without also blocking legitimate cleanup inside e.g.
    Downloads or a user's home directory.

    The path is judged by what it REALLY is, not how it is spelled:
      * "..", "." and mixed slashes are resolved, trailing dots/spaces
        and the long-path prefix are ignored;
      * if the path exists, every place it can lead to is checked too:
        short 8.3 names such as "C:\\PROGRA~1" are written out in full, and a
        symlink/junction (or a chain of them) is followed to its target.
      If any of these is a protected folder, the path is protected, and
      if it can't be worked out at all, it is refused rather than risked.
    """
    if not path:
        return True  # empty/None path is never safe to act on

    try:
        return any(_is_protected_spelling(_clean_path_text(s)) for s in _spellings_to_judge(path) if s)
    except (OSError, ValueError):
        return True   # can't tell where it really points: refuse rather than risk it


def get_dir_size(path: str, file_filter=None) -> int:
    """Recursively sum the size of every file under `path`.
    Never raises: unreadable/locked files are simply skipped (counted as 0).
    Returns 0 if the path doesn't exist.

    file_filter: optional callable(filename: str) -> bool, with exactly
        the same meaning as in delete_dir_contents(): when given, only
        files directly inside `path` whose name satisfies the filter are
        counted, and subdirectories are skipped entirely. This keeps a
        scan's size in step with what cleaning would really delete (e.g.
        the Thumbnail Cache category only removes thumbcache_* files, so
        the rest of the Explorer folder must not be counted as
        reclaimable).

    Uses os.scandir() rather than os.walk() + os.path.getsize(): os.walk()
    already uses scandir() internally, but it throws away the per-entry
    type/stat info it gathered and hands back plain filename strings, so
    calling os.path.getsize()/os.path.islink() on those triggers a second,
    redundant stat() syscall per file. Reading straight from the DirEntry
    objects instead reuses the info from the original directory listing
    wherever the OS provides it for free — a well-documented 2-20x win on
    Windows especially, which matters here since browser cache folders
    (now scanned for every profile, see _chromium_cache_paths) can easily
    contain thousands of small files.
    """
    if not path or not os.path.isdir(path):
        return 0

    total = 0
    try:
        with os.scandir(path) as it:
            for entry in it:
                try:
                    if entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if file_filter is not None:
                            continue  # mirrors delete_dir_contents
                        total += get_dir_size(entry.path)
                    else:
                        if file_filter is not None and not file_filter(entry.name):
                            continue
                        total += entry.stat(follow_symlinks=False).st_size
                except OSError:
                    # File vanished, or permission denied — skip, don't crash.
                    continue
    except OSError:
        # Directory vanished or became unreadable between the isdir()
        # check above and opening it — treat as "nothing found here".
        return total
    return total


def _is_link_or_reparse_point(entry) -> bool:
    """True for a symlink, a Windows junction, or any other reparse point.
    Used for entries *inside* a folder being cleaned: we never follow or
    delete these (same rule as the top level), because removing/entering
    one could touch whatever it points at. If the type can't be read at
    all, treat it as unsafe and leave it alone.
    """
    try:
        if entry.is_symlink():
            return True
        attrs = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
        return bool(attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    except OSError:
        return True


def _remove_file(path: str) -> None:
    """os.remove() that also copes with a file marked read-only.

    On Windows, deleting a read-only file fails with PermissionError just
    like a file that is genuinely in use — but a read-only file (typical
    leftovers from installers, Office or git in Temp) is perfectly
    deletable once the read-only bit is cleared. Only that one bit is
    touched. If the file still can't be removed afterwards (it really is
    in use), its original permissions are put back and the error is
    raised, so the caller skips it exactly as before.
    """
    try:
        os.remove(path)
        return
    except PermissionError:
        mode = os.stat(path).st_mode
        if mode & stat.S_IWRITE:
            raise   # already writable, so not a read-only problem: genuinely denied / in use
    os.chmod(path, mode | stat.S_IWRITE)
    try:
        os.remove(path)
    except OSError:
        try:
            os.chmod(path, mode)
        except OSError:
            pass
        raise


def _remove_tree_best_effort(path: str, summary: dict, on_file=None) -> bool:
    """Delete `path` and everything inside it, one entry at a time, and
    NEVER stop at a file that can't be removed.

    This replaces shutil.rmtree(), which aborts the whole folder at the
    first locked/in-use file: everything it hadn't reached yet was left
    behind even though it could have been deleted, and none of the bytes
    already removed were counted. Here a locked file is recorded in
    summary["skipped"] and the loop carries on with the rest.

    Only summary["deleted_bytes"] (bytes actually removed) and
    summary["skipped"] are updated; the caller decides how to count
    this folder itself. Symlinks/junctions inside are left untouched.

    Returns True if `path` itself was removed (i.e. everything inside it
    could be removed), False if something had to be left behind.
    """
    try:
        entries = list(os.scandir(path))
    except OSError:
        summary["skipped"].append(path)
        return False

    all_gone = True
    for entry in entries:
        full = entry.path

        if _is_link_or_reparse_point(entry):
            summary["skipped"].append(full)
            all_gone = False
            continue

        try:
            is_dir = entry.is_dir(follow_symlinks=False)
        except OSError:
            summary["skipped"].append(full)
            all_gone = False
            continue

        if is_dir:
            if not _remove_tree_best_effort(full, summary, on_file):
                all_gone = False
            continue

        try:
            size = entry.stat(follow_symlinks=False).st_size
        except OSError:
            size = 0
        try:
            _remove_file(full)
        except OSError:
            # In use / permission denied: skip just this file, keep going.
            summary["skipped"].append(full)
            all_gone = False
            continue
        summary["deleted_bytes"] += size
        if on_file:
            on_file(full)

    if not all_gone:
        return False
    try:
        os.rmdir(path)
    except OSError:
        summary["skipped"].append(path)
        return False
    return True


# How many files are removed at the same moment, shared by every folder being
# cleaned. Removing small files is mostly waiting (file system, antivirus), so
# several at once finish much sooner than one by one. Set to 1 for the old
# strictly one-at-a-time behaviour.
FILE_WORKERS = 4

_BATCH_SIZE = 200      # files handed to a worker at a time: big enough to be cheap, small enough to share fairly
_MAX_BATCHES_WAITING = 16   # the folder scan pauses when this many batches are queued (keeps memory small)


def _remove_batch(batch: list, on_file=None) -> tuple:
    """Worker task: remove each (path, size, folder) in `batch`.
    Returns (bytes_freed, files_removed, [(path, folder) that could not be removed])."""
    freed = removed = 0
    failed = []
    for full, size, folder in batch:
        try:
            _remove_file(full)
        except OSError:
            failed.append((full, folder))   # in use / permission denied: skip just this file
            continue
        freed += size
        removed += 1
        if on_file:
            on_file(full)
    return freed, removed, failed


def _delete_entries_pooled(path: str, entries: list, summary: dict, on_file, pool) -> None:
    """The same job as the plain loop in delete_dir_contents(), with the same
    results, but the files are removed by the threads of `pool`.

    One thread (this one) walks the folders and hands files over in batches;
    the pool removes them. Only when every file is dealt with are the
    now-empty folders removed, deepest first, so a folder is only ever
    removed once everything inside it has been. Nothing is decided
    differently from the plain loop: links/junctions are never entered or
    removed, a file that can't be removed is just skipped (and its folders
    are left in place), and only bytes really removed are counted.
    """
    slots = threading.BoundedSemaphore(_MAX_BATCHES_WAITING)
    handed_over = []          # (future, is_top_level_batch), in the order handed over
    parent_of: dict[str, str] = {}   # folder -> the folder it sits in
    keep = set()              # folders that must NOT be removed (something is left inside)
    folders_deepest_first = []

    def hand_over(batch, top_level):
        slots.acquire()
        future = pool.submit(_remove_batch, batch, on_file)
        future.add_done_callback(lambda _f: slots.release())
        handed_over.append((future, top_level))

    def keep_with_parents(folder):
        while folder != path and folder not in keep:
            keep.add(folder)
            folder = parent_of.get(folder, path)

    waiting = []              # files of sub-folders not yet handed over

    def walk(folder):
        try:
            inside = list(os.scandir(folder))
        except OSError:
            summary["skipped"].append(folder)
            keep_with_parents(folder)
            return
        for entry in inside:
            full = entry.path
            if _is_link_or_reparse_point(entry):
                summary["skipped"].append(full)
                keep_with_parents(folder)
                continue
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                summary["skipped"].append(full)
                keep_with_parents(folder)
                continue
            if is_dir:
                parent_of[full] = folder
                walk(full)
                folders_deepest_first.append(full)
                continue
            try:
                size = entry.stat(follow_symlinks=False).st_size
            except OSError:
                size = 0
            waiting.append((full, size, folder))
            if len(waiting) >= _BATCH_SIZE:
                batch = waiting[:]
                waiting.clear()
                hand_over(batch, False)

    top_files = []
    try:
        for entry in entries:
            full = entry.path
            # Never follow or delete symlinks or junctions, file or folder.
            if _is_link_or_reparse_point(entry):
                continue
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                summary["skipped"].append(full)
                continue
            if is_dir:
                parent_of[full] = path
                walk(full)
                folders_deepest_first.append(full)
                continue
            try:
                size = entry.stat(follow_symlinks=False).st_size
            except OSError:
                size = 0
            top_files.append((full, size, path))
            if len(top_files) >= _BATCH_SIZE:
                batch = top_files[:]
                top_files.clear()
                hand_over(batch, True)
        if waiting:
            hand_over(waiting[:], False)
        if top_files:
            hand_over(top_files[:], True)
    finally:
        # Even if the walk failed part-way, never leave batches running behind our back.
        for future, _ in handed_over:
            try:
                future.result()
            except Exception:
                pass

    for future, top_level in handed_over:
        freed, removed, failed = future.result()
        summary["deleted_bytes"] += freed
        if top_level:
            summary["deleted_files"] += removed
        for full, folder in failed:
            summary["skipped"].append(full)
            if folder != path:
                keep_with_parents(folder)

    for folder in folders_deepest_first:
        if folder in keep:
            continue
        try:
            os.rmdir(folder)
        except OSError:
            summary["skipped"].append(folder)
            keep_with_parents(parent_of[folder])
            continue
        if parent_of[folder] == path:
            summary["deleted_dirs"] += 1


def delete_dir_contents(path: str, log=None, file_filter=None, on_file=None, file_pool=None) -> dict:
    """Delete everything INSIDE `path`, but keep `path` itself.

    This is the safety-critical function: it must never delete the
    category's root folder (e.g. never delete the Temp folder itself,
    only what's inside it), and it must never raise on a locked file —
    it should just skip that file and keep going.

    file_filter: optional callable(filename: str) -> bool. When given,
        only files whose name satisfies the filter are deleted; files
        that don't match are silently skipped (not counted as skipped).
        Subdirectories are also skipped entirely when a filter is active,
        because the filter is defined per filename and a directory has no
        meaningful single filename to test against. This is intentional
        for categories like Thumbnail Cache where only specific *.db
        files should be removed and the rest of the folder left intact.

    Symlinks (both file-symlinks and dir-symlinks) are always skipped —
    deleting a symlink target could break other applications that depend
    on it, so we never touch them even when they appear inside a temp
    folder (this applies to symlinks/junctions nested inside
    subfolders too).

    A locked file inside a subfolder only skips THAT file: everything
    else in the subfolder is still deleted, and deleted_bytes counts
    exactly the bytes that were really removed (see
    _remove_tree_best_effort). deleted_dirs counts top-level
    subfolders that were removed completely.

    file_pool: optional ThreadPoolExecutor. When given (and no file_filter
        is active), the files are removed by its threads instead of one by
        one, with exactly the same results - see _delete_entries_pooled().
        on_file is then called from several threads at once.

    Returns a summary dict: {"deleted_bytes", "deleted_files",
    "deleted_dirs", "skipped": [list of paths that could not be removed],
    "refused": True if `path` is a drive root / protected folder and
    nothing was touched}.
    """
    summary = {"deleted_bytes": 0, "deleted_files": 0, "deleted_dirs": 0, "skipped": [], "refused": False}
    if log is None:
        log = lambda msg: None

    if not path or not os.path.isdir(path):
        log(f"Path not found, skipping: {path}")
        return summary

    # Hard safety guarantee: never empty a drive root or a critical
    # system/personal folder, whatever category or setting pointed us at
    # it (a mis-set TEMP variable is the realistic way this could happen).
    if is_protected_root(path):
        log(f"Refused to clean a protected folder, skipping: {path}")
        summary["refused"] = True
        return summary

    # os.scandir() instead of os.listdir(): each DirEntry carries cached
    # type info from the directory listing itself, so is_symlink()/
    # is_dir() below don't need their own separate stat() syscall the way
    # os.path.islink()/os.path.isdir() on a plain filename would (see
    # get_dir_size() for the same reasoning, in more detail).
    try:
        entries = list(os.scandir(path))
    except OSError:
        log(f"Path not found, skipping: {path}")
        return summary

    if file_pool is not None and file_filter is None:
        _delete_entries_pooled(path, entries, summary, on_file, file_pool)
        entries = []   # all handled above

    for entry in entries:
        full = entry.path

        # Never follow or delete symlinks or Windows junctions (any reparse
        # point), file or directory. A junction is NOT reported as a symlink,
        # so checking is_symlink() alone would walk straight into whatever
        # folder it points at and empty that.
        if _is_link_or_reparse_point(entry):
            continue

        try:
            if entry.is_dir(follow_symlinks=False):
                # When a filter is active we only remove individual files
                # that match it, so skip subdirectories entirely.
                if file_filter is not None:
                    continue
                if _remove_tree_best_effort(full, summary, on_file):
                    summary["deleted_dirs"] += 1
            else:
                # Apply the per-filename filter if one was provided.
                if file_filter is not None and not file_filter(entry.name):
                    continue
                try:
                    size_before = entry.stat(follow_symlinks=False).st_size
                except OSError:
                    size_before = 0
                _remove_file(full)
                summary["deleted_bytes"] += size_before
                summary["deleted_files"] += 1
                if on_file:
                    on_file(full)
        except OSError:
            # File is in use / permission denied — normal and expected for
            # some temp files. Skip it, don't stop the whole cleanup.
            summary["skipped"].append(full)
            continue

    if summary["skipped"]:
        log(f"{len(summary['skipped'])} file(s)/folder(s) skipped because they were in use (normal)")

    return summary


# How many separate folders are cleaned at the same moment. Deleting many
# small files spends most of its time waiting on the disk / file system,
# so two folders at once finish noticeably sooner than one after another,
# while staying gentle on slow (HDD) disks. Set to 1 to go back to the old
# strictly one-at-a-time behaviour.
CLEAN_WORKERS = 2


def _paths_overlap(a: str, b: str) -> bool:
    """True if folder `a` is the same as, inside, or around folder `b`."""
    a = os.path.normcase(os.path.realpath(a)).rstrip("\\/")
    b = os.path.normcase(os.path.realpath(b)).rstrip("\\/")
    return a == b or a.startswith(b + os.sep) or b.startswith(a + os.sep)


def delete_many(jobs: list, workers: int = CLEAN_WORKERS, log=None, on_file=None, file_workers: int = FILE_WORKERS) -> list:
    """Run delete_dir_contents() for several folders, a couple at a time.

    jobs: list of (path, file_filter) pairs, exactly the arguments
        delete_dir_contents() takes. Returns the list of summaries in the
        SAME order as `jobs`.

    on_file(job_index, file_path) is called for every removed file, from
        whichever thread removed it, so it must be safe to call from
        several threads at once.

    file_workers: how many files are removed at the same moment overall,
        by one pool shared by all the folders (1 = no pool, files are
        removed one by one inside each folder).

    Safety: every folder is still cleaned by delete_dir_contents() itself,
    so all of its guards (protected folders refused, symlinks/junctions
    never followed, locked files skipped) apply unchanged. On top of that:
      * Two jobs whose folders are the same, or one inside the other, are
        NEVER run at the same time. They run one by one after the
        independent jobs have finished, so no two threads can ever work
        on the same files.
      * A job that fails with an unexpected error doesn't cancel the
        others; the first such error is re-raised once everything else has
        finished, so it still reaches the app's error log.
    """
    results = [None] * len(jobs)
    errors = []
    file_pool = ThreadPoolExecutor(max_workers=file_workers) if file_workers > 1 and jobs else None

    def run(index):
        path, file_filter = jobs[index]
        callback = (lambda f, i=index: on_file(i, f)) if on_file else None
        extra = {"file_pool": file_pool} if file_pool is not None else {}
        try:
            results[index] = delete_dir_contents(path, log=log, file_filter=file_filter, on_file=callback, **extra)
        except Exception as exc:   # collected and re-raised below
            errors.append(exc)

    def clashes(i):
        return any(
            j != i and jobs[i][0] and jobs[j][0] and _paths_overlap(jobs[i][0], jobs[j][0])
            for j in range(len(jobs))
        )

    independent = [i for i in range(len(jobs)) if not clashes(i)]
    clashing = [i for i in range(len(jobs)) if i not in set(independent)]

    try:
        if workers > 1 and len(independent) > 1:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                list(pool.map(run, independent))
        else:
            for i in independent:
                run(i)
        for i in clashing:
            run(i)
    finally:
        if file_pool is not None:
            file_pool.shutdown(wait=True)

    if errors:
        raise errors[0]
    return results


# ---------------------------------------------------------------------------
# Windows-only helpers (Recycle Bin, admin check, service stop)
# ---------------------------------------------------------------------------

def is_windows() -> bool:
    return os.name == "nt"


def is_admin() -> bool:
    if not is_windows():
        return False
    try:
        is_admin_fn = ctypes.windll.shell32.IsUserAnAdmin
        is_admin_fn.argtypes = []
        is_admin_fn.restype = ctypes.wintypes.BOOL
        return bool(is_admin_fn())
    except Exception:
        return False


class _SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint32),
        ("i64Size", ctypes.c_int64),
        ("i64NumItems", ctypes.c_int64),
    ]


def get_recycle_bin_size() -> int:
    """Uses the Windows Shell API to get the real Recycle Bin size in bytes.
    Returns 0 on any failure (including off Windows) rather than raising,
    since this is only ever used to show an estimate to the user.
    """
    if not is_windows():
        return 0

    info = _SHQUERYRBINFO()
    info.cbSize = ctypes.sizeof(_SHQUERYRBINFO)
    try:
        query_fn = ctypes.windll.shell32.SHQueryRecycleBinW
        query_fn.argtypes = [ctypes.wintypes.LPCWSTR, ctypes.POINTER(_SHQUERYRBINFO)]
        query_fn.restype = ctypes.c_long  # HRESULT
        result = query_fn(None, ctypes.byref(info))
        if result != 0:  # S_OK == 0; anything else means info wasn't filled in
            return 0
        return max(0, info.i64Size)
    except Exception:
        return 0


def empty_recycle_bin() -> bool:
    if not is_windows():
        return False
    SHERB_NOCONFIRMATION = 0x00000001
    SHERB_NOPROGRESSUI = 0x00000002
    SHERB_NOSOUND = 0x00000004
    try:
        empty_fn = ctypes.windll.shell32.SHEmptyRecycleBinW
        empty_fn.argtypes = [ctypes.wintypes.HWND, ctypes.wintypes.LPCWSTR, ctypes.wintypes.DWORD]
        empty_fn.restype = ctypes.c_long  # HRESULT
        empty_fn(None, None, SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND)
        # SHEmptyRecycleBinW's HRESULT is not a reliable success signal on
        # its own: it's documented to return a non-zero/error code even
        # when the Recycle Bin was already empty (a known, long-standing
        # quirk of this specific API - the PowerShell Clear-RecycleBin
        # cmdlet has the same bug reported against it). So instead of
        # trusting the return code, check the actual outcome.
        return get_recycle_bin_size() == 0
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Category definitions
# ---------------------------------------------------------------------------

def _env(name, default=""):
    return os.environ.get(name, default)


# Every Chromium cache folder that quietly grows over time and can drag
# a browser down — not just the main HTTP cache. Same subfolder names
# for Chrome, Chrome Beta and Edge since all three are Chromium-based.
_CHROMIUM_CACHE_SUBFOLDERS = [
    "Cache",
    "Code Cache",
    "GPUCache",
    "DawnCache",
    "DawnGraphiteCache",
    os.path.join("Service Worker", "CacheStorage"),
    os.path.join("Service Worker", "ScriptCache"),
]


def _chromium_cache_paths(profiles: dict, browser_name: str) -> list:
    """Every cache subfolder, across every profile, for a Chromium-based
    browser ("Chrome", "Chrome Beta" or "Edge") — not just the Default profile's main
    Cache folder. Paths that don't exist are simply skipped later by
    delete_dir_contents, so it's fine to list them speculatively.

    Takes an already-fetched profiles dict (from
    browser_cleaner.get_browser_profiles()) rather than fetching it itself,
    so building all the Chromium cache categories together only scans
    the profile folders on disk once, not once per browser.
    """
    paths = []
    for _, (name, profile_dir) in profiles.items():
        if name != browser_name:
            continue
        for sub in _CHROMIUM_CACHE_SUBFOLDERS:
            paths.append(os.path.join(profile_dir, sub))
    return paths


def _user_data_cache_paths(user_data_dir: str) -> list:
    """Every cache subfolder of every profile of a Chromium-based browser,
    given its "User Data" folder (Brave, Vivaldi). Nothing but the folders in
    _CHROMIUM_CACHE_SUBFOLDERS is ever listed - never Cookies, History or
    Login Data, which sit next to them."""
    return [
        os.path.join(profile, sub)
        for profile in browser_cleaner.chromium_profile_dirs(user_data_dir)
        for sub in _CHROMIUM_CACHE_SUBFOLDERS
    ]


def _opera_cache_paths(localapp: str) -> list:
    """Opera keeps its profile in %APPDATA% (Roaming) and ONLY its disposable
    cache in %LOCALAPPDATA%\\Opera Software\\Opera Stable (per Opera's own
    forum). There is no "Default" level: that folder is the cache itself."""
    base = os.path.join(localapp, "Opera Software", "Opera Stable")
    return [os.path.join(base, sub) for sub in _CHROMIUM_CACHE_SUBFOLDERS]


# Firefox keeps its profile in TWO places. The main profile (bookmarks,
# history, saved logins, cookies, extensions) lives under %APPDATA%
# (Roaming) and is never touched by this app. Only the *local* profile
# folder under %LOCALAPPDATA% holds disposable cache, and only these
# three subfolders of it are ever listed. Anything else in the local
# folder (for example "safebrowsing", which Firefox would have to
# download again) is deliberately left alone.
_FIREFOX_CACHE_SUBFOLDERS = [
    "cache2",        # the HTTP cache: copies of website files
    "startupCache",  # speeds up launch; rebuilt automatically
    "thumbnails",    # about:newtab page previews
]


def _firefox_local_profile_dirs(localapp: str) -> list:
    """Firefox's *local* profile folders (the cache side, never the
    Roaming side), sorted so results are stable. Two layouts exist:

      - the normal installer from mozilla.org:
        %LOCALAPPDATA%\\Mozilla\\Firefox\\Profiles\\<id>.<name>
      - the Microsoft Store build, which keeps the same folders inside
        its package:
        %LOCALAPPDATA%\\Packages\\Mozilla.Firefox_<id>\\LocalCache\\Local\\
        Mozilla\\Firefox\\Profiles\\<id>.<name>

    Symlinks and junctions are never followed. Returns [] when Firefox
    isn't installed; never raises.
    """
    if not localapp:
        return []

    roots = [os.path.join(localapp, "Mozilla", "Firefox", "Profiles")]
    try:
        with os.scandir(os.path.join(localapp, "Packages")) as packages:
            for pkg in packages:
                if pkg.name.lower().startswith("mozilla.firefox_") and not _is_link_or_reparse_point(pkg):
                    roots.append(os.path.join(
                        pkg.path, "LocalCache", "Local", "Mozilla", "Firefox", "Profiles"
                    ))
    except OSError:
        pass

    profiles = []
    for root in roots:
        try:
            with os.scandir(root) as entries:
                for entry in entries:
                    if entry.is_dir(follow_symlinks=False) and not _is_link_or_reparse_point(entry):
                        profiles.append(entry.path)
        except OSError:
            continue
    return sorted(profiles)


def _firefox_cache_paths(localapp: str) -> list:
    """Every Firefox cache subfolder, across every local profile. Like
    _chromium_cache_paths, paths that don't exist are fine to list: the
    deletion engine skips them.
    """
    paths = []
    for profile_dir in _firefox_local_profile_dirs(localapp):
        for sub in _FIREFOX_CACHE_SUBFOLDERS:
            paths.append(os.path.join(profile_dir, sub))
    return paths


def _shader_cache_paths(localapp: str, locallow: str) -> list:
    """Folders where Windows and the GPU drivers keep compiled graphics
    shaders. All of them are rebuilt on demand; the cost is only that a
    game or graphics app can load slower or stutter the next time it runs.

    Each entry is the cache folder itself, never its parent: deleting the
    whole "NVIDIA" or "AMD" folder would also remove driver settings.
    Newer NVIDIA drivers keep a per-driver cache under LocalLow (the
    sibling of the Local folder), older ones under Local.
    """
    paths = []
    if localapp:
        paths += [
            os.path.join(localapp, "D3DSCache"),                 # Windows DirectX, any GPU
            os.path.join(localapp, "NVIDIA", "DXCache"),
            os.path.join(localapp, "NVIDIA", "GLCache"),
            os.path.join(localapp, "AMD", "DxCache"),
            os.path.join(localapp, "AMD", "GLCache"),
        ]
    if locallow:
        paths += [
            os.path.join(locallow, "NVIDIA", "PerDriverVersion", "DXCache"),
            os.path.join(locallow, "NVIDIA", "PerDriverVersion", "GLCache"),
        ]
    return paths


def build_categories():
    """Returns the list of cleanable categories, with paths resolved for the
    current machine. Safe to call on any OS (paths just won't exist on
    non-Windows, so scanned size will be 0).
    """
    windir = _env("WINDIR", "C:\\Windows")
    localapp = _env("LOCALAPPDATA", "")
    temp = _env("TEMP", "")
    programdata = _env("PROGRAMDATA", "")
    # %LOCALAPPDATA% is ...\AppData\Local; some GPU drivers also use its
    # sibling ...\AppData\LocalLow.
    locallow = os.path.join(os.path.dirname(localapp.rstrip("\\/")), "LocalLow") if localapp else ""
    # Fetched once and reused for the Chrome, Chrome Beta and Edge cache
    # categories below, instead of each one triggering its own full
    # profile-folder scan (get_browser_profiles() always looks at every
    # browser regardless of which one the caller actually wants).
    browser_profiles = browser_cleaner.get_browser_profiles() if localapp else {}

    categories = [
        {
            "id": "user_temp",
            "name": "User Temp Files",
            "desc": "Temporary files created by programs. Builds up constantly.",
            "paths": [temp] if temp else [],
            "needs_admin": False,
            "default_checked": True,
            "badge": "safe",
        },
        {
            "id": "windows_temp",
            "name": "Windows Temp Files",
            "desc": "System-level temp files. Safe to delete.",
            "paths": [os.path.join(windir, "Temp")] if windir else [],
            "needs_admin": True,
            "default_checked": True,
            "badge": "safe",
        },
        {
            "id": "chrome_cache",
            "name": "Chrome Browser Cache",
            "desc": "Temporary copies of website files/images, across every profile. Sites may load slightly slower the first time after clearing.",
            "paths": _chromium_cache_paths(browser_profiles, "Chrome"),
            "needs_admin": False,
            "default_checked": True,
            "badge": "safe",
        },
        {
            "id": "chrome_beta_cache",
            "name": "Chrome Beta Browser Cache",
            "desc": "Temporary copies of website files/images in Chrome Beta, across every profile. Sites may load slightly slower the first time after clearing.",
            "paths": _chromium_cache_paths(browser_profiles, "Chrome Beta"),
            "needs_admin": False,
            "default_checked": True,
            "badge": "safe",
        },
        {
            "id": "firefox_cache",
            "name": "Firefox Browser Cache",
            "desc": "Firefox's temporary website files and start-up cache, across every profile. Bookmarks, passwords and logins are never touched.",
            "paths": _firefox_cache_paths(localapp),
            "needs_admin": False,
            "default_checked": True,
            "badge": "safe",
        },
        {
            "id": "edge_cache",
            "name": "Edge Browser Cache",
            "desc": "Microsoft Edge's temporary browsing files, across every profile.",
            "paths": _chromium_cache_paths(browser_profiles, "Edge"),
            "needs_admin": False,
            "default_checked": True,
            "badge": "safe",
        },
        {
            "id": "brave_cache",
            "name": "Brave Browser Cache",
            "desc": "Brave's temporary browsing files, across every profile. Bookmarks, passwords and logins are never touched.",
            "paths": _user_data_cache_paths(os.path.join(localapp, "BraveSoftware", "Brave-Browser", "User Data")) if localapp else [],
            "needs_admin": False,
            "default_checked": True,
            "badge": "safe",
        },
        {
            "id": "vivaldi_cache",
            "name": "Vivaldi Browser Cache",
            "desc": "Vivaldi's temporary browsing files, across every profile. Bookmarks, passwords and logins are never touched.",
            "paths": _user_data_cache_paths(os.path.join(localapp, "Vivaldi", "User Data")) if localapp else [],
            "needs_admin": False,
            "default_checked": True,
            "badge": "safe",
        },
        {
            "id": "opera_cache",
            "name": "Opera Browser Cache",
            "desc": "Opera's temporary browsing files. Bookmarks, passwords and logins are never touched.",
            "paths": _opera_cache_paths(localapp) if localapp else [],
            "needs_admin": False,
            "default_checked": True,
            "badge": "safe",
        },
        {
            "id": "thumbnail_cache",
            "name": "Thumbnail Cache",
            "desc": "Preview images for photos/videos in folders. Regenerates automatically.",
            "paths": [
                os.path.join(localapp, "Microsoft", "Windows", "Explorer")
            ] if localapp else [],
            "needs_admin": False,
            "default_checked": True,
            "badge": "safe",
            "file_filter": lambda name: name.lower().startswith("thumbcache_"),
        },
        {
            "id": "wer_reports",
            "name": "Error Report Files",
            "desc": "Crash reports saved for diagnostics only.",
            "paths": [
                os.path.join(localapp, "Microsoft", "Windows", "WER")
            ] if localapp else [],
            "needs_admin": False,
            "default_checked": True,
            "badge": "safe",
        },
        {
            "id": "inet_cache",
            "name": "Windows Internet Cache",
            "desc": "Temporary web files kept by Windows and some apps (not your browsers). Rebuilt automatically.",
            "paths": [
                os.path.join(localapp, "Microsoft", "Windows", "INetCache")
            ] if localapp else [],
            "needs_admin": False,
            "default_checked": True,
            "badge": "safe",
        },
        {
            "id": "system_wer",
            "name": "System Error Reports",
            "desc": "Crash reports Windows keeps for the whole PC (not just your account). Only used for diagnostics.",
            "paths": [
                os.path.join(programdata, "Microsoft", "Windows", "WER", "ReportArchive"),
                os.path.join(programdata, "Microsoft", "Windows", "WER", "ReportQueue"),
            ] if programdata else [],
            "needs_admin": True,
            "default_checked": True,
            "badge": "safe",
        },
        # NOTE: Windows Update cache categories are intentionally not offered.
        {
            "id": "crash_dumps",
            "name": "Crash Dump Files (Minidump)",
            "desc": "System crash diagnostic files. Safe to delete unless you're actively debugging a crash.",
            "paths": [os.path.join(windir, "Minidump")] if windir else [],
            "needs_admin": True,
            "default_checked": False,
            "badge": "caution",
        },
        {
            "id": "prefetch",
            "name": "Prefetch Files (Optional)",
            "desc": "Files Windows keeps to speed up program launches. Deleting means the first launch after may be a bit slower.",
            "paths": [os.path.join(windir, "Prefetch")] if windir else [],
            "needs_admin": True,
            "default_checked": False,
            "badge": "caution",
        },
        {
            "id": "shader_cache",
            "name": "Graphics Shader Cache (Optional)",
            "desc": "Saved graphics shaders (DirectX, NVIDIA, AMD). Rebuilt automatically, but a game can load slower or stutter the first time after clearing.",
            "paths": _shader_cache_paths(localapp, locallow),
            "needs_admin": False,
            "default_checked": False,
            "badge": "caution",
        },
    ]
    return categories
