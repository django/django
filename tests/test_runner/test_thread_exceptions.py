import io
import pickle
import sys
import threading
import unittest
from unittest import mock

from django.test import SimpleTestCase
from django.test.runner import (
    DebugSQLTextTestResult,
    DiscoverRunner,
    ParallelTestSuite,
    PDBDebugResult,
    RemoteTestResult,
    RemoteTestRunner,
)


class CustomSystemExit(SystemExit):
    pass


def _run_in_thread(target, name="worker"):
    thread = threading.Thread(target=target, name=name)
    thread.start()
    thread.join()


def _run_in_failing_thread(message="boom", name="failing-worker"):
    def target():
        raise ValueError(message)

    _run_in_thread(target, name=name)


def _make_sample_cases():
    class ThreadErrorSimpleTest(SimpleTestCase):
        def runTest(self):
            _run_in_failing_thread("simple boom", name="simple-worker")

    class ThreadErrorUnitTest(unittest.TestCase):
        def runTest(self):
            _run_in_failing_thread("unittest boom", name="unittest-worker")

    class MultipleThreadErrorsTest(SimpleTestCase):
        def runTest(self):
            _run_in_failing_thread("first boom", name="worker-1")
            _run_in_failing_thread("second boom", name="worker-2")

    class MainFailureAndThreadErrorTest(SimpleTestCase):
        def runTest(self):
            _run_in_failing_thread("thread boom", name="mixed-worker")
            self.fail("main failure")

    class TearDownThreadErrorTest(SimpleTestCase):
        def tearDown(self):
            _run_in_failing_thread("teardown boom", name="teardown-worker")

        def runTest(self):
            pass

    class SetUpClassThreadErrorTest(SimpleTestCase):
        @classmethod
        def setUpClass(cls):
            super().setUpClass()
            _run_in_failing_thread("setupclass boom", name="setupclass-worker")

        def runTest(self):
            pass

    class TearDownClassThreadErrorTest(SimpleTestCase):
        @classmethod
        def tearDownClass(cls):
            _run_in_failing_thread("teardownclass boom", name="teardownclass-worker")
            super().tearDownClass()

        def runTest(self):
            pass

    class CustomHookOverrideTest(SimpleTestCase):
        def runTest(self):
            seen = []
            with mock.patch("threading.excepthook", side_effect=seen.append):
                _run_in_failing_thread("handled boom", name="handled-worker")
            self.assertEqual(len(seen), 1)
            self.assertEqual(str(seen[0].exc_value), "handled boom")

    class SystemExitThreadTest(SimpleTestCase):
        def runTest(self):
            _run_in_thread(lambda: sys.exit(0), name="sys-exit-worker")

    class NonZeroSystemExitThreadTest(SimpleTestCase):
        def runTest(self):
            _run_in_thread(lambda: sys.exit(1), name="sys-exit-nonzero-worker")

    class SystemExitSubclassThreadTest(SimpleTestCase):
        def runTest(self):
            def target():
                raise CustomSystemExit("subclass boom")

            _run_in_thread(target, name="sys-exit-subclass-worker")

    class SystemExitAndErrorThreadTest(SimpleTestCase):
        def runTest(self):
            _run_in_thread(lambda: sys.exit(0), name="sys-exit-worker")
            _run_in_failing_thread("real boom", name="real-worker")

    class PassingTest(SimpleTestCase):
        def runTest(self):
            pass

    return {
        "simple": ThreadErrorSimpleTest,
        "unittest": ThreadErrorUnitTest,
        "multiple": MultipleThreadErrorsTest,
        "mixed": MainFailureAndThreadErrorTest,
        "teardown": TearDownThreadErrorTest,
        "setupclass": SetUpClassThreadErrorTest,
        "teardownclass": TearDownClassThreadErrorTest,
        "override": CustomHookOverrideTest,
        "system_exit": SystemExitThreadTest,
        "system_exit_nonzero": NonZeroSystemExitThreadTest,
        "system_exit_subclass": SystemExitSubclassThreadTest,
        "system_exit_and_error": SystemExitAndErrorThreadTest,
        "passing": PassingTest,
    }


