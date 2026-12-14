"""
Automated tests for junk_cleaner.py.

These cover the two functions where a bug would be dangerous:
  - get_dir_size   (must not crash, must not touch anything)
  - delete_dir_contents (must delete contents but NEVER the root folder,
                          must skip locked/undeletable files instead of
                          crashing, must report accurate byte counts)

Run with:  python -m unittest test_junk_cleaner.py -v
"""

import os
import random
import stat
import shutil
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
import unittest.mock

import junk_cleaner as core
import browser_cleaner


class TestFormatSize(unittest.TestCase):
    def test_bytes(self):
        self.assertEqual(core.format_size(500), "500 B")

    def test_kb(self):
        self.assertEqual(core.format_size(2048), "2.0 KB")

    def test_mb(self):
        self.assertEqual(core.format_size(5 * 1024 * 1024), "5.0 MB")

    def test_negative_clamped_to_zero(self):
        self.assertEqual(core.format_size(-100), "0 B")

    def test_never_shows_1024_of_a_smaller_unit(self):
        # Regression: 1,048,575 bytes (1023.999 KB) used to print as
        # "1024.0 KB" instead of "1.0 MB".
        self.assertEqual(core.format_size(1048575), "1.0 MB")

    def test_rolls_over_at_every_unit_boundary(self):
        cases = {
            1024 ** 3 - 1: "1.0 GB",
            1024 ** 4 - 1: "1.0 TB",
            1024 ** 5 - 1: "1.0 PB",
        }
        for num_bytes, expected in cases.items():
            with self.subTest(num_bytes=num_bytes):
                self.assertEqual(core.format_size(num_bytes), expected)

    def test_just_below_the_rollover_keeps_the_smaller_unit(self):
        # 1023.9 KB still rounds to 1023.9 (< 1024), so no rollover.
        self.assertEqual(core.format_size(1048473), "1023.9 KB")

    def test_exact_unit_boundaries(self):
        self.assertEqual(core.format_size(1023), "1023 B")
        self.assertEqual(core.format_size(1024), "1.0 KB")
        self.assertEqual(core.format_size(1024 ** 2), "1.0 MB")
        self.assertEqual(core.format_size(1024 ** 3), "1.0 GB")

    def test_largest_unit_is_not_rolled_further(self):
        self.assertEqual(core.format_size(2 * 1024 ** 5), "2.0 PB")
        self.assertEqual(core.format_size(1024 ** 6), "1024.0 PB")


