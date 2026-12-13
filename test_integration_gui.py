"""
test_integration_gui.py
------------------------
Unlike the other test files, this one actually builds the Tkinter app
(needs a display — works fine on a normal Windows desktop; on Linux CI
it needs Xvfb) and drives its worker methods directly, the same way a
button click would. This is what catches cross-thread bugs that
per-function unit tests can't see (e.g. calling a Tk method from a
background thread).

Run with: python -m unittest test_integration_gui.py -v
"""

import os
import re
import shutil
import gc
import sqlite3
import tempfile
import threading
import unittest
import unittest.mock

import tkinter as tk

import pc_cleaner as wc
import cleanup_history
import translations


def _wait_for_worker_threads(timeout=5):
    """Block until the app's background worker threads (scan/clean, started
    as daemon threads) have finished. Call this BEFORE root.destroy().

    Otherwise a worker can still be running when the window is destroyed and
    end up freeing the last reference to a Tk object on its own thread.
    Tkinter then prints "main thread is not in main loop" and, in the worst
    case, aborts the whole test process ("Tcl_AsyncDelete: async handler
    deleted by the wrong thread"). Waiting makes every Tk object get freed
    on the main thread.
    """
    for t in threading.enumerate():
        if t is not threading.current_thread() and t.daemon and t.is_alive():
            t.join(timeout)


def _release_tk_objects(test):
    """Drop the test's references to the Tk root/app and collect garbage
    right now, on the main thread. Tk widgets and variables sit in reference
    cycles, so left alone they are freed whenever Python's cyclic garbage
    collector next runs, which can be on a background thread.
    """
    test.app = None
    test.root = None
    gc.collect()


def setUpModule():
    # The tests below check English wording; the app itself defaults to
    # Bangla. (test_translations.py and the language-switch tests cover Bangla.)
    translations.set_language("en")


def tearDownModule():
    translations.set_language(translations.DEFAULT_LANG)


class TestCleanJunkWorkerIntegration(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as e:
            self.skipTest(f"No display available to run the GUI: {e}")
        self.app = wc.CleanerApp(self.root)

        # Point history logging at a throwaway file for this test
        self.tmp_dir = tempfile.mkdtemp()
        self.log_file = os.path.join(self.tmp_dir, "history.json")
        cleanup_history.default_log_path = lambda: self.log_file

        # Give a fake, safe-to-delete category pointing at a temp folder
        self.fake_target = os.path.join(self.tmp_dir, "fake_temp")
        os.makedirs(self.fake_target)
        with open(os.path.join(self.fake_target, "junk.txt"), "wb") as f:
            f.write(b"x" * 999)

        self.fake_category = {
            "id": "test_fake",
            "name": "Test Fake Category",
            "desc": "test",
            "paths": [self.fake_target],
            "needs_admin": False,
            "default_checked": True,
        }

    def tearDown(self):
        self.app.shutdown()
        _wait_for_worker_threads()
        self.root.destroy()
        _release_tk_objects(self)
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _pump(self, ms=800):
        """Runs the real mainloop for a bit so queued UI updates process,
        then stops — mirrors how the shipped app behaves.
        """
        self.root.after(ms, self.root.quit)
        self.root.mainloop()

    def test_clean_worker_deletes_files_and_logs_history(self):
        self.app._clean_junk_worker([self.fake_category])
        self._pump()

        self.assertEqual(os.listdir(self.fake_target), [])

        history = cleanup_history.read_history(self.log_file)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["bytes_freed"], 999)
        self.assertIn("test_fake", history[0]["categories"])

    def test_scan_worker_updates_size_label_without_crashing(self):
        # Don't replace category_size_labels wholesale — the app's own
        # initial scan (kicked off automatically in __init__) may still
        # have queued updates in flight for the real categories.
        self.app.categories = [self.fake_category]
        self.app.category_vars = {"test_fake": tk.BooleanVar(value=True)}
        self.app.category_size_labels["test_fake"] = self.app.total_label  # reuse any real label widget

        self.app._scan_junk_worker()
        self._pump()

        self.assertEqual(self.app.category_sizes["test_fake"], 999)


    def test_scan_worker_respects_the_categorys_file_filter(self):
        # Regression: the scan used to count every file in the folder,
        # so a filtered category (Thumbnail Cache) showed a size far
        # larger than what cleaning actually frees.
        target = os.path.join(self.tmp_dir, "filtered")
        os.makedirs(target)
        with open(os.path.join(target, "thumbcache_1.db"), "wb") as f:
            f.write(b"x" * 100)
        with open(os.path.join(target, "iconcache_1.db"), "wb") as f:
            f.write(b"x" * 900)
        category = {
            "id": "test_filtered", "name": "Test Filtered", "desc": "test",
            "paths": [target], "needs_admin": False, "default_checked": True,
            "file_filter": lambda name: name.startswith("thumbcache_"),
        }
        self.app.categories = [category]
        self.app.category_vars = {"test_filtered": tk.BooleanVar(value=True)}
        self.app.category_size_labels["test_filtered"] = self.app.total_label

        self.app._scan_junk_worker()
        self._pump()

        self.assertEqual(self.app.category_sizes["test_filtered"], 100)


