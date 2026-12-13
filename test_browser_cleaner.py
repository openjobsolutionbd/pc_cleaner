import os
import sqlite3
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

import browser_cleaner as bc


def _make_fake_history_db(path):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE urls (id INTEGER PRIMARY KEY, url TEXT, title TEXT)")
    conn.execute("CREATE TABLE visits (id INTEGER PRIMARY KEY, url INTEGER, visit_time INTEGER)")
    conn.execute("INSERT INTO urls (url, title) VALUES ('https://example.com', 'Example')")
    conn.execute("INSERT INTO visits (url, visit_time) VALUES (1, 123456)")
    conn.commit()
    conn.close()


def _make_fake_cookies_db(path):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE cookies (host_key TEXT, name TEXT, value TEXT)")
    conn.execute("INSERT INTO cookies VALUES ('example.com', 'session', 'super-secret-login-token')")
    conn.commit()
    conn.close()


class TestClearBrowsingHistory(unittest.TestCase):
    def setUp(self):
        self.profile_dir = tempfile.mkdtemp()
        self.history_path = os.path.join(self.profile_dir, "History")
        self.cookies_path = os.path.join(self.profile_dir, "Cookies")
        _make_fake_history_db(self.history_path)
        _make_fake_cookies_db(self.cookies_path)

    def tearDown(self):
        shutil.rmtree(self.profile_dir, ignore_errors=True)

    def test_history_rows_are_deleted(self):
        self.assertEqual(bc.get_history_entry_count(self.profile_dir), 1)
        result = bc.clear_browsing_history(self.profile_dir)
        self.assertTrue(result)
        self.assertEqual(bc.get_history_entry_count(self.profile_dir), 0)

    def test_cookies_file_is_never_modified(self):
        """The core safety guarantee: clearing history must not touch
        Cookies at all — not the file's bytes, not its contents."""
        with open(self.cookies_path, "rb") as f:
            before = f.read()
        bc.clear_browsing_history(self.profile_dir)
        with open(self.cookies_path, "rb") as f:
            after = f.read()
        self.assertEqual(before, after, "Cookies file changed — this must never happen")

        conn = sqlite3.connect(self.cookies_path)
        rows = conn.execute("SELECT value FROM cookies").fetchall()
        conn.close()
        self.assertEqual(rows, [("super-secret-login-token",)])

    def test_missing_history_file_is_not_an_error(self):
        os.remove(self.history_path)
        result = bc.clear_browsing_history(self.profile_dir)
        self.assertTrue(result)

    def test_get_history_entry_count_missing_file_returns_zero(self):
        os.remove(self.history_path)
        self.assertEqual(bc.get_history_entry_count(self.profile_dir), 0)

    def test_stale_wal_file_does_not_resurrect_cleared_history(self):
        """Real bug found by inspection: if the History file was left in
        WAL mode with an uncheckpointed -wal file next to it - completely
        normal after an abnormal shutdown (crash, force-kill, power
        loss) - clear_browsing_history() used to leave that ORIGINAL
        -wal file behind untouched after writing back the cleared copy.
        The next time anything opened the profile, SQLite would replay
        the stale WAL's old frames on top of the freshly-cleared file -
        bringing the "deleted" row right back.

        Reproduced with a genuinely orphaned WAL file (a subprocess
        that commits a WAL write then exits via os._exit(), skipping
        all cleanup - so by the time clear_browsing_history() runs,
        there is no live connection anywhere, exactly like a crashed
        Chrome, only the leftover -wal file on disk).
        """
        script = (
            "import sqlite3\n"
            f"conn = sqlite3.connect({self.history_path!r})\n"
            "conn.execute('PRAGMA journal_mode=WAL')\n"
            "conn.execute(\"INSERT INTO urls (url, title) VALUES ('https://second-site.example', 'x')\")\n"
            "conn.commit()\n"
            "import os\n"
            "os._exit(0)\n"
        )
        subprocess.run([sys.executable, "-c", script], check=True)
        self.assertTrue(
            os.path.exists(self.history_path + "-wal"),
            "test setup failed to produce an orphaned -wal file",
        )

        result = bc.clear_browsing_history(self.profile_dir)
        self.assertTrue(result)
        self.assertFalse(
            os.path.exists(self.history_path + "-wal"),
            "a stale -wal file was left behind next to the cleared History file",
        )

        # The real-world check: does a completely fresh connection (this
        # is what Chrome itself would do on next launch) see the data as
        # cleared, or does the stale WAL bring it back?
        fresh = sqlite3.connect(self.history_path)
        rows = fresh.execute("SELECT url FROM urls").fetchall()
        fresh.close()
        self.assertEqual(rows, [], "cleared history reappeared after reopening - the stale WAL resurrected it")


