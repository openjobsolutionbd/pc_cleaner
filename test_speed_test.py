"""
Tests for speed_test.py. The tool deletes files, so the part that matters most
is the guard: it must only ever delete inside the throw-away folder it made.
"""

import os
import shutil
import tempfile
import unittest
import unittest.mock

import speed_test as st


def _make_run_root():
    root = tempfile.mkdtemp(prefix=st._PREFIX)
    with open(os.path.join(root, st._MARKER), "w") as handle:
        handle.write("test")
    work = os.path.join(root, "work")
    os.makedirs(work)
    return root, work


class TestGuard(unittest.TestCase):
    def setUp(self):
        self.root, self.work = _make_run_root()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_the_work_folder_inside_the_run_root_is_allowed(self):
        st._guard(self.work, self.root)   # must not raise

    def test_the_run_root_itself_is_refused(self):
        with self.assertRaises(st.NotOurFolder):
            st._guard(self.root, self.root)

    def test_a_folder_outside_the_run_root_is_refused(self):
        outside = tempfile.mkdtemp()
        try:
            with self.assertRaises(st.NotOurFolder):
                st._guard(outside, self.root)
        finally:
            shutil.rmtree(outside, ignore_errors=True)

    def test_dot_dot_cannot_escape_the_run_root(self):
        sneaky = os.path.join(self.work, "..", "..")
        with self.assertRaises(st.NotOurFolder):
            st._guard(sneaky, self.root)

    def test_a_deeper_folder_is_refused_only_the_work_folder_itself_is_allowed(self):
        deeper = os.path.join(self.work, "sub")
        os.makedirs(deeper)
        with self.assertRaises(st.NotOurFolder):
            st._guard(deeper, self.root)

    def test_a_root_without_our_marker_file_is_refused(self):
        os.remove(os.path.join(self.root, st._MARKER))
        with self.assertRaises(st.NotOurFolder):
            st._guard(self.work, self.root)

    def test_a_root_with_the_wrong_name_is_refused(self):
        other = tempfile.mkdtemp(prefix="something_else_")
        try:
            with open(os.path.join(other, st._MARKER), "w") as handle:
                handle.write("x")
            os.makedirs(os.path.join(other, "work"))
            with self.assertRaises(st.NotOurFolder):
                st._guard(os.path.join(other, "work"), other)
        finally:
            shutil.rmtree(other, ignore_errors=True)

    def test_a_link_that_points_outside_is_refused(self):
        outside = tempfile.mkdtemp()
        link = os.path.join(self.root, "looks_like_work")
        try:
            try:
                os.symlink(outside, link)
            except (OSError, NotImplementedError):
                self.skipTest("symlinks not supported on this platform/OS")
            with self.assertRaises(st.NotOurFolder):
                st._guard(link, self.root)
        finally:
            shutil.rmtree(outside, ignore_errors=True)

    def test_time_method_will_not_run_without_the_marker(self):
        os.remove(os.path.join(self.root, st._MARKER))
        with self.assertRaises(st.NotOurFolder):
            st.time_method("python-1", self.root, files=20, seed=1)


