"""
Tests for startup_timing.py: the start-up stopwatch that feeds the
diagnostic report. It must never raise, and its numbers must be sensible.
"""

import os
import unittest
import unittest.mock

import startup_timing as st


class TestAgeFromFiletime(unittest.TestCase):
    NOW = 1_800_000_000.0   # an arbitrary "now" in Unix seconds

    def _ticks_for(self, unix_seconds):
        return int((unix_seconds + st._WINDOWS_EPOCH_TO_UNIX) * 1e7)

    def test_converts_windows_ticks_to_seconds_alive(self):
        age = st._age_from_filetime(self._ticks_for(self.NOW - 4.5), self.NOW)
        self.assertAlmostEqual(age, 4.5, places=3)

    def test_a_process_created_in_the_future_is_rejected(self):
        self.assertIsNone(st._age_from_filetime(self._ticks_for(self.NOW + 60), self.NOW))

    def test_an_absurdly_old_process_is_rejected(self):
        self.assertIsNone(st._age_from_filetime(self._ticks_for(self.NOW - 7200), self.NOW))


class TestProcessAge(unittest.TestCase):
    def test_not_measured_outside_windows(self):
        with unittest.mock.patch.object(st.os, "name", "posix"):
            self.assertIsNone(st._process_age_seconds())

    def test_a_failing_windows_call_gives_none_instead_of_raising(self):
        with unittest.mock.patch.object(st.os, "name", "nt"), \
             unittest.mock.patch("ctypes.WinDLL", side_effect=OSError("no kernel32"), create=True):
            self.assertIsNone(st._process_age_seconds())

    @unittest.skipUnless(os.name == "nt", "needs a real Windows process")
    def test_on_windows_the_real_value_is_a_small_positive_number(self):
        age = st._process_age_seconds()
        self.assertIsNotNone(age)
        self.assertGreaterEqual(age, 0)


class TestMarksAndReportLines(unittest.TestCase):
    def setUp(self):
        self._marks = unittest.mock.patch.object(st, "_marks", [])
        self._marks.start()

    def tearDown(self):
        self._marks.stop()

    def test_marks_are_kept_in_order_and_never_go_backwards(self):
        st.mark("first")
        st.mark("second")
        st.mark("third")
        labels = [label for label, _ in st._marks]
        times = [seconds for _, seconds in st._marks]
        self.assertEqual(labels, ["first", "second", "third"])
        self.assertEqual(times, sorted(times))
        self.assertTrue(all(t >= 0 for t in times))

    def test_mark_once_ignores_a_second_call_with_the_same_label(self):
        st.mark_once("scan")
        st.mark_once("scan")
        st.mark_once("other")
        self.assertEqual([label for label, _ in st._marks], ["scan", "other"])

    def test_report_lists_every_step(self):
        st.mark("modules loaded")
        st.mark("window shown")
        text = "\n".join(st.report_lines())
        self.assertIn("modules loaded:", text)
        self.assertIn("window shown:", text)

    def test_report_with_nothing_recorded_says_so_instead_of_failing(self):
        text = "\n".join(st.report_lines())
        self.assertIn("no start-up steps were recorded", text)

    def test_total_line_appears_only_when_the_launch_delay_is_known(self):
        st.mark("window shown")
        with unittest.mock.patch.object(st, "PROCESS_AGE_AT_START", 3.0):
            self.assertIn("TOTAL from launch to the window being shown", "\n".join(st.report_lines()))
        with unittest.mock.patch.object(st, "PROCESS_AGE_AT_START", None):
            self.assertNotIn("TOTAL", "\n".join(st.report_lines()))

    def test_unknown_launch_delay_is_stated_not_hidden(self):
        with unittest.mock.patch.object(st, "PROCESS_AGE_AT_START", None):
            self.assertIn("not measurable", st.report_lines()[0])

    def test_known_launch_delay_is_shown_in_seconds(self):
        with unittest.mock.patch.object(st, "PROCESS_AGE_AT_START", 7.25):
            self.assertIn("7.25s", st.report_lines()[0])


if __name__ == "__main__":
    unittest.main()