class TestClearedHistoryIsNotRecoverableFromTheFile(unittest.TestCase):
    """Regression: clearing history used to empty the tables but leave the
    old URLs/titles readable in the file's free pages whenever SQLite's
    secure_delete is off (its stock default, e.g. in Python on Windows).
    Every test here forces secure_delete OFF for the connection the app
    opens, so the result doesn't depend on which platform runs the test.
    """

    MARKER = b"secret-site-7.example.com"

    def setUp(self):
        self.profile_dir = tempfile.mkdtemp()
        self.history_path = os.path.join(self.profile_dir, "History")
        conn = sqlite3.connect(self.history_path)
        conn.execute("CREATE TABLE urls (id INTEGER PRIMARY KEY, url TEXT, title TEXT)")
        conn.execute("CREATE TABLE visits (id INTEGER PRIMARY KEY, url INTEGER, visit_time INTEGER)")
        conn.execute("CREATE TABLE keep_me (id INTEGER PRIMARY KEY, note TEXT)")
        for i in range(200):
            conn.execute(
                "INSERT INTO urls (url, title) VALUES (?, ?)",
                (f"https://secret-site-{i}.example.com/private/page", f"Private title {i}"),
            )
            conn.execute("INSERT INTO visits (url, visit_time) VALUES (?, ?)", (i + 1, i))
        conn.execute("INSERT INTO keep_me (note) VALUES ('untouched')")
        conn.commit()
        conn.close()

    def tearDown(self):
        shutil.rmtree(self.profile_dir, ignore_errors=True)

    def _clear_with_secure_delete_off(self, vacuum_fails=False):
        real_connect = sqlite3.connect

        class _Conn:
            def __init__(self, conn):
                self._conn = conn

            def execute(self, sql, *args):
                if vacuum_fails and sql.strip().upper() == "VACUUM":
                    raise sqlite3.OperationalError("disk full (simulated)")
                return self._conn.execute(sql, *args)

            def __getattr__(self, name):
                return getattr(self._conn, name)

        def connect_off(*args, **kwargs):
            conn = real_connect(*args, **kwargs)
            conn.execute("PRAGMA secure_delete=OFF")
            return _Conn(conn)

        with unittest.mock.patch.object(bc.sqlite3, "connect", connect_off):
            return bc.clear_browsing_history(self.profile_dir)

    def _file_bytes(self):
        with open(self.history_path, "rb") as f:
            return f.read()

    def test_marker_is_present_before_clearing(self):
        # Guards the other tests: they only mean something if the data is
        # really in the file to begin with.
        self.assertIn(self.MARKER, self._file_bytes())

    def test_deleted_urls_are_gone_from_the_file_bytes(self):
        self.assertTrue(self._clear_with_secure_delete_off())
        self.assertEqual(bc.get_history_entry_count(self.profile_dir), 0)
        data = self._file_bytes()
        self.assertNotIn(self.MARKER, data)
        self.assertNotIn(b"Private title 7", data)

    def test_other_tables_survive(self):
        self.assertTrue(self._clear_with_secure_delete_off())
        conn = sqlite3.connect(self.history_path)
        try:
            rows = conn.execute("SELECT note FROM keep_me").fetchall()
        finally:
            conn.close()
        self.assertEqual(rows, [("untouched",)])

    def test_failed_vacuum_does_not_fail_the_clear_and_still_wipes(self):
        # If VACUUM can't run (e.g. disk full) the clear must still
        # succeed, and secure_delete alone must already have zeroed the
        # deleted rows.
        self.assertTrue(self._clear_with_secure_delete_off(vacuum_fails=True))
        self.assertEqual(bc.get_history_entry_count(self.profile_dir), 0)
        self.assertNotIn(self.MARKER, self._file_bytes())


def _make_profile(user_data_dir, profile_name):
    """Creates a fake Chrome/Edge profile folder with the "Preferences"
    marker file real profiles always have."""
    profile_dir = os.path.join(user_data_dir, profile_name)
    os.makedirs(profile_dir, exist_ok=True)
    with open(os.path.join(profile_dir, "Preferences"), "w") as f:
        f.write("{}")
    return profile_dir