class TestQuickCleanWorkerIntegration(unittest.TestCase):
    """Quick Clean is meant to be a simpler, always-safe shortcut: it
    must only ever touch categories with badge == "safe", and must
    never silently include a "caution" category even if one is present
    in self.app.categories.
    """

    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as e:
            self.skipTest(f"No display available to run the GUI: {e}")
        self.app = wc.CleanerApp(self.root)

        self.tmp_dir = tempfile.mkdtemp()
        self.log_file = os.path.join(self.tmp_dir, "history.json")
        cleanup_history.default_log_path = lambda: self.log_file

        self.safe_target = os.path.join(self.tmp_dir, "safe_temp")
        self.caution_target = os.path.join(self.tmp_dir, "caution_temp")
        self.admin_target = os.path.join(self.tmp_dir, "admin_temp")
        for d in (self.safe_target, self.caution_target, self.admin_target):
            os.makedirs(d)
        for d in (self.safe_target, self.caution_target, self.admin_target):
            with open(os.path.join(d, "junk.txt"), "wb") as f:
                f.write(b"x" * 500)

        self.app.categories = [
            {
                "id": "fake_safe", "name": "Fake Safe", "desc": "test",
                "paths": [self.safe_target], "needs_admin": False,
                "default_checked": True, "badge": "safe",
            },
            {
                "id": "fake_caution", "name": "Fake Caution", "desc": "test",
                "paths": [self.caution_target], "needs_admin": False,
                "default_checked": False, "badge": "caution",
            },
            {
                "id": "fake_safe_admin", "name": "Fake Safe Admin", "desc": "test",
                "paths": [self.admin_target], "needs_admin": True,
                "default_checked": True, "badge": "safe",
            },
        ]

    def tearDown(self):
        self.app.shutdown()
        _wait_for_worker_threads()
        self.root.destroy()
        _release_tk_objects(self)
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _pump(self, ms=800):
        self.root.after(ms, self.root.quit)
        self.root.mainloop()

    def test_only_safe_badge_category_is_cleaned(self):
        with unittest.mock.patch.object(wc.junk_cleaner, "is_admin", return_value=True), \
             unittest.mock.patch.object(self.app, "scan_junk"):
            self.app._quick_clean_worker()
            self._pump()

        self.assertEqual(os.listdir(self.safe_target), [], "safe-badge category should be emptied")
        self.assertEqual(
            os.listdir(self.caution_target), ["junk.txt"],
            "caution-badge category must NEVER be touched by Quick Clean",
        )

    def test_protected_folder_category_is_refused_and_reported(self):
        # A "safe" category whose folder is a protected one (e.g. TEMP set
        # to Documents) must delete nothing, and the user must be told.
        protected = os.path.join(self.tmp_dir, "Users", "Me", "Documents")
        os.makedirs(protected)
        with open(os.path.join(protected, "precious.docx"), "w") as f:
            f.write("do not delete")
        self.app.categories = [{
            "id": "fake_protected", "name": "Fake Protected", "desc": "test",
            "paths": [protected], "needs_admin": False,
            "default_checked": True, "badge": "safe",
        }]
        with unittest.mock.patch.object(wc.junk_cleaner, "is_admin", return_value=True), \
             unittest.mock.patch.object(self.app, "scan_junk"):
            self.app._quick_clean_worker()
            self._pump()

        self.assertEqual(os.listdir(protected), ["precious.docx"])
        self.assertIn("skipped for safety", self.app.quick_status_label["text"])
        history = cleanup_history.read_history(self.log_file)
        self.assertNotIn("fake_protected", history[0]["categories"])

    def test_needs_admin_safe_category_skipped_when_not_admin(self):
        with unittest.mock.patch.object(wc.junk_cleaner, "is_admin", return_value=False), \
             unittest.mock.patch.object(self.app, "scan_junk"):
            self.app._quick_clean_worker()
            self._pump()

        self.assertEqual(os.listdir(self.safe_target), [], "non-admin safe category still cleaned")
        self.assertEqual(
            os.listdir(self.admin_target), ["junk.txt"],
            "admin-required category must be skipped gracefully when not elevated, not crash",
        )

    def test_history_logged_with_quick_mode(self):
        # With is_admin=True, BOTH safe-badge categories qualify (the
        # ordinary one and the admin-required one), so both get cleaned.
        with unittest.mock.patch.object(wc.junk_cleaner, "is_admin", return_value=True), \
             unittest.mock.patch.object(self.app, "scan_junk"):
            self.app._quick_clean_worker()
            self._pump()

        history = cleanup_history.read_history(self.log_file)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["mode"], "quick")
        self.assertEqual(history[0]["bytes_freed"], 1000)
        self.assertIn("fake_safe", history[0]["categories"])
        self.assertIn("fake_safe_admin", history[0]["categories"])
        self.assertNotIn("fake_caution", history[0]["categories"])

    def test_history_save_failure_warning_is_not_silently_overwritten(self):
        # Regression test: _quick_clean_done used to set a "couldn't save
        # history" warning on quick_status_label, then immediately
        # overwrite that same label with the plain success message a few
        # lines later — so the warning was set but never actually seen.
        # The freed-space total and the warning must both survive into
        # the one final message shown to the user.
        with unittest.mock.patch.object(wc.junk_cleaner, "is_admin", return_value=True), \
             unittest.mock.patch.object(self.app, "scan_junk"), \
             unittest.mock.patch.object(wc.cleanup_history, "log_cleanup", return_value=False):
            self.app._quick_clean_worker()
            self._pump()

        shown_text = self.app.quick_status_label["text"]
        self.assertIn("freed", shown_text, "freed-space total must still be shown")
        self.assertIn("Couldn't save to the history log", shown_text, "save-failure warning must reach the user")
        self.assertEqual(str(self.app.quick_status_label["fg"]), str(wc.Theme.WARNING))

    def test_button_re_enabled_after_run(self):
        self.app.quick_clean_btn.config(state="disabled")
        with unittest.mock.patch.object(wc.junk_cleaner, "is_admin", return_value=True), \
             unittest.mock.patch.object(self.app, "scan_junk"):
            self.app._quick_clean_worker()
            self._pump()
        self.assertEqual(str(self.app.quick_clean_btn["state"]), "normal")


