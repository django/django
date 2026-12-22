import ctypes
import multiprocessing
import os
import pickle
import sys
import unittest
from unittest import mock
from unittest.case import TestCase
from unittest.result import TestResult
from unittest.suite import TestSuite, _ErrorHolder

from django.test import SimpleTestCase
from django.test.runner import (
    ParallelTestSuite,
    RemoteTestResult,
    _claim_database_clone_slot,
    _release_dead_worker_slots,
)

from . import models

try:
    import tblib.pickling_support
except ImportError:
    tblib = None


def _test_error_exc_info():
    try:
        raise ValueError("woops")
    except ValueError:
        return sys.exc_info()


class ExceptionThatFailsUnpickling(Exception):
    """
    After pickling, this class fails unpickling with an error about incorrect
    arguments passed to __init__().
    """

    def __init__(self, arg):
        super().__init__()

    def __reduce__(self):
        # tblib 3.2+ makes exception subclasses picklable by default.
        # Return (cls, ()) so the constructor fails on unpickle, preserving
        # the needed behavior for test_pickle_errors_detection.
        return (self.__class__, ())


class ParallelTestRunnerTest(SimpleTestCase):
    """
    End-to-end tests of the parallel test runner.

    These tests are only meaningful when running tests in parallel using
    the --parallel option, though it doesn't hurt to run them not in
    parallel.
    """

    def test_subtest(self):
        """
        Passing subtests work.
        """
        for i in range(2):
            with self.subTest(index=i):
                self.assertEqual(i, i)

    def test_system_checks(self):
        self.assertEqual(models.Person.system_check_run_count, 1)


class SampleFailingSubtest(SimpleTestCase):
    # This method name doesn't begin with "test" to prevent test discovery
    # from seeing it.
    def dummy_test(self):
        """
        A dummy test for testing subTest failures.
        """
        for i in range(3):
            with self.subTest(index=i):
                self.assertEqual(i, 1)

    # This method name doesn't begin with "test" to prevent test discovery
    # from seeing it.
    def pickle_error_test(self):
        with self.subTest("TypeError: cannot pickle memoryview object"):
            self.x = memoryview(b"")
            self.fail("expected failure")