class ThreadExceptionRunnerTests(SimpleTestCase):
    def _run_suite(self, cases, *, failfast=False, debug_sql=False, pdb=False):
        runner = DiscoverRunner(
            verbosity=0,
            failfast=failfast,
            debug_sql=debug_sql,
            pdb=pdb,
        )
        suite = unittest.TestSuite(cases)
        stream = io.StringIO()
        resultclass = runner.get_resultclass()
        result = unittest.TextTestRunner(
            stream=stream,
            verbosity=0,
            failfast=failfast,
            resultclass=resultclass,
        ).run(suite)
        return runner, result, stream.getvalue()

    def test_simple_test_case_unhandled_thread_exception_errors(self):
        cases = _make_sample_cases()
        runner, result, _ = self._run_suite([cases["simple"]()])
        self.assertIs(result.wasSuccessful(), False)
        self.assertEqual(len(result.errors), 1)
        self.assertEqual(len(result.failures), 0)
        self.assertEqual(runner.suite_result(unittest.TestSuite(), result), 1)
        tb = result.errors[0][1]
        self.assertIn("ValueError: simple boom", tb)
        self.assertIn("Unhandled exception in thread simple-worker", tb)

    def test_unittest_test_case_unhandled_thread_exception_errors(self):
        cases = _make_sample_cases()
        _, result, _ = self._run_suite([cases["unittest"]()])
        self.assertIs(result.wasSuccessful(), False)
        self.assertEqual(len(result.errors), 1)
        self.assertEqual(len(result.failures), 0)
        self.assertIn("ValueError: unittest boom", result.errors[0][1])

    def test_multiple_thread_exceptions_reported_without_leaking(self):
        cases = _make_sample_cases()
        _, result, _ = self._run_suite([cases["multiple"](), cases["passing"]()])
        self.assertEqual(len(result.errors), 2)
        self.assertEqual(len(result.failures), 0)
        self.assertIn("first boom", result.errors[0][1])
        self.assertIn("second boom", result.errors[1][1])
        self.assertEqual(result.errors[0][0].id(), result.errors[1][0].id())

    def test_main_failure_and_thread_exception_both_reported(self):
        cases = _make_sample_cases()
        _, result, _ = self._run_suite([cases["mixed"](), cases["passing"]()])
        self.assertEqual(len(result.failures), 1)
        self.assertEqual(len(result.errors), 1)
        self.assertIn("main failure", result.failures[0][1])
        self.assertIn("thread boom", result.errors[0][1])
        self.assertNotIn("PassingTest", result.errors[0][0].id())

    def test_teardown_thread_exception_reported_for_same_test(self):
        cases = _make_sample_cases()
        _, result, _ = self._run_suite([cases["teardown"](), cases["passing"]()])
        self.assertEqual(len(result.errors), 1)
        self.assertIn("teardown boom", result.errors[0][1])
        self.assertIn("TearDownThreadErrorTest", result.errors[0][0].id())

    def test_setupclass_and_teardownclass_thread_exceptions_reported(self):
        cases = _make_sample_cases()
        _, result, _ = self._run_suite(
            [cases["setupclass"](), cases["teardownclass"]()]
        )
        self.assertEqual(len(result.errors), 2)
        combined = "\n".join(tb for _, tb in result.errors)
        self.assertIn("setupclass boom", combined)
        self.assertIn("teardownclass boom", combined)

    def test_original_excepthook_restored_after_run(self):
        original = threading.excepthook
        sentinel = mock.Mock()
        cases = _make_sample_cases()
        with mock.patch("threading.excepthook", sentinel):
            self._run_suite([cases["passing"]()])
            self.assertIs(threading.excepthook, sentinel)
        self.assertIs(threading.excepthook, original)

    def test_original_excepthook_restored_when_suite_raises(self):
        sentinel = mock.Mock()

        class ExplodingSuite(unittest.TestSuite):
            def __iter__(self):
                raise RuntimeError("suite exploded")

        runner = DiscoverRunner(verbosity=0)
        with mock.patch("threading.excepthook", sentinel):
            with self.assertRaisesMessage(RuntimeError, "suite exploded"):
                unittest.TextTestRunner(
                    stream=io.StringIO(),
                    verbosity=0,
                    resultclass=runner.get_resultclass(),
                ).run(ExplodingSuite())
            self.assertIs(threading.excepthook, sentinel)

    def test_test_mocking_excepthook_does_not_fail(self):
        cases = _make_sample_cases()
        _, result, _ = self._run_suite([cases["override"]()])
        self.assertIs(result.wasSuccessful(), True)
        self.assertEqual(result.errors, [])
        self.assertEqual(result.failures, [])

    def test_debug_sql_result_reports_thread_exception_with_sql(self):
        cases = _make_sample_cases()
        _, result, output = self._run_suite([cases["simple"]()], debug_sql=True)
        self.assertIsInstance(result, DebugSQLTextTestResult)
        self.assertEqual(len(result.errors), 1)
        self.assertIn("ValueError: simple boom", output)

    def test_pdb_result_invokes_debug_for_thread_exception(self):
        cases = _make_sample_cases()
        with mock.patch.object(PDBDebugResult, "debug") as mocked_debug:
            _, result, _ = self._run_suite([cases["simple"]()], pdb=True)
        self.assertIsInstance(result, PDBDebugResult)
        self.assertEqual(len(result.errors), 1)
        mocked_debug.assert_called_once()
        self.assertEqual(str(mocked_debug.call_args.args[0][1].args[0]), "simple boom")

    def test_failfast_stops_after_thread_exception(self):
        cases = _make_sample_cases()
        _, result, _ = self._run_suite(
            [cases["simple"](), cases["passing"]()],
            failfast=True,
        )
        self.assertEqual(result.testsRun, 1)
        self.assertEqual(len(result.errors), 1)

    def test_thread_system_exit_ignored(self):
        original = threading.excepthook
        cases = _make_sample_cases()
        _, result, _ = self._run_suite(
            [cases["system_exit"](), cases["system_exit_nonzero"]()]
        )
        self.assertIs(result.wasSuccessful(), True)
        self.assertEqual(result.testsRun, 2)
        self.assertEqual(result.errors, [])
        self.assertEqual(result.failures, [])
        self.assertIs(threading.excepthook, original)

    def test_thread_system_exit_subclass_reported_as_error(self):
        cases = _make_sample_cases()
        _, result, _ = self._run_suite([cases["system_exit_subclass"]()])
        self.assertIs(result.wasSuccessful(), False)
        self.assertEqual(len(result.errors), 1)
        self.assertEqual(len(result.failures), 0)
        tb = result.errors[0][1]
        self.assertIn("CustomSystemExit: subclass boom", tb)
        self.assertIn("Unhandled exception in thread sys-exit-subclass-worker", tb)

    def test_thread_system_exit_does_not_mask_real_thread_exception(self):
        cases = _make_sample_cases()
        _, result, _ = self._run_suite([cases["system_exit_and_error"]()])
        self.assertIs(result.wasSuccessful(), False)
        self.assertEqual(len(result.errors), 1)
        self.assertEqual(len(result.failures), 0)
        tb = result.errors[0][1]
        self.assertIn("ValueError: real boom", tb)
        self.assertIn("Unhandled exception in thread real-worker", tb)