class TestUiQueueSurvivesAFailingCallback(unittest.TestCase):
    """Regression: _poll_queue() used to re-arm its own 50 ms timer only
    AFTER draining the queue, so one queued callback that raised ended
    the polling for good - every later UI update from a background
    worker (button re-enable, status text, scan sizes) then never ran.
    """

    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as e:
            self.skipTest(f"No display available to run the GUI: {e}")
        # The app's own safety net would pop a modal dialog and write to
        # the real error log; keep both out of the test run.
        self._warn = unittest.mock.patch.object(wc.messagebox, "showwarning")
        self.warn = self._warn.start()
        self._rec = unittest.mock.patch.object(wc.error_log, "record", return_value=True)
        self.record = self._rec.start()
        self.app = wc.CleanerApp(self.root)

    def tearDown(self):
        self.app.shutdown()
        _wait_for_worker_threads()
        self.root.destroy()
        _release_tk_objects(self)
        self._rec.stop()
        self._warn.stop()

    def _pump(self, ms=400):
        self.root.after(ms, self.root.quit)
        self.root.mainloop()

    def test_callback_queued_after_a_failing_one_still_runs(self):
        ran = []
        self.app._ui(lambda: 1 / 0)
        self._pump()
        self.app._ui(ran.append, "after the failure")
        self._pump()
        self.assertEqual(ran, ["after the failure"])

    def test_callbacks_in_the_same_batch_after_a_failure_still_run(self):
        ran = []
        self.app._ui(lambda: 1 / 0)
        self.app._ui(ran.append, "same batch")
        self._pump()
        self.assertEqual(ran, ["same batch"])

    def test_button_is_re_enabled_even_after_an_earlier_failure(self):
        self.app._ui(lambda: 1 / 0)
        self._pump()
        self.app.quick_clean_btn.config(state="disabled")
        self.app._ui(lambda: self.app.quick_clean_btn.config(state="normal"))
        self._pump()
        self.assertEqual(str(self.app.quick_clean_btn["state"]), "normal")

    def test_the_failure_is_still_reported_not_swallowed(self):
        self.app._ui(lambda: 1 / 0)
        self._pump()
        self.assertTrue(self.record.called, "error must still reach the error log")
        self.assertTrue(self.warn.called, "user must still see the notice")