class SampleSetUpClassSkipTest(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        raise unittest.SkipTest("Skipped in setUpClass().")

    # These method names don't begin with "test" to prevent test discovery
    # from seeing them.
    def dummy_test_1(self):
        raise AssertionError("SampleSetUpClassSkipTest.dummy_test_1() was called")

    def dummy_test_2(self):
        raise AssertionError("SampleSetUpClassSkipTest.dummy_test_2() was called")


class SampleTearDownClassSkipTest(SimpleTestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        raise unittest.SkipTest("Skipped in tearDownClass().")

    # This method name doesn't begin with "test" to prevent test discovery
    # from seeing it.
    @unittest.skip("Skipped test method.")
    def dummy_test(self):
        pass


class SampleErrorTest(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        raise ValueError("woops")
        super().setUpClass()

    # This method name doesn't begin with "test" to prevent test discovery
    # from seeing it.
    def dummy_test(self):
        raise AssertionError("SampleErrorTest.dummy_test() was called")


class RemoteTestResultTest(SimpleTestCase):
    def test_was_successful_no_events(self):
        result = RemoteTestResult()
        self.assertIs(result.wasSuccessful(), True)

    def test_was_successful_one_success(self):
        result = RemoteTestResult()
        test = None
        result.startTest(test)
        try:
            result.addSuccess(test)
        finally:
            result.stopTest(test)
        self.assertIs(result.wasSuccessful(), True)

    def test_was_successful_one_expected_failure(self):
        result = RemoteTestResult()
        test = None
        result.startTest(test)
        try:
            result.addExpectedFailure(test, _test_error_exc_info())
        finally:
            result.stopTest(test)
        self.assertIs(result.wasSuccessful(), True)

    def test_was_successful_one_skip(self):
        result = RemoteTestResult()
        test = None
        result.startTest(test)
        try:
            result.addSkip(test, "Skipped")
        finally:
            result.stopTest(test)
        self.assertIs(result.wasSuccessful(), True)

    @unittest.skipUnless(tblib is not None, "requires tblib to be installed")
    def test_was_successful_one_error(self):
        result = RemoteTestResult()
        test = None
        result.startTest(test)
        try:
            result.addError(test, _test_error_exc_info())
        finally:
            result.stopTest(test)
        self.assertIs(result.wasSuccessful(), False)

    @unittest.skipUnless(tblib is not None, "requires tblib to be installed")
    def test_was_successful_one_failure(self):
        result = RemoteTestResult()
        test = None
        result.startTest(test)
        try:
            result.addFailure(test, _test_error_exc_info())
        finally:
            result.stopTest(test)
        self.assertIs(result.wasSuccessful(), False)

    @unittest.skipUnless(tblib is not None, "requires tblib to be installed")
    def test_add_error_before_first_test(self):
        result = RemoteTestResult()
        test_id = "test_foo (tests.test_foo.FooTest.test_foo)"
        test = _ErrorHolder(test_id)
        # Call addError() without a call to startTest().
        result.addError(test, _test_error_exc_info())

        (event,) = result.events
        self.assertEqual(event[0], "addError")
        self.assertEqual(event[1], -1)
        self.assertEqual(event[2], test_id)
        error_type, _, _ = event[3]
        self.assertEqual(error_type, ValueError)
        self.assertIs(result.wasSuccessful(), False)

    def test_picklable(self):
        result = RemoteTestResult()
        loaded_result = pickle.loads(pickle.dumps(result))
        self.assertEqual(result.events, loaded_result.events)

    def test_pickle_errors_detection(self):
        picklable_error = RuntimeError("This is fine")
        not_unpicklable_error = ExceptionThatFailsUnpickling("arg")

        result = RemoteTestResult()
        result._confirm_picklable(picklable_error)

        # The exception can be pickled but not unpickled.
        pickle.dumps(not_unpicklable_error)
        msg = "__init__() missing 1 required positional argument"
        with self.assertRaisesMessage(TypeError, msg):
            result._confirm_picklable(not_unpicklable_error)

    @unittest.skipUnless(tblib is not None, "requires tblib to be installed")
    def test_unpicklable_subtest(self):
        result = RemoteTestResult()
        subtest_test = SampleFailingSubtest(methodName="pickle_error_test")
        subtest_test.run(result=result)

        events = result.events
        subtest_event = events[1]
        assertion_error = subtest_event[3]
        self.assertEqual(str(assertion_error[1]), "expected failure")

    @unittest.skipUnless(tblib is not None, "requires tblib to be installed")
    def test_add_failing_subtests(self):
        """
        Failing subtests are added correctly using addSubTest().
        """
        # Manually run a test with failing subtests to prevent the failures
        # from affecting the actual test run.
        result = RemoteTestResult()
        subtest_test = SampleFailingSubtest(methodName="dummy_test")
        subtest_test.run(result=result)

        events = result.events
        self.assertEqual(len(events), 5)
        self.assertIs(result.wasSuccessful(), False)

        event = events[1]
        self.assertEqual(event[0], "addSubTest")
        self.assertEqual(
            str(event[2]),
            "dummy_test (test_runner.test_parallel.SampleFailingSubtest.dummy_test) "
            "(index=0)",
        )
        self.assertEqual(repr(event[3][1]), "AssertionError('0 != 1')")

        event = events[2]
        self.assertEqual(repr(event[3][1]), "AssertionError('2 != 1')")

    def test_add_duration(self):
        result = RemoteTestResult()
        result.addDuration(None, 2.3)
        self.assertEqual(result.collectedDurations, [("None", 2.3)])


class DatabaseCloneSlotTests(SimpleTestCase):
    def make_slots(self, *owners):
        slots = multiprocessing.Array(ctypes.c_longlong, len(owners))
        for index, owner in enumerate(owners):
            slots[index] = owner
        return slots

    def test_claims_first_free_slot(self):
        slots = self.make_slots(101, 0, 0)
        self.assertEqual(_claim_database_clone_slot(slots), 2)
        self.assertEqual(slots[1], os.getpid())

    def test_reclaims_slot_owned_by_own_pid(self):
        # The OS may reuse the pid of an exited worker whose slot was not
        # released yet.
        slots = self.make_slots(101, os.getpid(), 0)
        self.assertEqual(_claim_database_clone_slot(slots), 2)

    def test_prefers_own_slot_over_earlier_free_slot(self):
        # A pid already owning a slot must reclaim it rather than take an
        # earlier free slot, otherwise a pid reused by the OS could hold two
        # slots at once and strand the old one.
        slots = self.make_slots(0, os.getpid())
        self.assertEqual(_claim_database_clone_slot(slots), 2)
        # The earlier free slot is left untouched for another worker.
        self.assertEqual(slots[0], 0)

    def test_times_out_when_no_slot_is_free(self):
        slots = self.make_slots(101, 102)
        msg = "could not acquire a test database clone"
        with self.assertRaisesMessage(RuntimeError, msg):
            _claim_database_clone_slot(slots, timeout=0)

    def test_release_dead_worker_slots(self):
        alive_worker = mock.Mock(pid=103)
        slots = self.make_slots(101, 0, 103)
        with mock.patch.object(
            multiprocessing, "active_children", return_value=[alive_worker]
        ):
            _release_dead_worker_slots(slots)
        self.assertEqual(list(slots), [0, 0, 103])

    def test_released_slot_is_claimed_by_replacement_worker(self):
        dead_worker_pid = 101
        slots = self.make_slots(dead_worker_pid, 102)
        with mock.patch.object(
            multiprocessing, "active_children", return_value=[mock.Mock(pid=102)]
        ):
            _release_dead_worker_slots(slots)
        self.assertEqual(_claim_database_clone_slot(slots), 1)
        self.assertEqual(slots[0], os.getpid())


class ParallelTestSuiteTest(SimpleTestCase):
    @unittest.skipUnless(tblib is not None, "requires tblib to be installed")
    def test_handle_add_error_before_first_test(self):
        dummy_subsuites = []
        pts = ParallelTestSuite(dummy_subsuites, processes=2)
        result = TestResult()
        remote_result = RemoteTestResult()
        test = SampleErrorTest(methodName="dummy_test")
        suite = TestSuite([test])
        suite.run(remote_result)
        for event in remote_result.events:
            pts.handle_event(result, tests=list(suite), event=event)

        self.assertEqual(len(result.errors), 1)
        actual_test, tb_and_details_str = result.errors[0]
        self.assertIsInstance(actual_test, _ErrorHolder)
        self.assertEqual(
            actual_test.id(), "setUpClass (test_runner.test_parallel.SampleErrorTest)"
        )
        self.assertIn("Traceback (most recent call last):", tb_and_details_str)
        self.assertIn("ValueError: woops", tb_and_details_str)

    def test_handle_add_error_during_test(self):
        dummy_subsuites = []
        pts = ParallelTestSuite(dummy_subsuites, processes=2)
        result = TestResult()
        test = TestCase()
        err = _test_error_exc_info()
        event = ("addError", 0, err)
        pts.handle_event(result, tests=[test], event=event)

        self.assertEqual(len(result.errors), 1)
        actual_test, tb_and_details_str = result.errors[0]
        self.assertIsInstance(actual_test, TestCase)
        self.assertEqual(actual_test.id(), "unittest.case.TestCase.runTest")
        self.assertIn("Traceback (most recent call last):", tb_and_details_str)
        self.assertIn("ValueError: woops", tb_and_details_str)

    def test_handle_add_failure(self):
        dummy_subsuites = []
        pts = ParallelTestSuite(dummy_subsuites, processes=2)
        result = TestResult()
        test = TestCase()
        err = _test_error_exc_info()
        event = ("addFailure", 0, err)
        pts.handle_event(result, tests=[test], event=event)

        self.assertEqual(len(result.failures), 1)
        actual_test, tb_and_details_str = result.failures[0]
        self.assertIsInstance(actual_test, TestCase)
        self.assertEqual(actual_test.id(), "unittest.case.TestCase.runTest")
        self.assertIn("Traceback (most recent call last):", tb_and_details_str)
        self.assertIn("ValueError: woops", tb_and_details_str)

    def test_handle_add_success(self):
        dummy_subsuites = []
        pts = ParallelTestSuite(dummy_subsuites, processes=2)
        result = TestResult()
        test = TestCase()
        event = ("addSuccess", 0)
        pts.handle_event(result, tests=[test], event=event)

        self.assertEqual(len(result.errors), 0)
        self.assertEqual(len(result.failures), 0)

    def test_handle_add_skip_setupclass(self):
        dummy_subsuites = []
        pts = ParallelTestSuite(dummy_subsuites, processes=2)
        result = TestResult()
        remote_result = RemoteTestResult()
        tests = [
            SampleSetUpClassSkipTest(methodName="dummy_test_1"),
            SampleSetUpClassSkipTest(methodName="dummy_test_2"),
        ]
        TestSuite(tests).run(remote_result)
        for event in remote_result.events:
            pts.handle_event(result, tests=tests, event=event)

        self.assertEqual(len(result.skipped), 1)
        skipped_test, reason = result.skipped[0]
        self.assertIsInstance(skipped_test, _ErrorHolder)
        self.assertEqual(
            skipped_test.id(),
            f"setUpClass ({SampleSetUpClassSkipTest.__module__}."
            "SampleSetUpClassSkipTest)",
        )
        self.assertEqual(reason, "Skipped in setUpClass().")
        self.assertEqual(result.testsRun, 0)
        self.assertIs(result.wasSuccessful(), True)

    def test_handle_add_skip_teardownclass(self):
        dummy_subsuites = []
        pts = ParallelTestSuite(dummy_subsuites, processes=2)
        result = TestResult()
        remote_result = RemoteTestResult()
        tests = [SampleTearDownClassSkipTest(methodName="dummy_test")]
        TestSuite(tests).run(remote_result)
        for event in remote_result.events:
            pts.handle_event(result, tests=tests, event=event)

        self.assertEqual(len(result.skipped), 2)
        self.assertEqual(result.skipped[0], (tests[0], "Skipped test method."))
        skipped_test, reason = result.skipped[1]
        self.assertIsInstance(skipped_test, _ErrorHolder)
        self.assertEqual(
            skipped_test.id(),
            f"tearDownClass ({SampleTearDownClassSkipTest.__module__}."
            "SampleTearDownClassSkipTest)",
        )
        self.assertEqual(reason, "Skipped in tearDownClass().")
        self.assertEqual(result.testsRun, 1)
        self.assertIs(result.wasSuccessful(), True)

    @unittest.skipUnless(tblib is not None, "requires tblib to be installed")
    def test_buffer_mode_reports_setupclass_failure(self):
        test = SampleErrorTest("dummy_test")
        remote_result = RemoteTestResult()
        suite = TestSuite([test])
        suite.run(remote_result)

        pts = ParallelTestSuite([suite], processes=2, buffer=True)
        pts.serialized_aliases = set()
        test_result = TestResult()
        test_result.buffer = True

        with unittest.mock.patch("multiprocessing.Pool") as mock_pool:

            def fake_next(*args, **kwargs):
                test_result.shouldStop = True
                return (0, remote_result.events)

            mock_imap = mock_pool.return_value.__enter__.return_value.imap_unordered
            mock_imap.return_value = unittest.mock.Mock(next=fake_next)
            pts.run(test_result)

        self.assertIn("ValueError: woops", test_result.errors[0][1])
