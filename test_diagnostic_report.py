"""
Tests for diagnostic_report.py: the report has every section, never raises, is
scrubbed of the user's name / home folder / computer name, and is
written locally (newest few kept).
"""

import os
import shutil
import tempfile
import unittest
import unittest.mock
from datetime import datetime

import junk_cleaner
import diagnostic_report


def _fake_cat(tmp, cid="fake", size=500, badge="safe", **extra):
    folder = os.path.join(tmp, cid)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "junk.bin"), "wb") as f:
        f.write(b"x" * size)
    cat = {"id": cid, "name": cid, "desc": "", "paths": [folder], "needs_admin": False,
           "default_checked": True, "badge": badge}
    cat.update(extra)
    return cat


class _Isolated(unittest.TestCase):
    """Keeps every test away from the real startup entries, browsers,
    history and error log of whatever machine runs the tests."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._patches = [
            unittest.mock.patch.object(diagnostic_report.startup_manager, "list_startup_items", return_value=[]),
            unittest.mock.patch.object(diagnostic_report.browser_cleaner, "get_browser_profiles", return_value={}),
            unittest.mock.patch.object(diagnostic_report.cleanup_history, "read_history", return_value=[]),
            unittest.mock.patch.object(diagnostic_report.error_log, "read_errors", return_value=[]),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestScrub(unittest.TestCase):
    def test_home_folder_is_replaced(self):
        out = diagnostic_report.scrub("path C:\\Users\\johnsmith\\AppData ok", [("C:\\Users\\johnsmith", "%USERPROFILE%")])
        self.assertEqual(out, "path %USERPROFILE%\\AppData ok")

    def test_user_name_is_replaced_case_insensitively_as_a_whole_word(self):
        out = diagnostic_report.scrub("JohnSmith and johnsmith, but not johnsmithson", [("johnsmith", "<user>")])
        self.assertEqual(out, "<user> and <user>, but not johnsmithson")

    def test_computer_name_is_replaced(self):
        self.assertEqual(diagnostic_report.scrub("on DESKTOP-ABC123 now", [("DESKTOP-ABC123", "<pc>")]), "on <pc> now")

    def test_generic_names_are_never_scrubbed(self):
        with unittest.mock.patch.dict(os.environ, {"USERNAME": "Administrator", "USER": "admin"}), \
             unittest.mock.patch.object(diagnostic_report.os.path, "expanduser", return_value="/"), \
             unittest.mock.patch.object(diagnostic_report.platform, "node", return_value="user"):
            self.assertEqual(diagnostic_report._private_replacements(), [])
            self.assertEqual(diagnostic_report.scrub("Administrator rights"), "Administrator rights")

    def test_very_short_names_are_ignored(self):
        with unittest.mock.patch.dict(os.environ, {"USERNAME": "al", "USER": "al"}), \
             unittest.mock.patch.object(diagnostic_report.os.path, "expanduser", return_value="/"), \
             unittest.mock.patch.object(diagnostic_report.platform, "node", return_value="pc"):
            self.assertEqual(diagnostic_report._private_replacements(), [])

    def test_real_replacements_cover_home_user_and_pc(self):
        with unittest.mock.patch.dict(os.environ, {"USERNAME": "johnsmith", "USER": ""}), \
             unittest.mock.patch.object(diagnostic_report.os.path, "expanduser", return_value="/home/johnsmith"), \
             unittest.mock.patch.object(diagnostic_report.platform, "node", return_value="JOHNS-LAPTOP"):
            out = diagnostic_report.scrub("/home/johnsmith/x user=johnsmith host=JOHNS-LAPTOP")
        self.assertNotIn("johnsmith", out.lower())
        self.assertNotIn("laptop", out.lower())
        self.assertIn("%USERPROFILE%", out)


class TestBuildReport(_Isolated):
    def _report(self, cats=None, **kw):
        return diagnostic_report.build_report("9.9.9", cats if cats is not None else [], **kw)

    def test_header_and_every_section_are_present(self):
        text = self._report(language="bn")
        self.assertIn("PC Cleaner diagnostic report", text)
        self.assertIn("App version: 9.9.9", text)
        self.assertIn("Screen language: bn", text)
        for title in ("System", "Start-up timing (this launch)", "Junk categories (size and scan time)", "Startup programs",
                      "Browsers", "Recent cleanups", "Recent errors"):
            self.assertIn(f"== {title} ==", text)
        self.assertIn("Report generated in", text)

    def test_nothing_is_sent_notice_is_included(self):
        self.assertIn("Nothing is sent automatically", self._report())

    def test_category_sizes_and_timings_are_reported(self):
        text = self._report([_fake_cat(self.tmp, "alpha", 1000), _fake_cat(self.tmp, "beta", 2000, badge="caution")])
        self.assertIn("alpha | safe | False | 1/1 | 1000 B |", text)
        self.assertIn("beta | caution | False | 1/1 | 2.0 KB |", text)
        self.assertIn("TOTAL reclaimable: 2.9 KB", text)
        self.assertRegex(text, r"alpha .*\| \d+\.\d\ds")

    def test_missing_folder_counts_as_not_found(self):
        cat = {"id": "ghost", "name": "g", "desc": "", "paths": [os.path.join(self.tmp, "nope")],
               "needs_admin": True, "default_checked": False, "badge": "caution"}
        self.assertIn("ghost | caution | True | 0/1 | 0 B |", self._report([cat]))

    def test_file_filter_is_respected_like_the_real_scan(self):
        folder = os.path.join(self.tmp, "thumbs")
        os.makedirs(folder)
        for name, size in (("thumbcache_1.db", 300), ("keep.txt", 7000)):
            with open(os.path.join(folder, name), "wb") as f:
                f.write(b"x" * size)
        cat = {"id": "thumbs", "name": "t", "desc": "", "paths": [folder], "needs_admin": False,
               "default_checked": True, "badge": "safe", "file_filter": lambda n: n.startswith("thumbcache_")}
        self.assertIn("thumbs | safe | False | 1/1 | 300 B |", self._report([cat]))

    def test_recycle_bin_uses_the_shell_size(self):
        cat = {"id": "recycle_bin", "name": "r", "desc": "", "paths": [], "needs_admin": False,
               "default_checked": True, "badge": "safe", "special": "recycle_bin"}
        with unittest.mock.patch.object(junk_cleaner, "get_recycle_bin_size", return_value=4096):
            self.assertIn("recycle_bin | safe | False | 0/0 | 4.0 KB |", self._report([cat]))

    def test_a_protected_folder_is_flagged(self):
        protected = os.path.join(self.tmp, "Users", "Me", "Documents")
        os.makedirs(protected)
        cat = {"id": "bad", "name": "b", "desc": "", "paths": [protected], "needs_admin": False,
               "default_checked": True, "badge": "safe"}
        self.assertIn("protected and will be refused", self._report([cat]))

    def test_startup_items_are_listed(self):
        items = [{"name": "Foo", "source": "registry-hkcu", "enabled": True},
                 {"name": "Bar", "source": "startup-folder-user", "enabled": False}]
        with unittest.mock.patch.object(diagnostic_report.startup_manager, "list_startup_items", return_value=items):
            text = self._report()
        self.assertIn("2 item(s): 1 enabled, 1 disabled", text)
        self.assertIn("- Foo [registry-hkcu] enabled", text)
        self.assertIn("- Bar [startup-folder-user] disabled", text)

    def test_browser_profiles_are_listed(self):
        profiles = {"Chrome (Default)": ("Chrome", "x"), "Edge (Default)": ("Edge", "y")}
        with unittest.mock.patch.object(diagnostic_report.browser_cleaner, "get_browser_profiles", return_value=profiles), \
             unittest.mock.patch.object(diagnostic_report.browser_cleaner, "is_browser_running", return_value=False):
            text = self._report()
        self.assertIn("2 profile(s): Chrome (Default), Edge (Default)", text)
        self.assertIn("Chrome running now: False", text)

    def test_recent_history_and_errors_are_included(self):
        history = [{"timestamp": "2026-01-01T10:00:00", "mode": "quick", "bytes_freed": 2048, "categories": ["user_temp"]}]
        errors = [{"timestamp": "2026-01-02T11:00:00", "context": "gui_callback", "error_type": "ValueError",
                   "message": "boom", "traceback": "Traceback ... ValueError: boom"}]
        with unittest.mock.patch.object(diagnostic_report.cleanup_history, "read_history", return_value=history), \
             unittest.mock.patch.object(diagnostic_report.error_log, "read_errors", return_value=errors):
            text = self._report()
        self.assertIn("2026-01-01T10:00:00 | quick | 2.0 KB freed | user_temp", text)
        self.assertIn("gui_callback | ValueError: boom", text)
        self.assertIn("Traceback (gui_callback):", text)

    def test_a_failing_section_does_not_lose_the_others(self):
        with unittest.mock.patch.object(diagnostic_report.startup_manager, "list_startup_items", side_effect=RuntimeError("x")):
            text = self._report([_fake_cat(self.tmp, "alpha", 10)])
        self.assertIn("(unavailable: RuntimeError)", text)
        self.assertIn("alpha | safe", text)
        self.assertIn("== Recent errors ==", text)

    def test_user_identity_is_scrubbed_from_the_whole_report(self):
        with unittest.mock.patch.dict(os.environ, {"USERNAME": "johnsmith"}), \
             unittest.mock.patch.object(diagnostic_report.os.path, "expanduser", return_value=self.tmp), \
             unittest.mock.patch.object(diagnostic_report.platform, "node", return_value="JOHNS-LAPTOP"):
            cat = _fake_cat(self.tmp, "johnsmith")           # the name shows up in a path-like id
            errors = [{"timestamp": "t", "context": "c", "error_type": "E", "message": f"failed in {self.tmp} on JOHNS-LAPTOP",
                       "traceback": ""}]
            with unittest.mock.patch.object(diagnostic_report.error_log, "read_errors", return_value=errors):
                text = self._report([cat])
        self.assertNotIn("johnsmith", text.lower())
        self.assertNotIn("JOHNS-LAPTOP", text)
        self.assertNotIn(self.tmp, text)

    def test_does_not_raise_on_odd_category_data(self):
        self.assertIn("== Junk categories", self._report([{}, {"id": "x"}]))

    def test_file_names_in_error_messages_never_reach_the_report(self):
        # Regression: scrub() removed the user name but the file that failed
        # (quoted in the OS error message and in the traceback) stayed in the
        # report, even though the report promises "no file names".
        secret = "Salary_Negotiation_Letter.docx"
        errors = [{
            "timestamp": "t", "context": "run_auto_clean:user_temp", "error_type": "PermissionError",
            "message": "[WinError 5] Access is denied: 'C:\\\\Users\\\\Ann\\\\AppData\\\\Local\\\\Temp\\\\" + secret + "'",
            "traceback": (
                "Traceback (most recent call last):\n"
                '  File "C:\\app\\junk_cleaner.py", line 210, in delete_dir_contents\n'
                "    os.remove(full)\n"
                "PermissionError: [WinError 5] Access is denied: 'C:\\\\Users\\\\Ann\\\\Temp\\\\" + secret + "'\n"
            ),
        }]
        with unittest.mock.patch.object(diagnostic_report.error_log, "read_errors", return_value=errors):
            text = self._report()
        self.assertNotIn("Salary_Negotiation", text)
        # ...but what the developer needs to fix the bug is still there.
        self.assertIn("PermissionError", text)
        self.assertIn("WinError 5", text)
        self.assertIn("junk_cleaner.py", text)
        self.assertIn("<path>", text)


class TestRedactPaths(unittest.TestCase):
    def test_all_common_path_spellings_are_redacted(self):
        for text in (
            "denied: 'C:\\Users\\Ann\\Temp\\secret.docx'",       # single backslashes
            "denied: 'C:\\\\Users\\\\Ann\\\\Temp\\\\secret.docx'",  # doubled, as repr() prints them
            "denied: 'C:/Users/Ann/Temp/secret.docx'",           # forward slashes
            "denied: '\\\\\\\\fileserver\\\\share\\\\secret.docx'",  # UNC share, doubled
        ):
            with self.subTest(text=text):
                out = diagnostic_report._redact_paths(text)
                self.assertNotIn("secret", out)
                self.assertEqual(out, "denied: '<path>'")

    def test_both_paths_of_a_rename_error_are_redacted(self):
        out = diagnostic_report._redact_paths("in use: 'C:\\\\a\\\\one.docx' -> 'D:\\\\b\\\\two.docx'")
        self.assertEqual(out, "in use: '<path>' -> '<path>'")

    def test_text_without_a_path_is_unchanged(self):
        for text in ("[WinError 32] The process cannot access the file", "fetch http://example.com/x failed"):
            self.assertEqual(diagnostic_report._redact_paths(text), text)

    def test_traceback_keeps_source_file_lines_but_redacts_the_error_line(self):
        tb = (
            'Traceback (most recent call last):\n'
            '  File "C:\\app\\junk_cleaner.py", line 5, in f\n'
            '    os.remove(full)\n'
            "OSError: bad: 'C:\\\\x\\\\secret.docx'"
        )
        out = diagnostic_report._redact_traceback(tb)
        self.assertIn('File "C:\\app\\junk_cleaner.py", line 5, in f', out)
        self.assertIn("OSError: bad: '<path>'", out)
        self.assertNotIn("secret", out)


class TestProbes(unittest.TestCase):
    def test_windows_only_probes_return_none_elsewhere(self):
        with unittest.mock.patch.object(junk_cleaner, "is_windows", return_value=False):
            self.assertIsNone(diagnostic_report._memory_info())
            self.assertIsNone(diagnostic_report._uptime_seconds())

    def test_format_duration(self):
        self.assertEqual(diagnostic_report._format_duration(90061), "1d 1h 1m")
        self.assertEqual(diagnostic_report._format_duration(0), "0d 0h 0m")


class TestWriteReport(_Isolated):
    def test_report_is_saved_locally_with_a_timestamped_name(self):
        path = diagnostic_report.write_report("hello বাংলা", self.tmp, datetime(2026, 5, 6, 7, 8, 9))
        self.assertEqual(os.path.basename(path), "diagnostics_20260506_070809.txt")
        with open(path, "rb") as f:
            raw = f.read()
        self.assertEqual(raw.decode("utf-8"), "hello বাংলা\r\n")

    def test_only_the_newest_reports_are_kept(self):
        for day in range(1, 9):
            diagnostic_report.write_report("r", self.tmp, datetime(2026, 1, day, 1, 1, 1))
        names = sorted(os.listdir(self.tmp))
        self.assertEqual(len(names), diagnostic_report.KEEP_REPORTS)
        self.assertEqual(names[-1], "diagnostics_20260108_010101.txt")
        self.assertEqual(names[0], "diagnostics_20260104_010101.txt")

    def test_unrelated_files_in_the_folder_are_never_pruned(self):
        keep = os.path.join(self.tmp, "history.json")
        with open(keep, "w") as f:
            f.write("[]")
        for day in range(1, 9):
            diagnostic_report.write_report("r", self.tmp, datetime(2026, 1, day, 1, 1, 1))
        self.assertTrue(os.path.exists(keep))

    def test_generate_returns_the_path(self):
        path = diagnostic_report.generate("9.9.9", [], "en", self.tmp)
        self.assertTrue(path and os.path.exists(path))
        with open(path, encoding="utf-8") as f:
            self.assertIn("App version: 9.9.9", f.read())

    def test_generate_returns_none_instead_of_raising_when_it_cannot_write(self):
        blocked = os.path.join(self.tmp, "not_a_dir")
        with open(blocked, "w") as f:
            f.write("x")
        self.assertIsNone(diagnostic_report.generate("9.9.9", [], "en", os.path.join(blocked, "sub")))

    def test_generate_never_raises_even_if_building_fails(self):
        with unittest.mock.patch.object(diagnostic_report, "build_report", side_effect=RuntimeError("boom")):
            self.assertIsNone(diagnostic_report.generate("9.9.9", [], "en", self.tmp))


if __name__ == "__main__":
    unittest.main()