class TestLanguageSwitch(unittest.TestCase):
    """The Bangla <-> English button rebuilds the screen in the other
    language, remembers the choice, and waits while a job is running.
    """

    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as e:
            self.skipTest(f"No display available to run the GUI: {e}")
        self._key_shape = re.compile(r"^[a-z]+(\.[a-z0-9_]+)+$")
        self.tmp = tempfile.mkdtemp()
        self.settings_path = os.path.join(self.tmp, "settings.json")
        self._p1 = unittest.mock.patch.object(wc.settings, "default_path", lambda: self.settings_path)
        self._p1.start()
        translations.set_language("en")
        self.app = wc.CleanerApp(self.root)

    def tearDown(self):
        self.app.shutdown()
        _wait_for_worker_threads()
        self.root.destroy()
        _release_tk_objects(self)
        self._p1.stop()
        translations.set_language("en")
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _tab_titles(self):
        nb = self.app.tab_quick.master
        return [nb.tab(t, "text") for t in nb.tabs()]

    def _all_visible_texts(self):
        texts = []

        def walk(w):
            try:
                texts.append(str(w.cget("text")))
            except tk.TclError:
                pass
            for child in w.winfo_children():
                walk(child)

        walk(self.root)
        texts.extend(self._tab_titles())
        for col in self.app.startup_tree["columns"]:
            texts.append(self.app.startup_tree.heading(col, "text"))
        return texts

    def test_switch_to_bangla_rebuilds_the_screen(self):
        self.app.toggle_language()
        self.assertEqual(translations.get_language(), "bn")
        self.assertEqual(self._tab_titles(), [
            translations.t("tab.quick"), translations.t("tab.junk"), translations.t("tab.browser"), translations.t("tab.startup"),
        ])
        self.assertEqual(self.app.quick_clean_btn["text"], translations.t("quick.button"))
        self.assertNotEqual(self.app.quick_clean_btn["text"], "Clean Now")

    def test_switch_back_to_english(self):
        self.app.toggle_language()
        self.app.toggle_language()
        self.assertEqual(translations.get_language(), "en")
        self.assertEqual(self.app.quick_clean_btn["text"], "Clean Now")
        self.assertIn("Startup Manager", self._tab_titles())

    def test_choice_is_remembered_in_the_settings_file(self):
        self.app.toggle_language()
        self.assertEqual(wc.settings.get_language(self.settings_path), "bn")
        self.app.toggle_language()
        self.assertEqual(wc.settings.get_language(self.settings_path), "en")

    def test_screen_still_works_after_the_rebuild(self):
        self.app.toggle_language()
        self.assertTrue(hasattr(self.app, "startup_tree"))
        self.assertEqual(len(self.app.category_vars), len(self.app.categories))
        self.assertEqual(len(self.app.tab_quick.master.tabs()), 4)

    def test_switch_waits_while_a_job_is_running(self):
        self.app._active_jobs = 1
        with unittest.mock.patch.object(wc.messagebox, "showinfo") as info:
            self.app.toggle_language()
        self.assertTrue(info.called)
        self.assertEqual(translations.get_language(), "en", "language must not change mid-job")
        self.app._active_jobs = 0

    def test_a_failing_settings_save_does_not_block_the_switch(self):
        with unittest.mock.patch.object(wc.settings, "set_language", side_effect=OSError("disk full")):
            self.app.toggle_language()
        self.assertEqual(translations.get_language(), "bn")

    def test_job_counter_goes_up_during_a_job_and_back_down_after(self):
        seen = []
        self.app._run_safely(lambda: seen.append(self.app._active_jobs))
        self.assertEqual(seen, [1])
        self.assertEqual(self.app._active_jobs, 0)

    def test_job_counter_comes_back_down_even_when_the_job_fails(self):
        def boom():
            raise RuntimeError("boom")

        with unittest.mock.patch.object(wc.error_log, "record", return_value=True):
            self.app._run_safely(boom)
        self.assertEqual(self.app._active_jobs, 0)

    def test_no_raw_translation_keys_are_ever_shown(self):
        for lang in ("en", "bn", "en"):
            if translations.get_language() != lang:
                self.app.toggle_language()
            with self.subTest(lang=lang):
                shown = [t for t in self._all_visible_texts() if self._key_shape.match(t.strip())]
                self.assertEqual(shown, [])

    def test_junk_category_labels_follow_the_language(self):
        user_temp = next(c for c in self.app.categories if c["id"] == "user_temp")
        self.assertEqual(translations.cat_name(user_temp), user_temp["name"])   # English == the data
        self.app.toggle_language()
        self.assertNotEqual(translations.cat_name(user_temp), user_temp["name"])

    def test_every_category_has_translated_text_matching_the_english_data(self):
        translations.set_language("en")
        for cat in wc.build_full_categories():
            with self.subTest(category=cat["id"]):
                self.assertEqual(translations.cat_name(cat), cat["name"])
                self.assertEqual(translations.cat_desc(cat), cat["desc"])

    def test_quick_clean_messages_are_shown_in_bangla_after_the_switch(self):
        self.app.toggle_language()
        self.app._refresh_quick_last_cleaned()
        shown = self.app.quick_last_cleaned_label["text"]
        self.assertTrue(any("\u0980" <= ch <= "\u09FF" for ch in shown), shown)