class TestBrowserProfileDetection(unittest.TestCase):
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

    def test_no_profiles_when_no_localappdata(self):
        old = os.environ.pop("LOCALAPPDATA", None)
        try:
            self.assertEqual(bc._browser_profiles(), {})
        finally:
            if old is not None:
                os.environ["LOCALAPPDATA"] = old

    def test_finds_only_default_when_thats_all_that_exists(self):
        chrome_dir = os.path.join(self.localapp, "Google", "Chrome", "User Data")
        _make_profile(chrome_dir, "Default")
        profiles = bc._browser_profiles()
        self.assertEqual(list(profiles.keys()), ["Chrome (Default)"])

    def test_finds_multiple_chrome_profiles_not_just_default(self):
        """The reported bug: only "Default" was ever scanned, so a second
        (or third) Chrome profile's cache/history was silently skipped."""
        chrome_dir = os.path.join(self.localapp, "Google", "Chrome", "User Data")
        _make_profile(chrome_dir, "Default")
        _make_profile(chrome_dir, "Profile 1")
        _make_profile(chrome_dir, "Profile 2")
        profiles = bc._browser_profiles()
        self.assertEqual(
            list(profiles.keys()),
            ["Chrome (Default)", "Chrome (Profile 1)", "Chrome (Profile 2)"],
        )

    def test_finds_profiles_across_both_browsers(self):
        chrome_dir = os.path.join(self.localapp, "Google", "Chrome", "User Data")
        edge_dir = os.path.join(self.localapp, "Microsoft", "Edge", "User Data")
        _make_profile(chrome_dir, "Default")
        _make_profile(edge_dir, "Default")
        _make_profile(edge_dir, "Profile 1")
        profiles = bc._browser_profiles()
        self.assertEqual(
            set(profiles.keys()),
            {"Chrome (Default)", "Edge (Default)", "Edge (Profile 1)"},
        )

    def test_value_carries_the_plain_browser_name_and_correct_path(self):
        """Callers need the plain browser name (not the per-profile label)
        to check whether that browser's process is running."""
        chrome_dir = os.path.join(self.localapp, "Google", "Chrome", "User Data")
        profile_dir = _make_profile(chrome_dir, "Profile 1")
        profiles = bc._browser_profiles()
        browser_name, path = profiles["Chrome (Profile 1)"]
        self.assertEqual(browser_name, "Chrome")
        self.assertEqual(path, profile_dir)

    def test_non_profile_folders_under_user_data_are_ignored(self):
        """Folders like Crashpad/ShaderCache sit alongside real profiles
        under "User Data" but aren't profiles (no Preferences file)."""
        chrome_dir = os.path.join(self.localapp, "Google", "Chrome", "User Data")
        _make_profile(chrome_dir, "Default")
        os.makedirs(os.path.join(chrome_dir, "Crashpad"), exist_ok=True)  # no Preferences file
        os.makedirs(os.path.join(chrome_dir, "ShaderCache"), exist_ok=True)
        profiles = bc._browser_profiles()
        self.assertEqual(list(profiles.keys()), ["Chrome (Default)"])

    def test_finds_chrome_beta_profiles_separately_from_chrome(self):
        chrome_dir = os.path.join(self.localapp, "Google", "Chrome", "User Data")
        beta_dir = os.path.join(self.localapp, "Google", "Chrome Beta", "User Data")
        _make_profile(chrome_dir, "Default")
        beta_default = _make_profile(beta_dir, "Default")
        _make_profile(beta_dir, "Profile 1")
        profiles = bc._browser_profiles()
        self.assertEqual(
            set(profiles),
            {"Chrome (Default)", "Chrome Beta (Default)", "Chrome Beta (Profile 1)"},
        )
        self.assertEqual(profiles["Chrome Beta (Default)"], ("Chrome Beta", beta_default))


class TestIsBrowserRunning(unittest.TestCase):
    """is_browser_running() asks Windows' tasklist for one executable name.
    Chrome and Chrome Beta are both chrome.exe, so Chrome Beta must be
    checked under that name: an unknown browser name means "not running",
    which would have let history clearing touch an open Chrome Beta.
    """

    def _run(self, browser, tasklist_output):
        fake = unittest.mock.Mock(stdout=tasklist_output)
        with unittest.mock.patch.object(bc, "is_windows", return_value=True), \
             unittest.mock.patch.object(bc.subprocess, "run", return_value=fake) as run:
            result = bc.is_browser_running(browser)
        return result, run

    def test_chrome_beta_is_checked_as_chrome_exe(self):
        result, run = self._run("Chrome Beta", "chrome.exe    1234 Console    1    90,000 K")
        self.assertTrue(result)
        self.assertIn("IMAGENAME eq chrome.exe", run.call_args[0][0])

    def test_not_running_when_the_executable_is_missing_from_tasklist(self):
        result, _ = self._run("Chrome Beta", "INFO: No tasks are running which match the specified criteria.")
        self.assertFalse(result)

    def test_edge_is_still_checked_as_msedge_exe(self):
        result, run = self._run("Edge", "msedge.exe 99 Console 1 50,000 K")
        self.assertTrue(result)
        self.assertIn("IMAGENAME eq msedge.exe", run.call_args[0][0])

    def test_unknown_browser_is_not_reported_running_and_runs_nothing(self):
        result, run = self._run("SomethingElse", "chrome.exe")
        self.assertFalse(result)
        run.assert_not_called()


