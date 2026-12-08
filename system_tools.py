"""
system_tools.py
----------------
Disk-space helper used by the header and the diagnostic report.
"""

import shutil


def get_free_space(path: str):
    """Returns (total, used, free) bytes for the drive containing `path`,
    or None if it can't be determined (e.g. path doesn't exist)."""
    try:
        usage = shutil.disk_usage(path)
        return usage.total, usage.used, usage.free
    except OSError:
        return None