class TestDiagnosticReportButton(unittest.TestCase):
    """The Quick Clean tab's "Create Report" button writes a local report
    file and tells the user where it is.
    """

    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as e:
            self.skipTest(f"No display available to run the GUI: {e}")
        self.tmp = tempfile.mkdtemp()
        self._p = unittest.mock.patch.object(wc.diagnostic_report, "default_folder", lambda: self.tmp)
        self._p.start()
        self.app = wc.CleanerApp(self.root)

    def tearDown(self):
        self.app.shutdown()
        _wait_for_worker_threads()
        self.root.destroy()
        _release_tk_objects(self)
        self._p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _pump(self, ms=1500):
        self.root.after(ms, self.root.quit)
        self.root.mainloop()

    def _reports(self):
        return [n for n in os.listdir(self.tmp) if n.startswith("diagnostics_")]

    def test_the_section_is_on_the_quick_tab(self):
        self.assertEqual(str(self.app.diag_btn["state"]), "normal")
        self.assertEqual(str(self.app.diag_open_btn["state"]), "disabled")

    def test_click_creates_a_report_and_shows_its_location(self):
        self.app.create_diagnostic_report()
        self.assertEqual(str(self.app.diag_btn["state"]), "disabled", "must be disabled while working")
        self._pump()
        reports = self._reports()
        self.assertEqual(len(reports), 1)
        self.assertIn(reports[0], self.app.diag_status_label["text"])
        self.assertEqual(str(self.app.diag_btn["state"]), "normal")
        self.assertEqual(str(self.app.diag_open_btn["state"]), "normal")
        with open(os.path.join(self.tmp, reports[0]), encoding="utf-8") as f:
            self.assertIn(f"App version: {wc.__version__}", f.read())

    def test_failure_is_reported_and_the_button_comes_back(self):
        with unittest.mock.patch.object(wc.diagnostic_report, "generate", return_value=None):
            self.app.create_diagnostic_report()
            self._pump(600)
        self.assertIn(translations.t("diag.failed"), self.app.diag_status_label["text"])
        self.assertEqual(str(self.app.diag_btn["state"]), "normal")
        self.assertEqual(str(self.app.diag_open_btn["state"]), "disabled")

    def test_open_folder_never_crashes_without_a_report_yet(self):
        with unittest.mock.patch.object(wc.os, "startfile", create=True, side_effect=OSError("nope")):
            self.app.open_report_folder()


class TestTabStructure(unittest.TestCase):
    """The app has exactly four tabs: Quick Clean, Junk Cleanup,
    Browser & Network, Startup Manager. Chrome Profile Manager and
    Shutdown Auto-Clean were removed in v1.5.0 at the user's request;
    the Startup Manager was kept.
    """

    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as e:
            self.skipTest(f"No display available to run the GUI: {e}")
        self.app = wc.CleanerApp(self.root)

    def tearDown(self):
        self.app.shutdown()
        _wait_for_worker_threads()
        self.root.destroy()
        _release_tk_objects(self)

    def test_exactly_four_tabs(self):
        notebook = self.app.tab_quick.master
        self.assertEqual(len(notebook.tabs()), 4)

    def test_tab_titles_show_a_single_ampersand(self):
        # Regression: the Browser tab was labelled "Browser && Network".
        # ttk.Notebook does not treat "&" specially, so that showed up
        # on screen as a literal double ampersand.
        notebook = self.app.tab_quick.master
        titles = [notebook.tab(t, "text") for t in notebook.tabs()]
        self.assertIn("Browser & Network", titles)
        for title in titles:
            self.assertNotIn("&&", title)

    def test_startup_manager_tab_is_present_and_named(self):
        notebook = self.app.tab_quick.master
        titles = [notebook.tab(t, "text") for t in notebook.tabs()]
        self.assertIn("Startup Manager", titles)
        self.assertTrue(hasattr(self.app, "startup_tree"))

    def test_removed_tabs_are_not_attributes(self):
        for name in ("tab_tools", "tab_auto"):
            self.assertFalse(hasattr(self.app, name), name)

    def test_removed_widgets_are_gone(self):
        for name in ("shutdown_status_label", "shutdown_log",
                     "open_chrome_profiles_btn", "close_chrome_shutdown_btn"):
            self.assertFalse(hasattr(self.app, name), name)