class TestGetDirSize(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_empty_dir_is_zero(self):
        self.assertEqual(core.get_dir_size(self.tmp), 0)

    def test_nonexistent_path_is_zero(self):
        self.assertEqual(core.get_dir_size(os.path.join(self.tmp, "nope")), 0)

    def test_sums_files_recursively(self):
        with open(os.path.join(self.tmp, "a.txt"), "wb") as f:
            f.write(b"x" * 100)
        sub = os.path.join(self.tmp, "sub")
        os.mkdir(sub)
        with open(os.path.join(sub, "b.txt"), "wb") as f:
            f.write(b"y" * 250)
        self.assertEqual(core.get_dir_size(self.tmp), 350)

    def test_symlinked_file_is_not_counted(self):
        # A symlink shouldn't have its target's size double-counted (or
        # counted at all) - delete_dir_contents never touches symlinks,
        # so the size estimate shouldn't include them either.
        real_file = os.path.join(self.tmp, "real.txt")
        with open(real_file, "wb") as f:
            f.write(b"x" * 500)
        link = os.path.join(self.tmp, "link.txt")
        try:
            os.symlink(real_file, link)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks not supported on this platform/OS")
        # Only the real file's 500 bytes should be counted, not the link.
        self.assertEqual(core.get_dir_size(self.tmp), 500)

    def test_symlinked_directory_is_not_followed(self):
        real_dir = os.path.join(self.tmp, "real_dir")
        os.mkdir(real_dir)
        with open(os.path.join(real_dir, "inside.txt"), "wb") as f:
            f.write(b"x" * 999)
        link = os.path.join(self.tmp, "link_dir")
        try:
            os.symlink(real_dir, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks not supported on this platform/OS")
        # get_dir_size(tmp) walks into real_dir once (999) but must not
        # also walk into link_dir and double-count the same bytes.
        self.assertEqual(core.get_dir_size(self.tmp), 999)

    def test_many_small_files_still_sums_correctly(self):
        # Not a timing benchmark (too environment-dependent to assert a
        # duration in CI) - just confirms the scandir-based rewrite gets
        # the right total on the many-small-files shape that browser
        # cache folders actually have, which is exactly the case the
        # os.walk -> os.scandir switch targets.
        for i in range(500):
            with open(os.path.join(self.tmp, f"f{i}.dat"), "wb") as f:
                f.write(b"x" * 10)
        self.assertEqual(core.get_dir_size(self.tmp), 5000)


class TestGetDirSizeFileFilter(unittest.TestCase):
    """Regression: the Junk Cleanup scan used to count every file in a
    folder even for categories whose cleaning only deletes files that
    match a file_filter (Thumbnail Cache), so the shown size was far
    larger than what cleaning actually freed.
    """

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        for name, size in (("thumbcache_256.db", 100), ("thumbcache_idx.db", 50), ("iconcache_48.db", 5000)):
            with open(os.path.join(self.tmp, name), "wb") as f:
                f.write(b"x" * size)
        sub = os.path.join(self.tmp, "NotificationCache")
        os.mkdir(sub)
        with open(os.path.join(sub, "x.db"), "wb") as f:
            f.write(b"x" * 3000)
        self.filt = lambda name: name.lower().startswith("thumbcache_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_no_filter_counts_everything_as_before(self):
        self.assertEqual(core.get_dir_size(self.tmp), 8150)

    def test_filter_counts_only_matching_top_level_files(self):
        self.assertEqual(core.get_dir_size(self.tmp, file_filter=self.filt), 150)

    def test_filtered_size_equals_what_cleaning_really_frees(self):
        shown = core.get_dir_size(self.tmp, file_filter=self.filt)
        freed = core.delete_dir_contents(self.tmp, file_filter=self.filt)["deleted_bytes"]
        self.assertEqual(shown, freed)


class TestDeleteDirContents(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        # In case a test leaves a read-only file behind
        for root, dirs, files in os.walk(self.tmp):
            for name in files + dirs:
                try:
                    os.chmod(os.path.join(root, name), stat.S_IWRITE)
                except OSError:
                    pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _make_file(self, *parts, content=b"data"):
        path = os.path.join(self.tmp, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(content)
        return path

    def test_root_folder_itself_is_never_deleted(self):
        self._make_file("file.txt")
        core.delete_dir_contents(self.tmp)
        self.assertTrue(os.path.isdir(self.tmp), "root folder must survive cleanup")

    def test_contents_are_removed(self):
        self._make_file("file.txt")
        self._make_file("sub", "nested.txt")
        summary = core.delete_dir_contents(self.tmp)
        self.assertEqual(os.listdir(self.tmp), [])
        self.assertGreater(summary["deleted_bytes"], 0)

    def test_reports_correct_byte_count(self):
        self._make_file("a.txt", content=b"1" * 123)
        self._make_file("b.txt", content=b"2" * 77)
        summary = core.delete_dir_contents(self.tmp)
        self.assertEqual(summary["deleted_bytes"], 200)
        self.assertEqual(summary["deleted_files"], 2)

    def test_nonexistent_path_does_not_raise(self):
        summary = core.delete_dir_contents(os.path.join(self.tmp, "ghost"))
        self.assertEqual(summary["deleted_bytes"], 0)

    def test_locked_file_is_skipped_not_fatal(self):
        # Simulate a file that's in use (permission denied on delete) by
        # mocking os.remove for that one path. Permission *bits* aren't a
        # reliable way to simulate this in tests, since a root/admin
        # process ignores them. Deletion must skip the locked file and
        # keep going rather than raising or aborting the whole cleanup.
        locked_file = self._make_file("cant_touch.txt")
        self._make_file("normal.txt")

        real_remove = os.remove

        def fake_remove(path, *a, **kw):
            if os.path.abspath(path) == os.path.abspath(locked_file):
                raise PermissionError("simulated: file in use")
            return real_remove(path, *a, **kw)

        with unittest.mock.patch("junk_cleaner.os.remove", side_effect=fake_remove):
            summary = core.delete_dir_contents(self.tmp)

        # The locked file must still be there (skipped, not force-deleted)
        self.assertTrue(os.path.exists(locked_file))
        self.assertIn(locked_file, summary["skipped"])
        # The normal file should still be gone
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "normal.txt")))
        # Root survives regardless
        self.assertTrue(os.path.isdir(self.tmp))

    def test_file_filter_only_deletes_matching_files(self):
        # Only files whose name starts with "thumb_" should be removed.
        keep = self._make_file("keep_this.dat", content=b"keep")
        delete = self._make_file("thumb_001.db", content=b"gone")
        filt = lambda name: name.startswith("thumb_")
        summary = core.delete_dir_contents(self.tmp, file_filter=filt)
        self.assertFalse(os.path.exists(delete), "matching file must be deleted")
        self.assertTrue(os.path.exists(keep), "non-matching file must survive")
        self.assertEqual(summary["deleted_files"], 1)
        self.assertEqual(summary["deleted_bytes"], 4)

    def test_locked_file_in_subfolder_does_not_stop_the_rest(self):
        # Regression: shutil.rmtree() aborted the whole subfolder at the
        # first locked file, leaving every file it hadn't reached yet
        # behind, and reported 0 bytes freed for the bytes it HAD removed.
        names = [f"f{i:02d}.bin" for i in range(10)]
        for n in names:
            self._make_file("Cache_Data", n, content=b"x" * 1000)
        locked_file = os.path.join(self.tmp, "Cache_Data", "f03.bin")

        real_remove = os.remove
        real_unlink = os.unlink

        # Match on the bare file name and patch both os.remove and
        # os.unlink, so this simulates "file in use" no matter which
        # deletion call (or relative/dir_fd-style path) is used.
        def fake_remove(path, *a, **kw):
            if os.path.basename(str(path)) == "f03.bin":
                raise PermissionError("simulated: file in use")
            return real_remove(path, *a, **kw)

        def fake_unlink(path, *a, **kw):
            if os.path.basename(str(path)) == "f03.bin":
                raise PermissionError("simulated: file in use")
            return real_unlink(path, *a, **kw)

        with unittest.mock.patch("junk_cleaner.os.remove", side_effect=fake_remove), \
             unittest.mock.patch("junk_cleaner.os.unlink", side_effect=fake_unlink):
            summary = core.delete_dir_contents(self.tmp)

        self.assertEqual(os.listdir(os.path.join(self.tmp, "Cache_Data")), ["f03.bin"])
        self.assertEqual(summary["deleted_bytes"], 9000)
        self.assertIn(locked_file, summary["skipped"])
        self.assertEqual(summary["deleted_dirs"], 0, "folder still holds the locked file")
        self.assertTrue(os.path.isdir(self.tmp))

    def test_nested_tree_is_removed_and_counted_exactly(self):
        self._make_file("a", "b", "deep.txt", content=b"1" * 40)
        self._make_file("a", "top.txt", content=b"2" * 60)
        summary = core.delete_dir_contents(self.tmp)
        self.assertEqual(os.listdir(self.tmp), [])
        self.assertEqual(summary["deleted_bytes"], 100)
        self.assertEqual(summary["deleted_dirs"], 1)
        self.assertEqual(summary["skipped"], [])

    def test_symlink_inside_subfolder_is_never_followed_or_deleted(self):
        outside = tempfile.mkdtemp()
        try:
            precious = os.path.join(outside, "precious.txt")
            with open(precious, "wb") as f:
                f.write(b"keep me")
            self._make_file("sub", "junk.txt", content=b"junk")
            link = os.path.join(self.tmp, "sub", "link_to_outside")
            try:
                os.symlink(outside, link, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("symlinks not supported on this platform/OS")
            core.delete_dir_contents(self.tmp)
            self.assertTrue(os.path.exists(precious), "symlink target must never be touched")
            self.assertTrue(os.path.islink(link), "nested symlink must not be removed")
            self.assertFalse(os.path.exists(os.path.join(self.tmp, "sub", "junk.txt")))
        finally:
            shutil.rmtree(outside, ignore_errors=True)

    def test_file_filter_skips_subdirectories(self):
        # When a filter is active, subdirectories are left untouched —
        # the filter is per-filename and directories have no single name
        # to test against.
        sub = os.path.join(self.tmp, "subdir")
        os.mkdir(sub)
        with open(os.path.join(sub, "nested.txt"), "wb") as f:
            f.write(b"data")
        filt = lambda name: name.endswith(".db")
        core.delete_dir_contents(self.tmp, file_filter=filt)
        self.assertTrue(os.path.isdir(sub), "subdirectory must survive when filter is active")

    def test_symlink_file_is_never_deleted(self):
        # Symlink files inside a temp folder must be skipped — deleting
        # the target behind a symlink would break other applications.
        real_file = self._make_file("real.txt", content=b"real")
        link = os.path.join(self.tmp, "link_to_real.txt")
        try:
            os.symlink(real_file, link)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks not supported on this platform/OS")
        core.delete_dir_contents(self.tmp)
        # The symlink itself should still be there (we skipped it).
        # The real file can be gone (it wasn't a symlink itself).
        self.assertTrue(os.path.islink(link), "symlink must not be removed")

    def test_windows_only_helpers_are_inert_off_windows(self):
        # On this test machine (Linux), Windows-only helpers must return
        # safe defaults instead of crashing.
        self.assertFalse(core.is_admin())
        self.assertEqual(core.get_recycle_bin_size(), 0)
        self.assertFalse(core.empty_recycle_bin())


class TestDeletionEngineRefusesProtectedFolders(unittest.TestCase):
    """The hard guarantee "root/critical folders are never emptied" used
    to be enforced only in disk_space (which the GUI doesn't use), so
    e.g. a TEMP variable pointing at Documents let "Clean" delete the
    user's files. delete_dir_contents() now refuses such a path itself.
    """

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _folder_with_file(self, *parts):
        folder = os.path.join(self.tmp, *parts)
        os.makedirs(folder)
        with open(os.path.join(folder, "precious.docx"), "w") as f:
            f.write("do not delete")
        return folder

    def test_documents_folder_is_refused_and_untouched(self):
        docs = self._folder_with_file("Users", "Me", "Documents")
        messages = []
        summary = core.delete_dir_contents(docs, log=messages.append)
        self.assertTrue(summary["refused"])
        self.assertEqual(summary["deleted_bytes"], 0)
        self.assertEqual(os.listdir(docs), ["precious.docx"])
        self.assertIn("protected", " ".join(messages))

    def test_a_dot_dot_spelling_of_documents_is_refused_and_untouched(self):
        # The reported bypass: "...\\Temp\\..\\Documents" IS Documents, but
        # used to look like an ordinary folder, so its files were deleted.
        docs = self._folder_with_file("Users", "Me", "Documents")
        os.makedirs(os.path.join(self.tmp, "Users", "Me", "Temp"))
        sneaky = os.path.join(self.tmp, "Users", "Me", "Temp", "..", "Documents")
        summary = core.delete_dir_contents(sneaky)
        self.assertTrue(summary["refused"])
        self.assertEqual(os.listdir(docs), ["precious.docx"])

    def test_a_symlink_pointing_at_documents_is_refused_and_untouched(self):
        docs = self._folder_with_file("Users", "Me", "Documents")
        link = os.path.join(self.tmp, "cache")
        try:
            os.symlink(docs, link)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks not supported on this platform/OS")
        summary = core.delete_dir_contents(link)
        self.assertTrue(summary["refused"])
        self.assertEqual(os.listdir(docs), ["precious.docx"])

    def test_named_system_folder_is_refused(self):
        windows = self._folder_with_file("Windows")
        summary = core.delete_dir_contents(windows)
        self.assertTrue(summary["refused"])
        self.assertEqual(os.listdir(windows), ["precious.docx"])

    def test_drive_root_is_refused_before_anything_is_listed(self):
        with unittest.mock.patch("junk_cleaner.os.scandir", side_effect=AssertionError("must not list a drive root")):
            summary = core.delete_dir_contents("/")
        self.assertTrue(summary["refused"])

    def test_subfolder_of_a_protected_folder_is_still_cleaned(self):
        # Only the critical folder itself is blocked, not folders inside it.
        inner = self._folder_with_file("Users", "Me", "Documents", "OldTemp")
        summary = core.delete_dir_contents(inner)
        self.assertFalse(summary["refused"])
        self.assertEqual(os.listdir(inner), [])

    def test_ordinary_folder_is_not_refused(self):
        folder = self._folder_with_file("SomeApp", "cache")
        summary = core.delete_dir_contents(folder)
        self.assertFalse(summary["refused"])
        self.assertEqual(os.listdir(folder), [])

    def test_no_shipped_category_path_is_itself_protected(self):
        # Guards against a future category (or a rename) accidentally
        # pointing at something the engine would now silently refuse.
        for cat in core.build_categories():
            for path in cat["paths"]:
                with self.subTest(category=cat["id"], path=path):
                    self.assertFalse(core.is_protected_root(path))


class TestReadOnlyFilesAreDeleted(unittest.TestCase):
    """Regression: on Windows, os.remove() refuses a file marked read-only
    (PermissionError), and that used to be treated as "in use" - so such
    files (and their folders) were never cleaned. Linux doesn't behave
    that way, so every test here patches os.remove to follow the Windows
    rule: a file without the write bit can't be removed.
    """

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        real_remove = os.remove

        def windows_remove(path, *a, **kw):
            if not os.stat(path).st_mode & stat.S_IWRITE:
                raise PermissionError(13, "[WinError 5] Access is denied", path)
            return real_remove(path, *a, **kw)

        self._patch = unittest.mock.patch("junk_cleaner.os.remove", side_effect=windows_remove)
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        for root, dirs, files in os.walk(self.tmp):
            for name in files + dirs:
                try:
                    os.chmod(os.path.join(root, name), stat.S_IWRITE | stat.S_IREAD)
                except OSError:
                    pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _make(self, *parts, content=b"x" * 1000, readonly=False):
        path = os.path.join(self.tmp, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(content)
        if readonly:
            os.chmod(path, stat.S_IREAD)
        return path

    def test_top_level_read_only_file_is_deleted_and_counted(self):
        ro = self._make("locked_by_attribute.tmp", readonly=True)
        summary = core.delete_dir_contents(self.tmp)
        self.assertFalse(os.path.exists(ro))
        self.assertEqual(summary["deleted_bytes"], 1000)
        self.assertEqual(summary["skipped"], [])

    def test_read_only_file_in_subfolder_lets_the_whole_folder_go(self):
        self._make("pkg", "extracted.dll", readonly=True)
        self._make("pkg", "other.dat")
        summary = core.delete_dir_contents(self.tmp)
        self.assertEqual(os.listdir(self.tmp), [])
        self.assertEqual(summary["deleted_bytes"], 2000)
        self.assertEqual(summary["skipped"], [])

    def test_read_only_file_matching_a_file_filter_is_deleted(self):
        ro = self._make("thumbcache_32.db", readonly=True)
        keep = self._make("keep_me.txt", readonly=True)
        core.delete_dir_contents(self.tmp, file_filter=lambda n: n.startswith("thumbcache_"))
        self.assertFalse(os.path.exists(ro))
        self.assertTrue(os.path.exists(keep), "non-matching file must survive")

    def test_genuinely_denied_writable_file_is_still_skipped(self):
        # Not read-only, so a PermissionError really means "in use".
        locked = self._make("in_use.tmp")
        original = os.remove.side_effect

        def deny_that_file(path, *a, **kw):
            if os.path.abspath(path) == os.path.abspath(locked):
                raise PermissionError("simulated: file in use")
            return original(path, *a, **kw)

        os.remove.side_effect = deny_that_file
        summary = core.delete_dir_contents(self.tmp)
        self.assertTrue(os.path.exists(locked))
        self.assertIn(locked, summary["skipped"])

    def test_read_only_file_that_still_cannot_be_removed_is_restored(self):
        # In use AND read-only: after clearing the bit the retry still
        # fails, so the file must be skipped with its read-only bit back.
        stuck = self._make("stuck.tmp", readonly=True)

        def always_denied(path, *a, **kw):
            raise PermissionError("simulated: file in use")

        os.remove.side_effect = always_denied
        summary = core.delete_dir_contents(self.tmp)
        self.assertTrue(os.path.exists(stuck))
        self.assertIn(stuck, summary["skipped"])
        self.assertFalse(os.stat(stuck).st_mode & stat.S_IWRITE, "read-only bit must be put back")


class TestBuildCategories(unittest.TestCase):
    def test_returns_list_with_required_keys(self):
        cats = core.build_categories()
        self.assertGreater(len(cats), 0)
        for cat in cats:
            for key in ("id", "name", "desc", "paths", "needs_admin", "default_checked", "badge"):
                self.assertIn(key, cat)

    def test_ids_are_unique(self):
        cats = core.build_categories()
        ids = [c["id"] for c in cats]
        self.assertEqual(len(ids), len(set(ids)))

    def test_badge_is_either_safe_or_caution(self):
        cats = core.build_categories()
        for cat in cats:
            self.assertIn(cat["badge"], ("safe", "caution"))

    def test_caution_categories_default_off(self):
        # Anything marked "caution" must start unchecked — the user opts
        # in, rather than it being cleaned automatically by default.
        cats = {c["id"]: c for c in core.build_categories()}
        for cat_id in ("crash_dumps", "prefetch", "shader_cache"):
            self.assertEqual(cats[cat_id]["badge"], "caution")
            self.assertFalse(cats[cat_id]["default_checked"])

    def test_daily_safe_categories_default_on(self):
        # The everyday-safe categories must stay checked by default so a
        # routine clean covers them without extra taps.
        cats = {c["id"]: c for c in core.build_categories()}
        for cat_id in (
            "user_temp", "windows_temp", "chrome_cache", "chrome_beta_cache",
            "firefox_cache", "edge_cache", "thumbnail_cache", "wer_reports",
            "inet_cache", "system_wer",
        ):
            self.assertEqual(cats[cat_id]["badge"], "safe")
            self.assertTrue(cats[cat_id]["default_checked"])

    def test_windows_update_categories_are_not_present(self):
        # Windows Update caches are intentionally never offered.
        ids = {c["id"] for c in core.build_categories()}
        self.assertNotIn("windows_update_cache", ids)
        self.assertNotIn("delivery_optimization", ids)


class TestChromiumCachePaths(unittest.TestCase):
    """Chrome/Edge cache cleaning covers every profile (not just Default)
    and every known cache-type subfolder (not just the main HTTP cache) —
    these are the folders that quietly bloat and slow a browser down over
    time. This still shows up in the UI as a single "Chrome Browser
    Cache" checkbox; only what's behind it got more thorough.
    """

    def setUp(self):
        self.localapp = tempfile.mkdtemp()
        self._old_localapp = os.environ.get("LOCALAPPDATA")
        os.environ["LOCALAPPDATA"] = self.localapp

    def tearDown(self):
        if self._old_localapp is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = self._old_localapp
        shutil.rmtree(self.localapp, ignore_errors=True)

    def _make_profile(self, browser_root, profile_name):
        profile_dir = os.path.join(self.localapp, *browser_root, "User Data", profile_name)
        os.makedirs(profile_dir, exist_ok=True)
        with open(os.path.join(profile_dir, "Preferences"), "w") as f:
            f.write("{}")
        return profile_dir

    def test_covers_every_chrome_profile_not_just_default(self):
        self._make_profile(("Google", "Chrome"), "Default")
        self._make_profile(("Google", "Chrome"), "Profile 1")

        cats = {c["id"]: c for c in core.build_categories()}
        paths = cats["chrome_cache"]["paths"]

        self.assertTrue(any(os.path.join("Default", "Cache") in p for p in paths))
        self.assertTrue(any(os.path.join("Profile 1", "Cache") in p for p in paths))

    def test_covers_more_than_just_the_main_cache_folder(self):
        self._make_profile(("Google", "Chrome"), "Default")

        cats = {c["id"]: c for c in core.build_categories()}
        paths = cats["chrome_cache"]["paths"]

        for subfolder in ("Code Cache", "GPUCache"):
            self.assertTrue(
                any(subfolder in p for p in paths),
                f"expected a path containing {subfolder!r}, got {paths}",
            )
        self.assertTrue(any(os.path.join("Service Worker", "CacheStorage") in p for p in paths))

    def test_edge_and_chrome_paths_never_mix(self):
        self._make_profile(("Google", "Chrome"), "Default")
        self._make_profile(("Microsoft", "Edge"), "Default")

        cats = {c["id"]: c for c in core.build_categories()}
        chrome_paths = cats["chrome_cache"]["paths"]
        edge_paths = cats["edge_cache"]["paths"]

        self.assertTrue(all("Chrome" in p for p in chrome_paths))
        self.assertTrue(all("Edge" in p for p in edge_paths))

    def test_no_profiles_means_empty_paths_not_a_crash(self):
        cats = {c["id"]: c for c in core.build_categories()}
        self.assertEqual(cats["chrome_cache"]["paths"], [])
        self.assertEqual(cats["edge_cache"]["paths"], [])

    def test_profile_folders_are_scanned_only_once_for_both_browsers(self):
        # Performance regression guard: building the chrome_cache and
        # edge_cache categories together used to call
        # browser_cleaner.get_browser_profiles() twice (once per browser),
        # even though that single call already scans both browsers'
        # profile folders. build_categories() now fetches it once and
        # shares the result between both categories.
        self._make_profile(("Google", "Chrome"), "Default")
        self._make_profile(("Microsoft", "Edge"), "Default")

        real_fn = core.browser_cleaner.get_browser_profiles
        call_count = 0

        def counting_wrapper():
            nonlocal call_count
            call_count += 1
            return real_fn()

        with unittest.mock.patch.object(
            core.browser_cleaner, "get_browser_profiles", side_effect=counting_wrapper
        ):
            core.build_categories()

        self.assertEqual(call_count, 1)


class TestIsAdmin(unittest.TestCase):
    def test_off_windows_returns_false(self):
        with unittest.mock.patch.object(core, "is_windows", return_value=False):
            self.assertFalse(core.is_admin())

    def test_reflects_the_windows_api_result(self):
        fake_windll = unittest.mock.MagicMock()
        fake_windll.shell32.IsUserAnAdmin.return_value = 1
        with unittest.mock.patch.object(core, "is_windows", return_value=True), \
             unittest.mock.patch("junk_cleaner.ctypes.windll", fake_windll, create=True):
            self.assertTrue(core.is_admin())

    def test_a_raised_error_is_caught_not_propagated(self):
        fake_windll = unittest.mock.MagicMock()
        fake_windll.shell32.IsUserAnAdmin.side_effect = OSError("boom")
        with unittest.mock.patch.object(core, "is_windows", return_value=True), \
             unittest.mock.patch("junk_cleaner.ctypes.windll", fake_windll, create=True):
            self.assertFalse(core.is_admin())


class TestGetRecycleBinSize(unittest.TestCase):
    def test_off_windows_returns_zero(self):
        with unittest.mock.patch.object(core, "is_windows", return_value=False):
            self.assertEqual(core.get_recycle_bin_size(), 0)

    def test_nonzero_hresult_means_the_size_is_not_trusted(self):
        # If the query call itself fails, don't report whatever happens to
        # be sitting in the (possibly stale/uninitialized) info struct.
        fake_windll = unittest.mock.MagicMock()
        fake_windll.shell32.SHQueryRecycleBinW.return_value = 1  # any non-zero HRESULT
        with unittest.mock.patch.object(core, "is_windows", return_value=True), \
             unittest.mock.patch("junk_cleaner.ctypes.windll", fake_windll, create=True):
            self.assertEqual(core.get_recycle_bin_size(), 0)

    def test_a_raised_error_is_caught_not_propagated(self):
        fake_windll = unittest.mock.MagicMock()
        fake_windll.shell32.SHQueryRecycleBinW.side_effect = OSError("boom")
        with unittest.mock.patch.object(core, "is_windows", return_value=True), \
             unittest.mock.patch("junk_cleaner.ctypes.windll", fake_windll, create=True):
            self.assertEqual(core.get_recycle_bin_size(), 0)


class TestEmptyRecycleBin(unittest.TestCase):
    """empty_recycle_bin() must not trust SHEmptyRecycleBinW's HRESULT on
    its own — that specific API is documented (and confirmed by real-world
    bug reports against PowerShell's own Clear-RecycleBin cmdlet) to
    return a non-zero/error code even when the Recycle Bin was already
    empty. The only reliable signal is the actual state afterward, which
    is what these tests check.
    """

    def test_off_windows_returns_false(self):
        with unittest.mock.patch.object(core, "is_windows", return_value=False):
            self.assertFalse(core.empty_recycle_bin())

    def test_reports_success_when_bin_ends_up_empty(self):
        with unittest.mock.patch.object(core, "is_windows", return_value=True), \
             unittest.mock.patch("junk_cleaner.ctypes.windll", create=True), \
             unittest.mock.patch.object(core, "get_recycle_bin_size", return_value=0):
            self.assertTrue(core.empty_recycle_bin())

    def test_reports_failure_when_bin_still_has_content_afterward(self):
        with unittest.mock.patch.object(core, "is_windows", return_value=True), \
             unittest.mock.patch("junk_cleaner.ctypes.windll", create=True), \
             unittest.mock.patch.object(core, "get_recycle_bin_size", return_value=1024):
            self.assertFalse(core.empty_recycle_bin())

    def test_already_empty_quirky_hresult_is_still_reported_as_success(self):
        # Regression guard for the exact bug this fix addresses: a
        # non-zero HRESULT (e.g. E_UNEXPECTED) from an "already empty"
        # bin must NOT be treated as a failure.
        fake_windll = unittest.mock.MagicMock()
        fake_windll.shell32.SHEmptyRecycleBinW.return_value = -2147418113  # E_UNEXPECTED
        with unittest.mock.patch.object(core, "is_windows", return_value=True), \
             unittest.mock.patch("junk_cleaner.ctypes.windll", fake_windll, create=True), \
             unittest.mock.patch.object(core, "get_recycle_bin_size", return_value=0):
            self.assertTrue(core.empty_recycle_bin())

    def test_a_raised_error_is_caught_not_propagated(self):
        fake_windll = unittest.mock.MagicMock()
        fake_windll.shell32.SHEmptyRecycleBinW.side_effect = OSError("boom")
        with unittest.mock.patch.object(core, "is_windows", return_value=True), \
             unittest.mock.patch("junk_cleaner.ctypes.windll", fake_windll, create=True):
            self.assertFalse(core.empty_recycle_bin())


class _FakeLocalAppData(unittest.TestCase):
    """Base for tests that need a throwaway LOCALAPPDATA ("Local") and
    APPDATA ("Roaming"), so no real browser folder is ever involved.
    Has no tests of its own.
    """

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.localapp = os.path.join(self.root, "Local")
        self.appdata = os.path.join(self.root, "Roaming")
        os.makedirs(self.localapp)
        os.makedirs(self.appdata)
        self._saved_env = {k: os.environ.get(k) for k in ("LOCALAPPDATA", "APPDATA")}
        os.environ["LOCALAPPDATA"] = self.localapp
        os.environ["APPDATA"] = self.appdata

    def tearDown(self):
        for key, value in self._saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(self.root, ignore_errors=True)

    def _file(self, *parts, content=b"x" * 100):
        path = os.path.join(*parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(content)
        return path

    def _categories(self):
        return {c["id"]: c for c in core.build_categories()}

    def _clean(self, category):
        """Runs the real deletion engine over every path of a category,
        exactly as Quick Clean and Junk Cleanup do."""
        for path in category["paths"]:
            core.delete_dir_contents(path)


class TestChromeBetaCache(_FakeLocalAppData):
    """Chrome Beta keeps its own "User Data" folder next to Chrome's, so
    it needs its own category - and must never mix with stable Chrome."""

    def _beta_profile(self, name):
        profile = os.path.join(self.localapp, "Google", "Chrome Beta", "User Data", name)
        self._file(profile, "Preferences", content=b"{}")
        return profile

    def test_every_beta_profile_and_cache_folder_is_covered(self):
        self._beta_profile("Default")
        self._beta_profile("Profile 1")
        paths = self._categories()["chrome_beta_cache"]["paths"]
        user_data = os.path.join(self.localapp, "Google", "Chrome Beta", "User Data")
        for profile in ("Default", "Profile 1"):
            for sub in ("Cache", "Code Cache", "GPUCache"):
                self.assertIn(os.path.join(user_data, profile, sub), paths)

    def test_chrome_and_chrome_beta_never_mix(self):
        self._beta_profile("Default")
        self._file(self.localapp, "Google", "Chrome", "User Data", "Default", "Preferences", content=b"{}")
        cats = self._categories()
        beta_marker = os.sep + "Chrome Beta" + os.sep
        self.assertTrue(cats["chrome_beta_cache"]["paths"])
        self.assertTrue(cats["chrome_cache"]["paths"])
        self.assertTrue(all(beta_marker in p for p in cats["chrome_beta_cache"]["paths"]))
        self.assertFalse(any(beta_marker in p for p in cats["chrome_cache"]["paths"]))

    def test_no_chrome_beta_means_empty_paths_not_a_crash(self):
        self.assertEqual(self._categories()["chrome_beta_cache"]["paths"], [])

    def test_cleaning_removes_cache_but_never_history_cookies_or_logins(self):
        profile = self._beta_profile("Default")
        history = self._file(profile, "History", content=b"history")
        logins = self._file(profile, "Login Data", content=b"secret")
        cookies = self._file(profile, "Network", "Cookies", content=b"cookie")
        cache_file = self._file(profile, "Cache", "Cache_Data", "f_000001")
        code_file = self._file(profile, "Code Cache", "js", "abc_0")

        self._clean(self._categories()["chrome_beta_cache"])

        self.assertFalse(os.path.exists(cache_file))
        self.assertFalse(os.path.exists(code_file))
        for keep in (history, logins, cookies):
            self.assertTrue(os.path.exists(keep), keep)


class TestFirefoxCache(_FakeLocalAppData):
    """Firefox cache cleaning touches ONLY three cache folders inside the
    *local* profile. The main profile (bookmarks, history, logins,
    cookies, add-ons) lives under Roaming and must never be touched.
    """

    def _local_profile(self, name):
        return os.path.join(self.localapp, "Mozilla", "Firefox", "Profiles", name)

    def _paths(self):
        return self._categories()["firefox_cache"]["paths"]

    def test_no_firefox_means_empty_paths_not_a_crash(self):
        self.assertEqual(self._paths(), [])

    def test_every_local_profile_gets_exactly_the_three_cache_folders(self):
        a = self._local_profile("abcd1234.default-release")
        b = self._local_profile("wxyz5678.dev-edition-default")
        os.makedirs(a)
        os.makedirs(b)
        expected = {os.path.join(p, sub) for p in (a, b) for sub in ("cache2", "startupCache", "thumbnails")}
        self.assertEqual(set(self._paths()), expected)

    def test_cleaning_empties_the_caches_but_leaves_the_rest_of_the_local_profile(self):
        profile = self._local_profile("abcd1234.default-release")
        entry = self._file(profile, "cache2", "entries", "E1")
        startup = self._file(profile, "startupCache", "startupCache.8.little")
        thumb = self._file(profile, "thumbnails", "t1.png")
        safebrowsing = self._file(profile, "safebrowsing", "google-trackwhite.sbstore")
        other = self._file(profile, "some_other_local_file.db")

        self._clean(self._categories()["firefox_cache"])

        for gone in (entry, startup, thumb):
            self.assertFalse(os.path.exists(gone), gone)
        for kept in (safebrowsing, other):
            self.assertTrue(os.path.exists(kept), kept)
        # The cache folders themselves stay: the engine only empties them.
        for sub in ("cache2", "startupCache", "thumbnails"):
            self.assertTrue(os.path.isdir(os.path.join(profile, sub)), sub)

    def test_roaming_profile_is_never_listed_or_touched(self):
        roaming = os.path.join(self.appdata, "Mozilla", "Firefox", "Profiles", "abcd1234.default-release")
        keep = [
            self._file(roaming, "places.sqlite"),
            self._file(roaming, "logins.json"),
            self._file(roaming, "key4.db"),
            self._file(roaming, "cookies.sqlite"),
            self._file(roaming, "extensions", "addon@example.xpi"),
            # even a leftover cache2 on the Roaming side is not ours to touch
            self._file(roaming, "cache2", "entries", "OLD"),
        ]
        self._file(self._local_profile("abcd1234.default-release"), "cache2", "entries", "E1")

        paths = self._paths()
        self.assertTrue(paths)
        self.assertTrue(all(p.startswith(self.localapp) for p in paths))

        self._clean(self._categories()["firefox_cache"])

        for path in keep:
            self.assertTrue(os.path.exists(path), path)

    def test_microsoft_store_build_is_found_and_other_packages_ignored(self):
        store_profile = os.path.join(
            self.localapp, "Packages", "Mozilla.Firefox_n80bbvh6b1yt8", "LocalCache", "Local",
            "Mozilla", "Firefox", "Profiles", "qrst9999.default-release",
        )
        os.makedirs(store_profile)
        os.makedirs(os.path.join(
            self.localapp, "Packages", "Other.App_123", "LocalCache", "Local",
            "Mozilla", "Firefox", "Profiles", "x.default",
        ))
        paths = self._paths()
        self.assertIn(os.path.join(store_profile, "cache2"), paths)
        self.assertFalse(any("Other.App_123" in p for p in paths))

    def test_stray_files_next_to_profiles_are_ignored(self):
        self._file(self.localapp, "Mozilla", "Firefox", "Profiles", "notes.txt")
        self.assertEqual(self._paths(), [])

    def test_a_symlinked_profile_folder_is_never_followed(self):
        real = os.path.join(self.root, "elsewhere", "real.default")
        precious = self._file(real, "cache2", "entries", "PRECIOUS")
        profiles_dir = os.path.join(self.localapp, "Mozilla", "Firefox", "Profiles")
        os.makedirs(profiles_dir)
        try:
            os.symlink(real, os.path.join(profiles_dir, "link.default"), target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks not supported on this platform/OS")

        self.assertEqual(self._paths(), [])
        self._clean(self._categories()["firefox_cache"])
        self.assertTrue(os.path.exists(precious))


class TestSystemCaches(_FakeLocalAppData):
    """Windows Internet Cache, System Error Reports and the (optional)
    graphics shader cache: each must touch only its own folders."""

    def setUp(self):
        super().setUp()
        self.programdata = os.path.join(self.root, "ProgramData")
        os.makedirs(self.programdata)
        self.locallow = os.path.join(self.root, "LocalLow")
        self._saved_pd = os.environ.get("PROGRAMDATA")
        os.environ["PROGRAMDATA"] = self.programdata

    def tearDown(self):
        if self._saved_pd is None:
            os.environ.pop("PROGRAMDATA", None)
        else:
            os.environ["PROGRAMDATA"] = self._saved_pd
        super().tearDown()

    # ---- Windows Internet Cache
    def test_internet_cache_is_safe_and_covers_only_inetcache(self):
        cat = self._categories()["inet_cache"]
        self.assertEqual(cat["paths"], [os.path.join(self.localapp, "Microsoft", "Windows", "INetCache")])
        self.assertEqual(cat["badge"], "safe")
        self.assertTrue(cat["default_checked"])
        self.assertFalse(cat["needs_admin"])

    def test_cleaning_internet_cache_leaves_its_neighbours_alone(self):
        win = os.path.join(self.localapp, "Microsoft", "Windows")
        junk = self._file(win, "INetCache", "IE", "ABCD", "page[1].htm")
        thumbs = self._file(win, "Explorer", "thumbcache_32.db")
        wer = self._file(win, "WER", "keep.txt")
        self._clean(self._categories()["inet_cache"])
        self.assertFalse(os.path.exists(junk))
        self.assertTrue(os.path.exists(thumbs))
        self.assertTrue(os.path.exists(wer))

    # ---- System Error Reports
    def test_system_error_reports_need_admin_and_cover_only_archive_and_queue(self):
        cat = self._categories()["system_wer"]
        wer = os.path.join(self.programdata, "Microsoft", "Windows", "WER")
        self.assertEqual(cat["paths"], [os.path.join(wer, "ReportArchive"), os.path.join(wer, "ReportQueue")])
        self.assertTrue(cat["needs_admin"])
        self.assertEqual(cat["badge"], "safe")

    def test_cleaning_system_error_reports_leaves_the_rest_of_programdata(self):
        wer = os.path.join(self.programdata, "Microsoft", "Windows", "WER")
        archived = self._file(wer, "ReportArchive", "AppCrash_x", "Report.wer")
        queued = self._file(wer, "ReportQueue", "Critical_y", "Report.wer")
        in_progress = self._file(wer, "Temp", "WER1234.tmp")
        other = self._file(self.programdata, "Microsoft", "Windows", "Start Menu", "keep.lnk")
        self._clean(self._categories()["system_wer"])
        self.assertFalse(os.path.exists(archived))
        self.assertFalse(os.path.exists(queued))
        self.assertTrue(os.path.exists(in_progress))
        self.assertTrue(os.path.exists(other))

    def test_system_error_reports_have_no_paths_when_programdata_is_unknown(self):
        os.environ.pop("PROGRAMDATA", None)
        self.assertEqual(self._categories()["system_wer"]["paths"], [])

    # ---- Graphics shader cache
    def test_shader_cache_is_caution_off_by_default_and_not_for_quick_clean(self):
        cats = self._categories()
        cat = cats["shader_cache"]
        self.assertEqual(cat["badge"], "caution")
        self.assertFalse(cat["default_checked"])
        # Quick Clean takes every "safe" category, so no safe category may
        # reach into a shader folder (that would stutter games every day).
        shader = set(cat["paths"])
        for other in cats.values():
            if other["badge"] == "safe":
                self.assertFalse(shader & set(other["paths"]), other["id"])

    def test_shader_cache_covers_exactly_the_known_cache_folders(self):
        expected = {
            os.path.join(self.localapp, "D3DSCache"),
            os.path.join(self.localapp, "NVIDIA", "DXCache"),
            os.path.join(self.localapp, "NVIDIA", "GLCache"),
            os.path.join(self.localapp, "AMD", "DxCache"),
            os.path.join(self.localapp, "AMD", "GLCache"),
            os.path.join(self.locallow, "NVIDIA", "PerDriverVersion", "DXCache"),
            os.path.join(self.locallow, "NVIDIA", "PerDriverVersion", "GLCache"),
        }
        self.assertEqual(set(self._categories()["shader_cache"]["paths"]), expected)

    def test_cleaning_shader_cache_never_touches_driver_settings_or_other_folders(self):
        gone = [
            self._file(self.localapp, "D3DSCache", "abc", "shader.bin"),
            self._file(self.localapp, "NVIDIA", "DXCache", "a.toc"),
            self._file(self.localapp, "NVIDIA", "GLCache", "b.bin"),
            self._file(self.localapp, "AMD", "DxCache", "c.bin"),
            self._file(self.locallow, "NVIDIA", "PerDriverVersion", "DXCache", "d.bin"),
        ]
        kept = [
            self._file(self.localapp, "NVIDIA", "NvBackend", "settings.json"),
            self._file(self.localapp, "NVIDIA", "ComputeCache", "compute.bin"),
            self._file(self.localapp, "AMD", "CN", "config.xml"),
            self._file(self.locallow, "NVIDIA", "PerDriverVersion", "profile.dat"),
        ]
        self._clean(self._categories()["shader_cache"])
        for path in gone:
            self.assertFalse(os.path.exists(path), path)
        for path in kept:
            self.assertTrue(os.path.exists(path), path)
        # the cache folders themselves stay; only their contents go
        self.assertTrue(os.path.isdir(os.path.join(self.localapp, "NVIDIA", "DXCache")))

    def test_no_system_cache_paths_when_the_environment_is_empty(self):
        os.environ.pop("PROGRAMDATA", None)
        os.environ.pop("LOCALAPPDATA", None)
        cats = self._categories()
        for cat_id in ("inet_cache", "system_wer", "shader_cache"):
            self.assertEqual(cats[cat_id]["paths"], [], cat_id)


class TestOnFileCallback(unittest.TestCase):
    def test_reports_every_deleted_file_including_nested(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.mkdir(os.path.join(tmp, "sub"))
            files = [os.path.join(tmp, "a.txt"), os.path.join(tmp, "sub", "b.txt")]
            for f in files:
                with open(f, "w") as h:
                    h.write("x")
            seen = []
            core.delete_dir_contents(tmp, on_file=seen.append)
            self.assertEqual(sorted(seen), sorted(files))


class TestDeleteMany(unittest.TestCase):
    """delete_many() cleans several folders a couple at a time. It must give
    exactly the same results as cleaning them one by one, and must never let
    two threads work on the same files.
    """

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _folder(self, name, sizes=(10, 20, 30), under=None):
        path = os.path.join(under or self.tmp, name)
        os.makedirs(path)
        for i, size in enumerate(sizes):
            with open(os.path.join(path, f"f{i}.bin"), "wb") as f:
                f.write(b"x" * size)
        return path

    def test_no_jobs_gives_an_empty_list(self):
        self.assertEqual(core.delete_many([]), [])

    def test_everything_is_deleted_and_results_follow_job_order(self):
        a = self._folder("a", (100,))
        b = self._folder("b", (10, 20))
        c = self._folder("c", (1, 2, 3, 4))
        results = core.delete_many([(a, None), (b, None), (c, None)])
        self.assertEqual([r["deleted_bytes"] for r in results], [100, 30, 10])
        self.assertEqual([r["deleted_files"] for r in results], [1, 2, 4])
        for folder in (a, b, c):
            self.assertEqual(os.listdir(folder), [])
            self.assertTrue(os.path.isdir(folder), "the folder itself must survive")

    def test_same_result_as_one_at_a_time(self):
        seq_root = os.path.join(self.tmp, "seq")
        par_root = os.path.join(self.tmp, "par")
        os.makedirs(seq_root)
        os.makedirs(par_root)
        seq = [(self._folder(f"d{i}", (i + 1, 50), under=seq_root), None) for i in range(6)]
        par = [(self._folder(f"d{i}", (i + 1, 50), under=par_root), None) for i in range(6)]
        one_by_one = core.delete_many(seq, workers=1)
        together = core.delete_many(par, workers=2)
        self.assertEqual(one_by_one, together)

    def test_independent_folders_really_run_at_the_same_time(self):
        a, b = self._folder("a"), self._folder("b")
        both_inside = threading.Barrier(2, timeout=5)   # only opens if two jobs are inside at once

        def fake(path, log=None, file_filter=None, on_file=None, file_pool=None):
            both_inside.wait()
            return {"deleted_bytes": 1, "deleted_files": 1, "deleted_dirs": 0, "skipped": [], "refused": False}

        with unittest.mock.patch.object(core, "delete_dir_contents", side_effect=fake):
            results = core.delete_many([(a, None), (b, None)], workers=2)
        self.assertEqual(len(results), 2)

    def test_one_worker_means_one_at_a_time_in_the_calling_thread(self):
        folders = [self._folder(f"d{i}") for i in range(4)]
        seen_threads, active, most = [], [0], [0]
        lock = threading.Lock()

        def fake(path, log=None, file_filter=None, on_file=None, file_pool=None):
            seen_threads.append(threading.current_thread())
            with lock:
                active[0] += 1
                most[0] = max(most[0], active[0])
            time.sleep(0.01)
            with lock:
                active[0] -= 1
            return {"deleted_bytes": 0, "deleted_files": 0, "deleted_dirs": 0, "skipped": [], "refused": False}

        with unittest.mock.patch.object(core, "delete_dir_contents", side_effect=fake):
            core.delete_many([(f, None) for f in folders], workers=1)
        self.assertEqual(most[0], 1)
        self.assertEqual(set(seen_threads), {threading.current_thread()})

    def test_never_more_than_the_allowed_number_at_once(self):
        folders = [self._folder(f"d{i}") for i in range(8)]
        active, most = [0], [0]
        lock = threading.Lock()

        def fake(path, log=None, file_filter=None, on_file=None, file_pool=None):
            with lock:
                active[0] += 1
                most[0] = max(most[0], active[0])
            time.sleep(0.02)
            with lock:
                active[0] -= 1
            return {"deleted_bytes": 0, "deleted_files": 0, "deleted_dirs": 0, "skipped": [], "refused": False}

        with unittest.mock.patch.object(core, "delete_dir_contents", side_effect=fake):
            core.delete_many([(f, None) for f in folders], workers=2)
        self.assertLessEqual(most[0], 2)

    def test_folders_inside_each_other_never_run_at_the_same_time(self):
        outer = self._folder("outer", (100,))
        inner = self._folder("inner", (50,), under=outer)
        other = self._folder("other", (7,))
        spans = {}

        def fake(path, log=None, file_filter=None, on_file=None, file_pool=None):
            start = time.monotonic()
            time.sleep(0.05)
            spans[path] = (start, time.monotonic())
            return {"deleted_bytes": 0, "deleted_files": 0, "deleted_dirs": 0, "skipped": [], "refused": False}

        with unittest.mock.patch.object(core, "delete_dir_contents", side_effect=fake):
            core.delete_many([(outer, None), (inner, None), (other, None)], workers=2)
        (s1, e1), (s2, e2) = spans[outer], spans[inner]
        self.assertTrue(e1 <= s2 or e2 <= s1, "outer and inner folder overlapped in time")

    def test_a_folder_reached_through_a_symlink_counts_as_the_same_folder(self):
        real = self._folder("real", (10,))
        link = os.path.join(self.tmp, "alias")
        try:
            os.symlink(real, link)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks not supported on this platform/OS")
        self.assertTrue(core._paths_overlap(real, link))
        spans = {}

        def fake(path, log=None, file_filter=None, on_file=None, file_pool=None):
            start = time.monotonic()
            time.sleep(0.05)
            spans[path] = (start, time.monotonic())
            return {"deleted_bytes": 0, "deleted_files": 0, "deleted_dirs": 0, "skipped": [], "refused": False}

        other = self._folder("other", (1,))
        with unittest.mock.patch.object(core, "delete_dir_contents", side_effect=fake):
            core.delete_many([(real, None), (link, None), (other, None)], workers=2)
        (s1, e1), (s2, e2) = spans[real], spans[link]
        self.assertTrue(e1 <= s2 or e2 <= s1, "a folder and its symlink alias ran at the same time")

    def test_the_same_folder_twice_is_safe_and_not_double_counted(self):
        folder = self._folder("same", (100, 200))
        results = core.delete_many([(folder, None), (folder, None)])
        self.assertEqual(sum(r["deleted_bytes"] for r in results), 300)
        self.assertEqual(os.listdir(folder), [])

    def test_protected_folder_is_still_refused_next_to_ordinary_ones(self):
        windows = self._folder("Windows", (5,))
        ordinary = self._folder("ordinary", (9,))
        results = core.delete_many([(windows, None), (ordinary, None)])
        self.assertTrue(results[0]["refused"])
        self.assertEqual(os.listdir(windows), ["f0.bin"], "a protected folder must never be emptied")
        self.assertFalse(results[1]["refused"])
        self.assertEqual(os.listdir(ordinary), [])

    def test_each_job_uses_its_own_file_filter(self):
        a = self._folder("a", (10,))
        b = self._folder("b", (10,))
        with open(os.path.join(a, "keep.txt"), "wb") as f:
            f.write(b"k")
        with open(os.path.join(b, "thumb_1.db"), "wb") as f:
            f.write(b"t")
        core.delete_many([(a, lambda n: n.endswith(".bin")), (b, lambda n: n.startswith("thumb_"))])
        self.assertEqual(sorted(os.listdir(a)), ["keep.txt"])
        self.assertEqual(sorted(os.listdir(b)), ["f0.bin"])

    def test_on_file_receives_the_job_index_and_each_removed_file(self):
        a = self._folder("a", (1, 1))
        b = self._folder("b", (1,))
        seen = []
        lock = threading.Lock()

        def record(index, path):
            with lock:
                seen.append((index, os.path.basename(path)))

        core.delete_many([(a, None), (b, None)], on_file=record)
        self.assertEqual(sorted(seen), [(0, "f0.bin"), (0, "f1.bin"), (1, "f0.bin")])

    def test_an_empty_path_job_is_harmless(self):
        folder = self._folder("real", (4,))
        results = core.delete_many([("", None), (folder, None)])
        self.assertEqual(results[0]["deleted_bytes"], 0)
        self.assertEqual(results[1]["deleted_bytes"], 4)

    def test_unexpected_error_is_raised_but_only_after_the_other_jobs_finished(self):
        bad, good = self._folder("bad"), self._folder("good", (40,))
        real = core.delete_dir_contents

        def flaky(path, log=None, file_filter=None, on_file=None, file_pool=None):
            if path == bad:
                raise RuntimeError("boom")
            return real(path, log=log, file_filter=file_filter, on_file=on_file, file_pool=file_pool)

        with unittest.mock.patch.object(core, "delete_dir_contents", side_effect=flaky), \
             self.assertRaises(RuntimeError):
            core.delete_many([(bad, None), (good, None)])
        self.assertEqual(os.listdir(good), [], "the healthy folder must still have been cleaned")


def _random_tree(root, seed):
    """A reproducible random tree: nested folders, empty folders, files of
    random size, "locked_*" files (the tests make these undeletable) and
    symlinks (which must always be left alone)."""
    rng = random.Random(seed)
    folders = [root]
    for _ in range(rng.randint(0, 25)):
        folder = os.path.join(rng.choice(folders), f"d{len(folders)}")
        os.makedirs(folder)
        folders.append(folder)
    for i, folder in enumerate(folders):
        for j in range(rng.choice([0, 0, 1, 2, 5, 30])):
            name = f"locked_{i}_{j}.bin" if rng.random() < 0.08 else f"f{i}_{j}.bin"
            with open(os.path.join(folder, name), "wb") as f:
                f.write(b"x" * rng.randint(0, 300))
    for k in range(rng.randint(0, 3)):
        try:
            os.symlink(rng.choice(folders), os.path.join(rng.choice(folders), f"link{k}"))
        except (OSError, NotImplementedError):
            pass


def _tree_listing(root):
    found = []
    for folder, _dirs, files in os.walk(root, followlinks=False):
        relative = os.path.relpath(folder, root)
        found.append(("dir", relative))
        found += [("file", os.path.join(relative, name)) for name in files]
    return sorted(found)


class TestPooledDeletionMatchesPlainDeletion(unittest.TestCase):
    """Cleaning with a pool of file workers must give EXACTLY the results of
    the plain one-by-one engine: same numbers, same skipped list, same files
    left behind, same on_file calls - including locked files and folders that
    can't be removed. This is what makes the faster engine safe to use.
    """

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.pool = ThreadPoolExecutor(max_workers=4)

    def tearDown(self):
        self.pool.shutdown(wait=True)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _clean(self, root, pool, fail_rmdir_for=None):
        real_remove_file, real_rmdir = core._remove_file, os.rmdir

        def locked_remove(path):
            if os.path.basename(path).startswith("locked_"):
                raise PermissionError("simulated: file in use")
            return real_remove_file(path)

        def busy_rmdir(path):
            if fail_rmdir_for and os.path.basename(path) == fail_rmdir_for:
                raise OSError("simulated: folder busy")
            return real_rmdir(path)

        removed = []
        with unittest.mock.patch.object(core, "_remove_file", locked_remove), \
             unittest.mock.patch.object(core.os, "rmdir", busy_rmdir):
            summary = core.delete_dir_contents(root, on_file=removed.append, file_pool=pool)
        relative = lambda p: os.path.relpath(p, root)
        summary = dict(summary, skipped=sorted(relative(p) for p in summary["skipped"]))
        return summary, sorted(relative(p) for p in removed), _tree_listing(root)

    def test_identical_results_on_many_random_trees(self):
        for seed in range(60):
            for batch_size in (1, 3, 200):
                with self.subTest(seed=seed, batch_size=batch_size):
                    plain_root = os.path.join(self.tmp, f"plain_{seed}_{batch_size}")
                    pooled_root = os.path.join(self.tmp, f"pooled_{seed}_{batch_size}")
                    os.makedirs(plain_root)
                    os.makedirs(pooled_root)
                    _random_tree(plain_root, seed)
                    _random_tree(pooled_root, seed)
                    fail_rmdir = random.Random(seed).choice([None, None, "d3", "d7"])
                    plain = self._clean(plain_root, None, fail_rmdir)
                    with unittest.mock.patch.object(core, "_BATCH_SIZE", batch_size):
                        pooled = self._clean(pooled_root, self.pool, fail_rmdir)
                    self.assertEqual(plain, pooled)

    def test_a_locked_file_keeps_only_its_own_folders(self):
        root = os.path.join(self.tmp, "r")
        os.makedirs(os.path.join(root, "a", "b"))
        os.makedirs(os.path.join(root, "clean"))
        for rel in ("a/b/locked_x.bin", "a/b/gone.bin", "a/gone.bin", "clean/gone.bin", "top.bin", "locked_top.bin"):
            with open(os.path.join(root, *rel.split("/")), "wb") as f:
                f.write(b"123")
        summary, _removed, left = self._clean(root, self.pool)
        self.assertEqual(sorted(summary["skipped"]), ["a/b/locked_x.bin".replace("/", os.sep), "locked_top.bin"])
        self.assertEqual(left, sorted([
            ("dir", "."), ("dir", "a"), ("dir", os.path.join("a", "b")),
            ("file", os.path.join("a", "b", "locked_x.bin")), ("file", os.path.join(".", "locked_top.bin")),
        ]))
        self.assertEqual(summary["deleted_bytes"], 12)           # top.bin, a/gone, a/b/gone, clean/gone
        self.assertEqual(summary["deleted_files"], 1)            # only top-level files count: top.bin
        self.assertEqual(summary["deleted_dirs"], 1)             # only "clean" went completely

    def test_a_big_flat_folder_is_emptied_and_counted_exactly(self):
        root = os.path.join(self.tmp, "flat")
        os.makedirs(root)
        for i in range(3000):
            with open(os.path.join(root, f"f{i}"), "wb") as f:
                f.write(b"x" * 7)
        summary = core.delete_dir_contents(root, file_pool=self.pool)
        self.assertEqual(os.listdir(root), [])
        self.assertEqual((summary["deleted_bytes"], summary["deleted_files"], summary["skipped"]), (21000, 3000, []))

    def test_a_filter_keeps_using_the_plain_path_and_leaves_folders_alone(self):
        root = os.path.join(self.tmp, "thumbs")
        os.makedirs(os.path.join(root, "sub"))
        for name in ("thumb_1.db", "keep.dat", os.path.join("sub", "thumb_2.db")):
            with open(os.path.join(root, name), "wb") as f:
                f.write(b"x")
        core.delete_dir_contents(root, file_filter=lambda n: n.startswith("thumb_"), file_pool=self.pool)
        self.assertEqual(sorted(os.listdir(root)), ["keep.dat", "sub"])
        self.assertEqual(os.listdir(os.path.join(root, "sub")), ["thumb_2.db"])

    def test_a_protected_folder_is_still_refused_and_untouched_with_a_pool(self):
        docs = os.path.join(self.tmp, "Users", "Me", "Documents")
        os.makedirs(docs)
        with open(os.path.join(docs, "precious.docx"), "wb") as f:
            f.write(b"x")
        summary = core.delete_dir_contents(docs, file_pool=self.pool)
        self.assertTrue(summary["refused"])
        self.assertEqual(os.listdir(docs), ["precious.docx"])

    def test_links_inside_are_left_alone_and_their_targets_untouched(self):
        outside = os.path.join(self.tmp, "outside")
        os.makedirs(outside)
        with open(os.path.join(outside, "important.txt"), "wb") as f:
            f.write(b"x")
        root = os.path.join(self.tmp, "r")
        os.makedirs(os.path.join(root, "sub"))
        try:
            os.symlink(outside, os.path.join(root, "top_link"))
            os.symlink(outside, os.path.join(root, "sub", "nested_link"))
        except (OSError, NotImplementedError):
            self.skipTest("symlinks not supported on this platform/OS")
        core.delete_dir_contents(root, file_pool=self.pool)
        self.assertEqual(os.listdir(outside), ["important.txt"])
        self.assertTrue(os.path.islink(os.path.join(root, "top_link")))
        self.assertTrue(os.path.islink(os.path.join(root, "sub", "nested_link")))

    def test_an_error_in_the_on_file_callback_surfaces_and_does_not_hang(self):
        root = os.path.join(self.tmp, "r")
        os.makedirs(root)
        for i in range(50):
            with open(os.path.join(root, f"f{i}"), "wb") as f:
                f.write(b"x")

        def explode(_path):
            raise RuntimeError("callback bug")

        outcome = []

        def work():
            try:
                core.delete_dir_contents(root, on_file=explode, file_pool=self.pool)
                outcome.append("returned")
            except RuntimeError:
                outcome.append("raised")

        worker = threading.Thread(target=work)
        worker.start()
        worker.join(timeout=20)
        self.assertFalse(worker.is_alive(), "cleaning hung after an error in a worker")
        self.assertEqual(outcome, ["raised"])

    def test_delete_many_gives_the_same_results_with_and_without_the_file_pool(self):
        results = {}
        for label, file_workers in (("one_by_one", 1), ("pooled", 4)):
            base = os.path.join(self.tmp, label)
            jobs = []
            for c in range(3):
                folder = os.path.join(base, f"cat{c}")
                os.makedirs(folder)
                _random_tree(folder, 100 + c)
                jobs.append((folder, None))
            summaries = core.delete_many(jobs, file_workers=file_workers)
            results[label] = ([dict(s, skipped=sorted(os.path.relpath(p, base) for p in s["skipped"])) for s in summaries],
                              _tree_listing(base))
        self.assertEqual(results["one_by_one"], results["pooled"])

    def test_delete_many_does_not_leave_its_worker_threads_running(self):
        folder = os.path.join(self.tmp, "r")
        os.makedirs(folder)
        before = threading.active_count()
        core.delete_many([(folder, None)], file_workers=4)
        deadline = time.monotonic() + 5
        while threading.active_count() > before and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertLessEqual(threading.active_count(), before)


class _FakeEntry:
    """Just enough of os.DirEntry for _is_link_or_reparse_point()."""

    def __init__(self, symlink=False, attributes=0, stat_error=False):
        self._symlink, self._attributes, self._stat_error = symlink, attributes, stat_error

    def is_symlink(self):
        return self._symlink

    def stat(self, follow_symlinks=True):
        if self._stat_error:
            raise OSError("simulated")
        return type("St", (), {"st_file_attributes": self._attributes})()


class TestJunctionsAreNeverEntered(unittest.TestCase):
    """A Windows junction is NOT reported as a symlink. It used to be skipped
    only inside sub-folders; a junction sitting directly in the folder being
    cleaned was entered and the folder it points at was emptied."""

    def test_the_reparse_point_check(self):
        reparse = stat.FILE_ATTRIBUTE_REPARSE_POINT
        self.assertTrue(core._is_link_or_reparse_point(_FakeEntry(symlink=True)))
        self.assertTrue(core._is_link_or_reparse_point(_FakeEntry(attributes=reparse | stat.FILE_ATTRIBUTE_DIRECTORY)))
        self.assertTrue(core._is_link_or_reparse_point(_FakeEntry(stat_error=True)), "unreadable = unsafe")
        self.assertFalse(core._is_link_or_reparse_point(_FakeEntry(attributes=stat.FILE_ATTRIBUTE_DIRECTORY)))

    def _run(self, pool):
        tmp = tempfile.mkdtemp()
        try:
            target = os.path.join(tmp, "somewhere_else")
            os.makedirs(target)
            with open(os.path.join(target, "important.txt"), "wb") as f:
                f.write(b"x")
            cleaned = os.path.join(tmp, "cache")
            os.makedirs(os.path.join(cleaned, "junction_dir"))     # stands in for a junction
            with open(os.path.join(cleaned, "junction_dir", "inside.txt"), "wb") as f:
                f.write(b"x")
            with open(os.path.join(cleaned, "plain.tmp"), "wb") as f:
                f.write(b"x")
            real_check = core._is_link_or_reparse_point
            as_junction = lambda entry: entry.name == "junction_dir" or real_check(entry)
            with unittest.mock.patch.object(core, "_is_link_or_reparse_point", as_junction):
                summary = core.delete_dir_contents(cleaned, file_pool=pool)
            self.assertEqual(sorted(os.listdir(cleaned)), ["junction_dir"])
            self.assertEqual(os.listdir(os.path.join(cleaned, "junction_dir")), ["inside.txt"])
            self.assertEqual(os.listdir(target), ["important.txt"])
            self.assertEqual(summary["deleted_files"], 1)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_a_junction_directly_in_the_cleaned_folder_is_skipped_by_the_plain_engine(self):
        self._run(None)

    def test_a_junction_directly_in_the_cleaned_folder_is_skipped_by_the_pooled_engine(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            self._run(pool)


class TestBraveVivaldiOperaCaches(unittest.TestCase):
    """Brave, Vivaldi and Opera are Chromium-based like Chrome. Their cache
    folders are cleaned exactly like Chrome's - and, above all, the things
    that sit next to the cache (cookies, history, saved logins, bookmarks)
    are never touched. Paths come from the browsers' documented locations:
    Brave  %LOCALAPPDATA%\\BraveSoftware\\Brave-Browser\\User Data\\<profile>
    Vivaldi %LOCALAPPDATA%\\Vivaldi\\User Data\\<profile>
    Opera  cache in %LOCALAPPDATA%\\Opera Software\\Opera Stable (profile is in
           %APPDATA%, which is not listed at all).
    """

    PRECIOUS = ("Cookies", "History", "Login Data", "Bookmarks", "Preferences", os.path.join("Network", "Cookies"))

    def setUp(self):
        self.local = tempfile.mkdtemp()
        self.env = unittest.mock.patch.dict(os.environ, {"LOCALAPPDATA": self.local, "TEMP": os.path.join(self.local, "Temp")})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.local, ignore_errors=True)

    def _file(self, *parts, content=b"data"):
        path = os.path.join(self.local, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(content)
        return path

    def _chromium_profile(self, user_data, profile):
        """A profile folder with cache AND the precious files beside it."""
        base = [*user_data, profile]
        self._file(*base, "Preferences", content=b"{}")
        for sub in core._CHROMIUM_CACHE_SUBFOLDERS:
            self._file(*base, sub, "entry.bin", content=b"c" * 100)
        for name in self.PRECIOUS:
            if name != "Preferences":   # already written above
                self._file(*base, name, content=b"precious")

    def _category(self, cat_id):
        return next(c for c in core.build_categories() if c["id"] == cat_id)

    def test_brave_paths_cover_every_real_profile_and_only_cache_folders(self):
        brave = ("BraveSoftware", "Brave-Browser", "User Data")
        self._chromium_profile(brave, "Default")
        self._chromium_profile(brave, "Profile 1")
        os.makedirs(os.path.join(self.local, *brave, "Crashpad"))        # not a profile: no Preferences file
        paths = self._category("brave_cache")["paths"]
        expected = {os.path.join(self.local, *brave, p, sub) for p in ("Default", "Profile 1") for sub in core._CHROMIUM_CACHE_SUBFOLDERS}
        self.assertEqual(set(paths), expected)

    def test_vivaldi_paths_cover_every_real_profile(self):
        self._chromium_profile(("Vivaldi", "User Data"), "Default")
        paths = self._category("vivaldi_cache")["paths"]
        self.assertEqual(set(paths), {os.path.join(self.local, "Vivaldi", "User Data", "Default", sub) for sub in core._CHROMIUM_CACHE_SUBFOLDERS})

    def test_opera_cache_is_the_local_folder_itself_with_no_profile_level(self):
        paths = self._category("opera_cache")["paths"]
        base = os.path.join(self.local, "Opera Software", "Opera Stable")
        self.assertEqual(set(paths), {os.path.join(base, sub) for sub in core._CHROMIUM_CACHE_SUBFOLDERS})

    def test_cleaning_removes_the_caches_and_never_touches_cookies_history_or_logins(self):
        brave = ("BraveSoftware", "Brave-Browser", "User Data")
        self._chromium_profile(brave, "Default")
        self._chromium_profile(("Vivaldi", "User Data"), "Default")
        for sub in core._CHROMIUM_CACHE_SUBFOLDERS:
            self._file("Opera Software", "Opera Stable", sub, "entry.bin", content=b"c" * 100)
        opera_local_state = self._file("Opera Software", "Opera Stable", "Local State", content=b"keep")

        jobs = [(p, None) for cid in ("brave_cache", "vivaldi_cache", "opera_cache") for p in self._category(cid)["paths"]]
        summaries = core.delete_many(jobs)
        self.assertFalse(any(s["refused"] for s in summaries))

        for user_data in (brave, ("Vivaldi", "User Data")):
            for sub in core._CHROMIUM_CACHE_SUBFOLDERS:
                self.assertEqual(os.listdir(os.path.join(self.local, *user_data, "Default", sub)), [], f"{user_data} {sub} must be emptied")
            for name in self.PRECIOUS:
                self.assertTrue(os.path.exists(os.path.join(self.local, *user_data, "Default", name)), f"{name} must survive")
        for sub in core._CHROMIUM_CACHE_SUBFOLDERS:
            self.assertEqual(os.listdir(os.path.join(self.local, "Opera Software", "Opera Stable", sub)), [])
        self.assertTrue(os.path.exists(opera_local_state))

    def test_the_cache_list_can_never_contain_a_folder_that_holds_user_data(self):
        # An independent, hard-coded list (not derived from the code under
        # test): if anyone ever adds one of these to the "cache" folders, which
        # are emptied for Chrome, Edge, Brave, Vivaldi and Opera alike, this fails.
        user_data = {
            "network", "cookies", "history", "login data", "bookmarks", "preferences", "local storage",
            "indexeddb", "extensions", "sessions", "web data", "favicons", "sync data", "local extension settings",
            "profile", "secure preferences", "top sites", "shortcuts", "current session", "last session",
        }
        for sub in core._CHROMIUM_CACHE_SUBFOLDERS:
            first_part = sub.replace("\\", "/").split("/")[0].lower()
            self.assertNotIn(first_part, user_data, f"{sub!r} must not be in the cache list")
            self.assertTrue("cache" in sub.lower(), f"{sub!r} does not look like a cache folder")

    def test_a_pc_without_these_browsers_just_gets_nothing_to_clean(self):
        for cat_id in ("brave_cache", "vivaldi_cache", "opera_cache"):
            cat = self._category(cat_id)
            if cat_id == "opera_cache":
                self.assertTrue(all(not os.path.exists(p) for p in cat["paths"]))
            else:
                self.assertEqual(cat["paths"], [])
            summaries = core.delete_many([(p, None) for p in cat["paths"]])
            self.assertEqual(sum(s["deleted_bytes"] for s in summaries), 0)

    def test_without_localappdata_there_are_no_paths_at_all(self):
        with unittest.mock.patch.dict(os.environ):
            os.environ.pop("LOCALAPPDATA", None)
            for cat_id in ("brave_cache", "vivaldi_cache", "opera_cache"):
                self.assertEqual(self._category(cat_id)["paths"], [])

    def test_they_are_everyday_safe_categories_so_quick_clean_includes_them(self):
        for cat_id in ("brave_cache", "vivaldi_cache", "opera_cache"):
            cat = self._category(cat_id)
            self.assertEqual((cat["badge"], cat["default_checked"], cat["needs_admin"]), ("safe", True, False))

    def test_no_category_overlaps_another_and_none_is_a_protected_folder(self):
        # Two categories sharing files would be cleaned twice (or in parallel);
        # a protected path would be refused. Checked with every browser present.
        for user_data in (("Google", "Chrome", "User Data"), ("Microsoft", "Edge", "User Data"),
                          ("BraveSoftware", "Brave-Browser", "User Data"), ("Vivaldi", "User Data")):
            self._chromium_profile(user_data, "Default")
        self._file("Opera Software", "Opera Stable", "Cache", "x.bin")
        everything = [(c["id"], p) for c in core.build_categories() for p in c["paths"]]
        self.assertGreater(len(everything), 20)
        for cat_id, path in everything:
            self.assertFalse(core.is_protected_root(path), f"{cat_id}: {path} is protected")
        for i, (id_a, path_a) in enumerate(everything):
            for id_b, path_b in everything[i + 1:]:
                self.assertFalse(core._paths_overlap(path_a, path_b), f"{id_a} and {id_b} overlap: {path_a} / {path_b}")

    def test_these_browsers_are_not_made_eligible_for_history_clearing(self):
        # Clearing history needs the browser's process name to check it is
        # closed; that has not been verified for these, so they stay out.
        self._chromium_profile(("BraveSoftware", "Brave-Browser", "User Data"), "Default")
        self._chromium_profile(("Vivaldi", "User Data"), "Default")
        self.assertEqual({name for name, _ in browser_cleaner.get_browser_profiles().values()}, set())


class TestChromiumProfileDirs(unittest.TestCase):
    def test_lists_only_real_profiles_with_full_paths_in_a_stable_order(self):
        tmp = tempfile.mkdtemp()
        try:
            for name in ("Profile 2", "Default", "Profile 1"):
                os.makedirs(os.path.join(tmp, name))
                with open(os.path.join(tmp, name, "Preferences"), "w") as f:
                    f.write("{}")
            os.makedirs(os.path.join(tmp, "Crashpad"))
            self.assertEqual(
                browser_cleaner.chromium_profile_dirs(tmp),
                [os.path.join(tmp, n) for n in ("Default", "Profile 1", "Profile 2")],
            )
            self.assertEqual(browser_cleaner.chromium_profile_dirs(os.path.join(tmp, "missing")), [])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
