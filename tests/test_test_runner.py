"""測試 runner 本身：計時包含 fixture，失敗照常回傳非零，開始訊息立即可見。"""
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import run_tests


class RunnerTest(unittest.TestCase):
    def test_reports_elapsed_time_including_setup_and_cleanup(self):
        stream = io.StringIO()
        clock = [10.0]

        class Example(unittest.TestCase):
            def setUp(self):
                clock[0] += 0.1
                self.addCleanup(lambda: clock.__setitem__(0, clock[0] + 0.3))

            def runTest(self):
                clock[0] += 0.2

        with patch.object(run_tests.time, "perf_counter", side_effect=lambda: clock[0]):
            result = run_tests.TimedRunner(stream=stream, verbosity=2).run(Example())
        self.assertTrue(result.wasSuccessful())
        self.assertIn("TIME 0.600s", stream.getvalue())
        self.assertIn(Example().id(), stream.getvalue())

    def test_flushes_named_start_before_running_test_body(self):
        class Stream(io.StringIO):
            flushed = ""

            def flush(self):
                self.flushed = self.getvalue()

        stream = Stream()
        outer = self

        class Example(unittest.TestCase):
            def runTest(self):
                outer.assertIn(f"START {self.id()}", stream.flushed)

        result = run_tests.TimedRunner(stream=stream, verbosity=2).run(Example())
        self.assertTrue(result.wasSuccessful(), stream.getvalue())

    def test_skips_and_failures_keep_unittest_results(self):
        class Example(unittest.TestCase):
            def test_failure(self):
                self.fail("runner failure fixture")

            @unittest.skip("runner skip fixture")
            def test_skip(self):
                pass

        stream = io.StringIO()
        result = run_tests.TimedRunner(stream=stream, verbosity=2).run(
            unittest.defaultTestLoader.loadTestsFromTestCase(Example))
        self.assertEqual(result.testsRun, 2)
        self.assertEqual(len(result.failures), 1)
        self.assertEqual(len(result.skipped), 1)
        self.assertEqual(stream.getvalue().count("TIME "), 2)

    def test_cli_discovers_selected_tests_and_propagates_failure(self):
        with tempfile.TemporaryDirectory() as root:
            fixture = Path(root) / "test_example.py"
            fixture.write_text("import unittest\nclass Example(unittest.TestCase):\n"
                               "    def test_example(self):\n        self.assertTrue(False)\n")
            command = [sys.executable, "-B", str(Path(run_tests.__file__)), "-s", root,
                       "-p", "test_example.py"]
            failed = subprocess.run(command, capture_output=True, text=True, timeout=10, cwd=root)
            self.assertEqual(failed.returncode, 1, failed.stderr)
            self.assertIn("START test_example.Example.test_example", failed.stderr)
            self.assertIn("TIME ", failed.stderr)
            self.assertIn("FAILED (failures=1)", failed.stderr)
            fixture.write_text(fixture.read_text().replace("assertTrue(False)", "assertTrue(True)"))
            passed = subprocess.run(command, capture_output=True, text=True, timeout=10, cwd=root)
            self.assertEqual(passed.returncode, 0, passed.stderr)
            self.assertIn("Ran 1 test", passed.stderr)