class TestBuildFullCategories(unittest.TestCase):
    """build_full_categories() adds the Recycle Bin on top of the plain
    junk_cleaner categories, since it needs the Shell API rather than a
    folder path — make sure it still carries a valid badge like the rest.
    """

    def test_recycle_bin_has_safe_badge_and_is_checked_by_default(self):
        cats = {c["id"]: c for c in wc.build_full_categories()}
        self.assertIn("recycle_bin", cats)
        self.assertEqual(cats["recycle_bin"]["badge"], "safe")
        self.assertTrue(cats["recycle_bin"]["default_checked"])

    def test_all_categories_have_a_badge(self):
        for cat in wc.build_full_categories():
            self.assertIn(cat.get("badge"), ("safe", "caution"))


class TestParallelCleaningIntegration(unittest.TestCase):
    """Quick Clean and Junk Cleanup now clean several folders at the same
    time. These run the real workers end to end and check the results are
    exactly what cleaning them one by one would have given.
    """

    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as e:
            self.skipTest(f"No display available to run the GUI: {e}")
        self.app = wc.CleanerApp(self.root)
        self.tmp_dir = tempfile.mkdtemp()
        self.log_file = os.path.join(self.tmp_dir, "history.json")
        self._history_patch = unittest.mock.patch.object(cleanup_history, "default_log_path", lambda: self.log_file)
        self._history_patch.start()

    def tearDown(self):
        self._history_patch.stop()
        self.app.shutdown()
        _wait_for_worker_threads()
        self.root.destroy()
        _release_tk_objects(self)
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _pump(self, ms=800):
        self.root.after(ms, self.root.quit)
        self.root.mainloop()

    def _folder(self, *parts, size=100):
        path = os.path.join(self.tmp_dir, *parts)
        os.makedirs(path)
        with open(os.path.join(path, "junk.bin"), "wb") as f:
            f.write(b"x" * size)
        return path

    def _category(self, cat_id, paths, badge="safe"):
        return {
            "id": cat_id, "name": f"Name {cat_id}", "desc": "test", "paths": paths,
            "needs_admin": False, "default_checked": True, "badge": badge,
        }

    def _quick_clean(self, categories):
        self.app.categories = categories
        with unittest.mock.patch.object(wc.junk_cleaner, "is_admin", return_value=True), \
             unittest.mock.patch.object(self.app, "scan_junk"):
            self.app._quick_clean_worker()
            self._pump()
        return cleanup_history.read_history(self.log_file)

    def _junk_log_text(self):
        return self.app.junk_log.text.get("1.0", "end")

    # ---- Quick Clean -------------------------------------------------
    def test_quick_clean_adds_up_a_category_with_two_folders(self):
        one = self._folder("one", size=300)
        two = self._folder("two", size=200)
        history = self._quick_clean([self._category("multi", [one, two])])
        self.assertEqual(history[0]["bytes_freed"], 500)
        self.assertEqual(history[0]["categories"], ["multi"])
        self.assertEqual(os.listdir(one) + os.listdir(two), [])

    def test_quick_clean_many_categories_all_cleaned_in_the_usual_order(self):
        cats = [self._category(f"c{i}", [self._folder(f"f{i}", size=10 * (i + 1))]) for i in range(6)]
        history = self._quick_clean(cats)
        self.assertEqual(history[0]["bytes_freed"], 10 * (1 + 2 + 3 + 4 + 5 + 6))
        self.assertEqual(history[0]["categories"], [f"c{i}" for i in range(6)])

    def test_quick_clean_nested_folders_in_two_categories_are_not_double_counted(self):
        outer = self._folder("outer", size=100)
        inner = self._folder("outer", "inner", size=50)
        history = self._quick_clean([self._category("outer", [outer]), self._category("inner", [inner])])
        self.assertEqual(history[0]["bytes_freed"], 150)
        self.assertEqual(os.listdir(outer), [])

    def test_quick_clean_protected_category_next_to_normal_ones_is_still_refused(self):
        protected = self._folder("Users", "Me", "Documents", size=70)
        normal = self._folder("normal", size=30)
        history = self._quick_clean([self._category("prot", [protected]), self._category("norm", [normal])])
        self.assertEqual(os.listdir(protected), ["junk.bin"])
        self.assertEqual(history[0]["categories"], ["norm"])
        self.assertEqual(history[0]["bytes_freed"], 30)

    # ---- Junk Cleanup ------------------------------------------------
    def test_junk_cleanup_cleans_everything_and_reports_each_category_in_order(self):
        a1, a2 = self._folder("a1", size=300), self._folder("a2", size=200)
        b = self._folder("b", size=400)
        self.app._clean_junk_worker([self._category("alpha", [a1, a2]), self._category("beta", [b])])
        self._pump()

        self.assertEqual(os.listdir(a1) + os.listdir(a2) + os.listdir(b), [])
        history = cleanup_history.read_history(self.log_file)
        self.assertEqual(history[0]["bytes_freed"], 900)
        self.assertEqual(history[0]["categories"], ["alpha", "beta"])

        text = self._junk_log_text()
        order = [text.index(s) for s in ("Name alpha: freed 500 B", "Name beta: freed 400 B")]
        self.assertEqual(order, sorted(order), "per-category results must come in category order")
        self.assertLess(text.index("▶ Name alpha"), text.index("Name alpha: freed"))
        self.assertIn("[Name alpha]", text, "removed files are shown with their category in front")

    def test_junk_cleanup_refuses_a_protected_category_and_says_so(self):
        protected = self._folder("Users", "Me", "Documents", size=70)
        normal = self._folder("normal", size=30)
        self.app._clean_junk_worker([self._category("prot", [protected]), self._category("norm", [normal])])
        self._pump()

        self.assertEqual(os.listdir(protected), ["junk.bin"])
        self.assertEqual(os.listdir(normal), [])
        history = cleanup_history.read_history(self.log_file)
        self.assertEqual(history[0]["categories"], ["norm"])
        self.assertIn("Name prot", self._junk_log_text())
        self.assertIn("protected", self._junk_log_text())

    def test_junk_cleanup_skips_admin_categories_when_not_admin(self):
        needs = self._folder("needs_admin", size=40)
        free = self._folder("free", size=60)
        cats = [self._category("adm", [needs]), self._category("free", [free])]
        cats[0]["needs_admin"] = True
        with unittest.mock.patch.object(wc.junk_cleaner, "is_admin", return_value=False):
            self.app._clean_junk_worker(cats)
            self._pump()
        self.assertEqual(os.listdir(needs), ["junk.bin"])
        self.assertEqual(os.listdir(free), [])