# Column layouts of keyword_search_terms in real Chromium History files
# (Chromium's own schema dumps): older versions keep lower_term + term, newer
# ones term + normalized_term.
_SEARCH_TERMS_OLD = "keyword_id INTEGER NOT NULL, url_id INTEGER NOT NULL, lower_term LONGVARCHAR NOT NULL, term LONGVARCHAR NOT NULL"
_SEARCH_TERMS_NEW = "keyword_id INTEGER NOT NULL, url_id INTEGER NOT NULL, term VARCHAR NOT NULL, normalized_term VARCHAR NOT NULL"


def _make_chrome_like_history_db(path, new_style_terms=False):
    """A History file like a real Chromium one: besides urls/visits it has
    tables holding typed search terms, "most visited" data and downloads."""
    conn = sqlite3.connect(path)
    conn.executescript(f"""
        CREATE TABLE urls (id INTEGER PRIMARY KEY, url LONGVARCHAR, title LONGVARCHAR);
        CREATE TABLE visits (id INTEGER PRIMARY KEY, url INTEGER NOT NULL, visit_time INTEGER NOT NULL);
        CREATE TABLE visit_source (id INTEGER PRIMARY KEY, source INTEGER NOT NULL);
        CREATE TABLE keyword_search_terms ({_SEARCH_TERMS_NEW if new_style_terms else _SEARCH_TERMS_OLD});
        CREATE TABLE segments (id INTEGER PRIMARY KEY, name VARCHAR, url_id INTEGER NOT NULL);
        CREATE TABLE segment_usage (id INTEGER PRIMARY KEY, segment_id INTEGER NOT NULL, time_slot INTEGER NOT NULL, visit_count INTEGER DEFAULT 0 NOT NULL);
        CREATE TABLE presentation (url_id INTEGER PRIMARY KEY, pres_index INTEGER NOT NULL);
        CREATE TABLE downloads (id INTEGER PRIMARY KEY, target_path LONGVARCHAR NOT NULL, tab_url VARCHAR NOT NULL);
        INSERT INTO urls VALUES (1, 'https://secret.example/q', 'Secret page');
        INSERT INTO visits VALUES (1, 1, 111);
        INSERT INTO visit_source VALUES (1, 0);
        INSERT INTO keyword_search_terms VALUES (2, 1, 'my embarrassing search', 'my embarrassing search');
        INSERT INTO segments VALUES (1, 'https://secret.example/', 1);
        INSERT INTO segment_usage VALUES (1, 1, 99, 5);
        INSERT INTO presentation VALUES (1, 0);
        INSERT INTO downloads VALUES (1, 'report.pdf', 'https://downloads.example/');
    """)
    conn.commit()
    conn.close()


def _count(path, table):
    conn = sqlite3.connect(path)
    try:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    finally:
        conn.close()


class TestClearHistoryTouchesAllVisitData(unittest.TestCase):
    def setUp(self):
        self.profile = tempfile.mkdtemp()
        self.history = os.path.join(self.profile, "History")
        _make_chrome_like_history_db(self.history)
        self.cookies = os.path.join(self.profile, "Cookies")
        _make_fake_cookies_db(self.cookies)

    def tearDown(self):
        shutil.rmtree(self.profile, ignore_errors=True)

    def test_typed_search_terms_and_most_visited_data_are_cleared_too(self):
        self.assertTrue(bc.clear_browsing_history(self.profile))
        for table in ("urls", "visits", "visit_source", "keyword_search_terms", "segments", "segment_usage", "presentation"):
            self.assertEqual(_count(self.history, table), 0, f"{table} must be empty after clearing")

    def test_both_real_column_layouts_of_the_search_terms_table_work(self):
        for new_style in (False, True):
            with self.subTest(new_style_terms=new_style):
                os.remove(self.history)
                _make_chrome_like_history_db(self.history, new_style_terms=new_style)
                self.assertTrue(bc.clear_browsing_history(self.profile))
                self.assertEqual(_count(self.history, "keyword_search_terms"), 0)
                with open(self.history, "rb") as f:
                    self.assertNotIn(b"embarrassing", f.read())

    def test_the_search_text_is_really_gone_from_the_file_not_just_unlinked(self):
        bc.clear_browsing_history(self.profile)
        with open(self.history, "rb") as f:
            raw = f.read()
        self.assertNotIn(b"embarrassing", raw)
        self.assertNotIn(b"secret.example", raw)

    def test_download_list_is_left_alone_like_chromes_own_separate_choice(self):
        bc.clear_browsing_history(self.profile)
        self.assertEqual(_count(self.history, "downloads"), 1)

    def test_cookies_are_still_never_touched(self):
        with open(self.cookies, "rb") as f:
            before = f.read()
        bc.clear_browsing_history(self.profile)
        with open(self.cookies, "rb") as f:
            self.assertEqual(f.read(), before)

    def test_a_file_without_the_extra_tables_still_clears_normally(self):
        os.remove(self.history)
        _make_fake_history_db(self.history)   # only urls + visits
        self.assertTrue(bc.clear_browsing_history(self.profile))
        self.assertEqual(_count(self.history, "urls"), 0)


