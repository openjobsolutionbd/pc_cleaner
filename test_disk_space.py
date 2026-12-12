import os
import shutil
import tempfile
import unittest

import junk_cleaner as core
import disk_space as st


class TestProtectedRootGuard(unittest.TestCase):
    """The root/critical-folder guard used by the deletion engine."""

    def test_is_drive_root_windows_style(self):
        self.assertTrue(core.is_drive_root("C:\\"))
        self.assertTrue(core.is_drive_root("C:/"))
        self.assertTrue(core.is_drive_root("D:\\"))

    def test_is_drive_root_posix_style(self):
        self.assertTrue(core.is_drive_root("/"))

    def test_is_drive_root_false_for_normal_folder(self):
        self.assertFalse(core.is_drive_root("C:\\Users\\Me\\Downloads"))
        self.assertFalse(core.is_drive_root("/home/me/Downloads"))

    def test_protected_folder_names_blocked(self):
        self.assertTrue(core.is_protected_root("C:\\Windows"))
        self.assertTrue(core.is_protected_root("C:\\Program Files"))
        self.assertTrue(core.is_protected_root("C:\\Users"))
        self.assertTrue(core.is_protected_root("C:\\Windows\\System32"))

    def test_documents_blocked_only_directly_under_users(self):
        self.assertTrue(core.is_protected_root("C:\\Users\\Me\\Documents"))
        self.assertTrue(core.is_protected_root("C:\\Users\\Me\\Desktop"))
        # A folder that merely SHARES the name "Documents" somewhere
        # unrelated to a user profile is not what this guard is for.
        self.assertFalse(core.is_protected_root("D:\\Projects\\Documents"))

    def test_subfolder_of_protected_folder_is_not_protected(self):
        # Only the critical folder itself is blocked; legitimate cleanup
        # *inside* Documents/Downloads must still work.
        self.assertFalse(core.is_protected_root("C:\\Users\\Me\\Documents\\OldReports"))
        self.assertFalse(core.is_protected_root("C:\\Users\\Me\\Downloads\\Installers"))

    def test_ordinary_folder_not_protected(self):
        self.assertFalse(core.is_protected_root("C:\\Games\\SomeApp\\cache"))

    def test_empty_path_is_protected(self):
        self.assertTrue(core.is_protected_root(""))
        self.assertTrue(core.is_protected_root(None))

    # --- the path is judged by what it IS, not how it is spelled ---------
    def test_dot_dot_cannot_turn_a_protected_folder_into_an_unprotected_one(self):
        for spelled in (
            "C:\\Windows\\..",                          # is the drive root
            "C:\\Users\\Me\\Temp\\..\\..\\..",         # is the drive root
            "C:\\Users\\Me\\Temp\\..\\Documents",        # is Documents
            "C:\\Users\\Me\\Documents\\Old\\..",         # is Documents
            "C:/Windows/System32/..",                    # forward slashes
            "C:\\Games\\..\\Windows",
        ):
            with self.subTest(path=spelled):
                self.assertTrue(core.is_protected_root(spelled))

    def test_trailing_dots_and_spaces_cannot_hide_a_protected_name(self):
        # Windows treats "C:\\Windows." and "C:\\Windows " as C:\\Windows.
        for spelled in ("C:\\Windows.", "C:\\Windows ", "C:\\Windows...", "C:\\Users\\Me\\Documents. "):
            with self.subTest(path=spelled):
                self.assertTrue(core.is_protected_root(spelled))

    def test_long_path_prefix_cannot_hide_a_protected_folder(self):
        self.assertTrue(core.is_protected_root("\\\\?\\C:\\Windows"))
        self.assertTrue(core.is_protected_root("\\\\?\\C:\\"))

    def test_a_dot_dot_that_lands_on_an_ordinary_folder_is_still_allowed(self):
        self.assertFalse(core.is_protected_root("C:\\Users\\Me\\Documents\\OldReports\\..\\OldReports"))
        self.assertFalse(core.is_protected_root("C:\\Users\\Me\\AppData\\Local\\Temp\\.\\cache"))
        self.assertFalse(core.is_protected_root("D:\\Projects\\Documents"))

    def test_a_symlink_to_a_protected_folder_is_protected(self):
        tmp = tempfile.mkdtemp()
        try:
            docs = os.path.join(tmp, "Users", "Me", "Documents")
            os.makedirs(docs)
            link = os.path.join(tmp, "innocent_looking_link")
            try:
                os.symlink(docs, link)
            except (OSError, NotImplementedError):
                self.skipTest("symlinks not supported on this platform/OS")
            self.assertTrue(core.is_protected_root(link))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestDriveHelpers(unittest.TestCase):

    def test_get_free_space_valid_path(self):
        result = st.get_free_space(os.getcwd())
        self.assertIsNotNone(result)
        total, used, free = result
        self.assertGreater(total, 0)
        self.assertGreaterEqual(free, 0)

    def test_get_free_space_invalid_path_returns_none(self):
        result = st.get_free_space("/this/path/should/not/exist/at/all/12345")
        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()