class TestClearHistoryKeepsGoingAfterOneProfileFails(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as e:
            self.skipTest(f"No display available to run the GUI: {e}")
        self.app = wc.CleanerApp(self.root)

    def tearDown(self):
        self.app.shutdown()
        _wait_for_worker_threads()
        self.root.destroy()
        _release_tk_objects(self)

    def test_the_profiles_after_a_failing_one_are_still_cleared(self):
        profiles = {"Chrome (Default)": ("Chrome", "p1"), "Chrome (Profile 1)": ("Chrome", "p2"), "Edge (Default)": ("Edge", "p3")}
        calls = []

        def fake_clear(path, log=None):
            calls.append(path)
            if path == "p1":
                raise sqlite3.DatabaseError("file is not a database")
            return True

        with unittest.mock.patch.object(wc.browser_cleaner, "get_browser_profiles", return_value=profiles), \
             unittest.mock.patch.object(wc.browser_cleaner, "is_browser_running", return_value=False), \
             unittest.mock.patch.object(wc.browser_cleaner, "clear_browsing_history", side_effect=fake_clear), \
             unittest.mock.patch.object(self.app, "check_browser_status"), \
             unittest.mock.patch.object(wc.error_log, "record") as record:
            self.app._clear_history_worker()
            self.root.after(500, self.root.quit)
            self.root.mainloop()

        self.assertEqual(calls, ["p1", "p2", "p3"], "every profile must be tried, even after one failed")
        record.assert_called_once()
        self.assertIn("Chrome (Default)", record.call_args[0][0])
        log_text = self.app.browser_log.text.get("1.0", "end")
        for label in profiles:
            self.assertIn(label, log_text)


class TestElevatedRelaunchCommand(unittest.TestCase):
    """Windows may start an elevated process in System32 whatever folder is
    asked for, so the relaunch must never depend on the current folder."""

    def _command(self, argv, executable="C:\\Python\\python.exe", frozen=False):
        with unittest.mock.patch.object(wc.sys, "argv", argv), \
             unittest.mock.patch.object(wc.sys, "executable", executable), \
             unittest.mock.patch.object(wc.sys, "frozen", frozen, create=True):
            return wc.elevated_relaunch_command()

    def test_a_relative_script_path_is_turned_into_a_full_path(self):
        tmp = tempfile.mkdtemp()
        old_cwd = os.getcwd()
        try:
            os.chdir(tmp)
            program, params, folder = self._command(["pc_cleaner.py"])
        finally:
            os.chdir(old_cwd)
            shutil.rmtree(tmp, ignore_errors=True)
        full = os.path.join(os.path.realpath(tmp), "pc_cleaner.py")
        self.assertEqual(os.path.realpath(params.strip('"')), full)
        self.assertTrue(os.path.isabs(params.strip('"')), "the script must be passed by full path")
        self.assertEqual(os.path.realpath(folder), os.path.realpath(tmp))
        self.assertEqual(program, "C:\\Python\\python.exe")

    def test_extra_arguments_are_kept_after_the_script(self):
        _, params, _ = self._command([os.path.abspath("pc_cleaner.py"), "--auto-clean"])
        self.assertTrue(params.endswith("--auto-clean"))

    def test_paths_with_spaces_are_quoted(self):
        script = os.path.join(tempfile.gettempdir(), "my folder", "pc_cleaner.py")
        _, params, _ = self._command([script])
        self.assertEqual(params, '"' + script + '"')

    def test_a_trailing_backslash_in_an_argument_does_not_break_the_quoting(self):
        _, params, _ = self._command([os.path.abspath("pc_cleaner.py"), "C:\\some dir\\"])
        self.assertTrue(params.endswith('"C:\\some dir\\\\"'))

    def test_a_packaged_exe_is_not_passed_its_own_path_as_an_argument(self):
        program, params, folder = self._command(["C:\\Apps\\PCCleaner.exe", "--auto-clean"],
                                                executable="C:\\Apps\\PCCleaner.exe", frozen=True)
        self.assertEqual(program, "C:\\Apps\\PCCleaner.exe")
        self.assertEqual(params, "--auto-clean")


class TestRestartAsAdminUsesFullPaths(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as e:
            self.skipTest(f"No display available to run the GUI: {e}")
        self.app = wc.CleanerApp(self.root)

    def tearDown(self):
        self.app.shutdown()
        _wait_for_worker_threads()
        self.root.destroy()
        _release_tk_objects(self)

    def test_shellexecute_receives_the_full_path_and_a_folder(self):
        windll = unittest.mock.MagicMock()
        windll.shell32.ShellExecuteW.return_value = 5     # "refused": keeps the window open, no UAC flow
        with unittest.mock.patch("ctypes.windll", windll, create=True), \
             unittest.mock.patch.object(wc.sys, "argv", ["pc_cleaner.py"]), \
             unittest.mock.patch.object(wc.messagebox, "showerror"):
            self.app.restart_as_admin()
        verb, program, params, folder, _show = windll.shell32.ShellExecuteW.call_args[0][1:]
        self.assertEqual(verb, "runas")
        self.assertTrue(os.path.isabs(params.strip('"')))
        self.assertTrue(os.path.isabs(folder))


class TestFileFeedIsThreadSafe(unittest.TestCase):
    """Two folders are cleaned at once, so FileFeed.add() is called from two
    threads. No line may ever be lost or sent twice.
    """

    def test_no_line_is_lost_or_duplicated_under_concurrent_adds(self):
        sent = []
        feed = wc.FileFeed(sent.append)
        threads_n, per_thread = 8, 2000

        def work(n):
            for i in range(per_thread):
                feed.add(f"{n}:{i}")

        threads = [threading.Thread(target=work, args=(n,)) for n in range(threads_n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        feed.flush()

        lines = "\n".join(sent).split("\n")
        self.assertEqual(len(lines), threads_n * per_thread)
        self.assertEqual(len(set(lines)), threads_n * per_thread)


if __name__ == "__main__":
    unittest.main()