class TestTestData(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_exactly_the_requested_number_of_files_is_made(self):
        for files in (1, 39, 40, 41, 500):
            work = os.path.join(self.tmp, f"w{files}")
            os.makedirs(work)
            self.assertEqual(st.build_tree(work, files), files)
            self.assertEqual(st.count_left(work), files)

    def test_files_are_small_and_the_same_every_time_for_the_same_seed(self):
        sizes = []
        for run in (1, 2):
            work = os.path.join(self.tmp, f"r{run}")
            os.makedirs(work)
            st.build_tree(work, 100, seed=7)
            sizes.append(sorted(os.path.getsize(os.path.join(d, n)) for d, _, ns in os.walk(work) for n in ns))
        self.assertEqual(sizes[0], sizes[1])
        self.assertTrue(all(1000 <= s <= 4000 for s in sizes[0]))

    def test_files_are_spread_over_nested_folders_like_a_real_cache(self):
        work = os.path.join(self.tmp, "w")
        os.makedirs(work)
        st.build_tree(work, 400)
        depths = {os.path.relpath(d, work).count(os.sep) for d, _, ns in os.walk(work) if ns}
        self.assertEqual(depths, {1})


class TestWindowsCommands(unittest.TestCase):
    def test_the_del_and_rd_script_empties_the_folder_but_keeps_it(self):
        text = st.delbat_text("C:\\Temp\\pccleaner_speedtest_x\\work")
        self.assertIn('del /f /s /q "C:\\Temp\\pccleaner_speedtest_x\\work\\*"', text)
        self.assertIn('for /d %%d in ("C:\\Temp\\pccleaner_speedtest_x\\work\\*") do rd /s /q "%%d"', text)
        self.assertNotIn('rd /s /q "C:\\Temp\\pccleaner_speedtest_x\\work"', text, "the folder itself must stay")
        self.assertIn("\r\n", text)

    def test_robocopy_mirrors_an_empty_folder_onto_the_work_folder_in_that_order(self):
        args = st.robocopy_args("EMPTY", "WORK")
        self.assertEqual(args[:4], ["robocopy", "EMPTY", "WORK", "/MIR"])

    def test_the_cmd_method_refuses_paths_with_characters_cmd_could_misread(self):
        with self.assertRaises(RuntimeError):
            st.method_cmd_del_rd("C:\\Temp\\100%&evil\\work", "C:\\Temp\\100%&evil")


class TestSummary(unittest.TestCase):
    def test_fastest_first_and_speed_compared_with_one_at_a_time(self):
        results = {
            "python-1": {"times": [10.0, 12.0], "left": [0, 0], "error": None},
            "python-4": {"times": [5.0, 6.0], "left": [0, 0], "error": None},
        }
        text = st.summarise(results, files=1000)
        self.assertLess(text.index("PC Cleaner newer way: 4 files"), text.index("PC Cleaner older way"))
        self.assertIn("x2.00", text)
        self.assertIn("FASTEST ON THIS PC: PC Cleaner newer way: 4 files at once", text)
        self.assertIn("200 files/s", text)

    def test_a_method_that_failed_is_listed_with_its_reason_and_never_wins(self):
        results = {
            "python-1": {"times": [3.0], "left": [0], "error": None},
            "robocopy": {"times": [], "left": [], "error": "RuntimeError: boom"},
        }
        text = st.summarise(results, files=100)
        self.assertIn("did not run: RuntimeError: boom", text)
        self.assertIn("FASTEST ON THIS PC: PC Cleaner older way", text)

    def test_files_left_behind_are_called_out(self):
        results = {"python-1": {"times": [1.0], "left": [7], "error": None}}
        self.assertIn("7 files NOT deleted", st.summarise(results, files=100))


class TestRunning(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.out_file = os.path.join(self.tmp, "result.txt")
        self.before = {n for n in os.listdir(tempfile.gettempdir()) if n.startswith(st._PREFIX)}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _leftover_run_folders(self):
        now = {n for n in os.listdir(tempfile.gettempdir()) if n.startswith(st._PREFIX)}
        return now - self.before

    def test_a_small_run_writes_a_report_and_cleans_up_after_itself(self):
        lines = []
        code = st.main(["--files", "200", "--rounds", "2", "--methods", "python-1,python-4", "--out", self.out_file], out=lines.append)
        self.assertEqual(code, 0)
        with open(self.out_file, encoding="utf-8") as handle:
            report = handle.read()
        for expected in ("PC Cleaner speed test", "one file at a time", "4 files at once", "FASTEST ON THIS PC"):
            self.assertIn(expected, report)
        self.assertEqual(self._leftover_run_folders(), set(), "the test data folder must be removed afterwards")

    def test_every_method_really_empties_the_work_folder(self):
        results = st.run_all(["python-1", "python-2", "python-4", "python-8"], files=300, rounds=1, out=lambda _m: None)
        for name, info in results.items():
            self.assertIsNone(info["error"], name)
            self.assertEqual(info["left"], [0], f"{name} left files behind")

    def test_an_unknown_method_name_is_rejected(self):
        lines = []
        self.assertEqual(st.main(["--methods", "nope", "--out", self.out_file], out=lines.append), 2)
        self.assertIn("Unknown method", " ".join(lines))

    @unittest.skipIf(os.name == "nt", "the Windows-only methods are available on Windows")
    def test_windows_only_methods_are_skipped_elsewhere_and_the_baseline_still_runs(self):
        lines = []
        code = st.main(["--files", "100", "--rounds", "1", "--methods", "cmd-del-rd,robocopy", "--out", self.out_file], out=lines.append)
        self.assertEqual(code, 0)
        text = "\n".join(lines)
        self.assertIn("Not available on this PC", text)
        self.assertIn("one file at a time", text)

    def test_one_method_failing_does_not_stop_the_others(self):
        def broken(work, run_root):
            raise RuntimeError("simulated failure")

        with unittest.mock.patch.dict(st.METHODS, {"broken": ("Broken method", lambda: True, broken)}):
            results = st.run_all(["python-1", "broken"], files=100, rounds=1, out=lambda _m: None)
        self.assertIn("simulated failure", results["broken"]["error"])
        self.assertEqual(len(results["python-1"]["times"]), 1)
        self.assertEqual(self._leftover_run_folders(), set())


if __name__ == "__main__":
    unittest.main()