class RemoteThreadExceptionTests(SimpleTestCase):
    def test_remote_test_result_remains_picklable(self):
        result = RemoteTestResult()
        loaded = pickle.loads(pickle.dumps(result))
        self.assertEqual(result.events, loaded.events)

    def test_remote_runner_records_thread_exception_as_error(self):
        cases = _make_sample_cases()
        test = cases["simple"]()
        suite = unittest.TestSuite([test])
        remote_result = RemoteTestRunner().run(suite)

        self.assertIs(remote_result.wasSuccessful(), False)
        event_names = [event[0] for event in remote_result.events]
        self.assertIn("addError", event_names)
        self.assertNotIn("addSuccess", event_names)

        replayed = unittest.TestResult()
        pts = ParallelTestSuite([suite], processes=2)
        for event in remote_result.events:
            pts.handle_event(replayed, [test], event)
        self.assertEqual(len(replayed.errors), 1)
        self.assertIn("ValueError: simple boom", replayed.errors[0][1])
        self.assertIn(
            "Unhandled exception in thread simple-worker", replayed.errors[0][1]
        )

    def test_remote_runner_replays_orphan_error_holder_after_tests(self):
        cases = _make_sample_cases()
        test = cases["teardownclass"]()
        suite = unittest.TestSuite([test])
        remote_result = RemoteTestRunner().run(suite)

        self.assertIs(remote_result.wasSuccessful(), False)
        replayed = unittest.TestResult()
        pts = ParallelTestSuite([suite], processes=2)
        for event in remote_result.events:
            pts.handle_event(replayed, [test], event)
        self.assertEqual(len(replayed.errors), 1)
        self.assertIn("teardownclass boom", replayed.errors[0][1])
        self.assertIsInstance(replayed.errors[0][0], unittest.suite._ErrorHolder)

    def test_remote_runner_ignores_thread_system_exit(self):
        cases = _make_sample_cases()
        tests = [cases["system_exit"](), cases["system_exit_nonzero"]()]
        suite = unittest.TestSuite(tests)
        remote_result = RemoteTestRunner().run(suite)

        self.assertIs(remote_result.wasSuccessful(), True)
        event_names = [event[0] for event in remote_result.events]
        self.assertNotIn("addError", event_names)
        self.assertEqual(event_names.count("addSuccess"), 2)

        replayed = unittest.TestResult()
        pts = ParallelTestSuite([suite], processes=2)
        for event in remote_result.events:
            pts.handle_event(replayed, tests, event)
        self.assertIs(replayed.wasSuccessful(), True)
        self.assertEqual(replayed.errors, [])
        self.assertEqual(replayed.failures, [])

    def test_remote_runner_records_system_exit_subclass_as_error(self):
        cases = _make_sample_cases()
        test = cases["system_exit_subclass"]()
        suite = unittest.TestSuite([test])
        remote_result = RemoteTestRunner().run(suite)

        self.assertIs(remote_result.wasSuccessful(), False)
        event_names = [event[0] for event in remote_result.events]
        self.assertIn("addError", event_names)
        self.assertNotIn("addSuccess", event_names)

        replayed = unittest.TestResult()
        pts = ParallelTestSuite([suite], processes=2)
        for event in remote_result.events:
            pts.handle_event(replayed, [test], event)
        self.assertEqual(len(replayed.errors), 1)
        self.assertIn("CustomSystemExit: subclass boom", replayed.errors[0][1])
        self.assertIn(
            "Unhandled exception in thread sys-exit-subclass-worker",
            replayed.errors[0][1],
        )