class TestClearHistoryWithUnusableFiles(unittest.TestCase):
    def setUp(self):
        self.profile = tempfile.mkdtemp()
        self.history = os.path.join(self.profile, "History")

    def tearDown(self):
        shutil.rmtree(self.profile, ignore_errors=True)

    def test_a_damaged_file_is_reported_and_left_exactly_as_it_was(self):
        garbage = b"this is not a sqlite database " * 40
        with open(self.history, "wb") as f:
            f.write(garbage)
        messages = []
        result = bc.clear_browsing_history(self.profile, messages.append)   # must not raise
        self.assertFalse(result)
        self.assertIn("damaged", " ".join(messages))
        with open(self.history, "rb") as f:
            self.assertEqual(f.read(), garbage)

    def test_an_unexpected_layout_gets_its_own_message_not_the_browser_is_open_one(self):
        conn = sqlite3.connect(self.history)
        conn.execute("CREATE TABLE something_else (id INTEGER)")
        conn.commit()
        conn.close()
        messages = []
        self.assertFalse(bc.clear_browsing_history(self.profile, messages.append))
        text = " ".join(messages)
        self.assertIn("unexpected layout", text)
        self.assertNotIn("still open", text)


class TestClearHistoryNeverLeavesAHalfWrittenFile(unittest.TestCase):
    """The swap-in must be atomic: if it fails part way, the real History
    file is still the untouched original and no staging file is left."""

    def setUp(self):
        self.profile = tempfile.mkdtemp()
        self.history = os.path.join(self.profile, "History")
        _make_fake_history_db(self.history)
        with open(self.history, "rb") as f:
            self.original = f.read()

    def tearDown(self):
        shutil.rmtree(self.profile, ignore_errors=True)

    def _staging_files(self):
        return [n for n in os.listdir(self.profile) if n.endswith(bc._STAGING_SUFFIX)]

    def test_a_failure_while_writing_the_new_copy_leaves_the_original_intact(self):
        real_copy2 = shutil.copy2

        def copy2_that_dies_on_the_staging_copy(src, dst, *a, **kw):
            if str(dst).endswith(bc._STAGING_SUFFIX):
                with open(dst, "wb") as partial:
                    partial.write(b"half")          # a half-written file, then the disk "fills up"
                raise OSError("simulated: disk full")
            return real_copy2(src, dst, *a, **kw)

        with unittest.mock.patch.object(bc.shutil, "copy2", side_effect=copy2_that_dies_on_the_staging_copy):
            result = bc.clear_browsing_history(self.profile)
        self.assertFalse(result)
        with open(self.history, "rb") as f:
            self.assertEqual(f.read(), self.original, "the real History file must be untouched")
        self.assertEqual(self._staging_files(), [], "no half-written staging file may be left behind")

    def test_a_failure_during_the_swap_leaves_the_original_intact_and_cleans_up(self):
        with unittest.mock.patch.object(bc.os, "replace", side_effect=PermissionError("simulated: file in use")):
            result = bc.clear_browsing_history(self.profile)
        self.assertFalse(result)
        with open(self.history, "rb") as f:
            self.assertEqual(f.read(), self.original)
        self.assertEqual(self._staging_files(), [])

    def test_success_goes_through_one_atomic_replace_and_leaves_no_staging_file(self):
        with unittest.mock.patch.object(bc.os, "replace", wraps=os.replace) as replace:
            self.assertTrue(bc.clear_browsing_history(self.profile))
        replace.assert_called_once()
        self.assertEqual(self._staging_files(), [])
        self.assertEqual(_count(self.history, "urls"), 0)


if __name__ == "__main__":
    unittest.main()
