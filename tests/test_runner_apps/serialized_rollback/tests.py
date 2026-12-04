import unittest

from django.test import (
    LiveServerTestCase,
    SimpleTestCase,
    TestCase,
    TransactionTestCase,
)


# Test case class names are alphabetically ordered in the opposite order to
# the expected execution order, so that tests rely on reordering by the test
# runner rather than on the discovery order.
class AUnittestTestCase(unittest.TestCase):
    def test_sample(self):
        pass


class BSimpleTestCase(SimpleTestCase):
    def test_sample(self):
        pass


class CTransactionTestCase(TransactionTestCase):
    def test_sample(self):
        pass


class DLiveServerTestCase(LiveServerTestCase):
    serialized_rollback = True

    def test_sample(self):
        pass


class ESerializedRollbackTransactionTestCase(TransactionTestCase):
    serialized_rollback = True

    def test_sample(self):
        pass


class FTestCase(TestCase):
    def test_sample(self):
        pass


class GSerializedRollbackTestCase(TestCase):
    serialized_rollback = True

    def test_sample(self):
        pass
