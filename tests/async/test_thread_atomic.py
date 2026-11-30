import asyncio
from contextlib import aclosing
from threading import Event
from unittest import SkipTest

from asgiref.sync import async_to_sync, sync_to_async

from django.db import connection, connections, transaction
from django.db.models.signals import post_save
from django.test import TestCase, TransactionTestCase

from .models import RelatedModel, SimpleModel


class ThreadAtomicTests(TransactionTestCase):
    available_apps = ["async"]
    databases = {"default", "other"}

    def setUp(self):
        if connection._supports_async_queries():
            raise SkipTest("Requires a thread-backed connection.")

    async def test_commit_rollback_and_streaming(self):
        qs = SimpleModel.objects.order_by("field")
        callbacks = []
        async with transaction.atomic():
            row = await qs.acreate(field=1)
            transaction.on_commit(lambda: callbacks.append(qs.get().field))
            async with transaction.atomic():
                await qs.acreate(field=2)
                transaction.on_commit(lambda: callbacks.append(2))
                transaction.set_rollback(True)
                self.assertTrue(transaction.get_rollback())
            self.assertFalse(transaction.get_rollback())
            row.field = 3
            await row.asave(update_fields={"field"})
            await row.arefresh_from_db()
            self.assertEqual(row.field, 3)
            self.assertEqual([obj.field async for obj in qs], [3])
            async with aclosing(qs.aiterator(chunk_size=1)) as rows:
                self.assertEqual([obj.field async for obj in rows], [3])
            self.assertEqual(callbacks, [])
        self.assertEqual(callbacks, [3])
        self.assertEqual(await asyncio.create_task(qs.acount()), 1)

    async def test_independent_tasks_and_aliases(self):
        async def independent():
            self.assertFalse(await SimpleModel.objects.aexists())
            async with transaction.atomic(durable=True):
                await SimpleModel.objects.acreate(field=2)

        async with transaction.atomic():
            await asyncio.create_task(independent())
            self.assertTrue(await SimpleModel.objects.filter(field=2).aexists())
            async with transaction.atomic(using="other"):
                await SimpleModel.objects.using("other").acreate(field=3)
                transaction.set_rollback(True, using="other")
            self.assertFalse(await SimpleModel.objects.using("other").aexists())
        self.assertEqual(await SimpleModel.objects.acount(), 1)

    async def test_cancellation_rolls_back_writes_and_closes_stream(self):
        ready = asyncio.Event()
        rows = SimpleModel.objects.all().aiterator(chunk_size=1)

        async def writer():
            async with transaction.atomic():
                await SimpleModel.objects.acreate(field=1)
                await SimpleModel.objects.acreate(field=2)
                await anext(rows)
                ready.set()
                await asyncio.Future()

        task = asyncio.create_task(writer())
        await asyncio.wait_for(ready.wait(), timeout=5)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        with self.assertRaises(transaction.TransactionManagementError):
            await anext(rows)
        self.assertFalse(await SimpleModel.objects.aexists())

    async def test_cancellation_during_worker_call_drains_before_rollback(self):
        loop = asyncio.get_running_loop()
        ready = asyncio.Event()
        release = Event()
        wrappers = []

        def receiver(sender, instance, using, **kwargs):
            wrappers.append(connections[using])
            loop.call_soon_threadsafe(ready.set)
            release.wait(timeout=5)

        async def writer():
            async with transaction.atomic():
                await SimpleModel.objects.acreate(field=1)

        post_save.connect(receiver, sender=SimpleModel)
        task = asyncio.create_task(writer())
        try:
            await asyncio.wait_for(ready.wait(), timeout=5)
            task.cancel()
            await asyncio.sleep(0)
        finally:
            release.set()
            post_save.disconnect(receiver, sender=SimpleModel)
        with self.assertRaises(asyncio.CancelledError):
            await task

        self.assertIsNone(wrappers[0].connection)
        self.assertFalse(await SimpleModel.objects.aexists())

    async def test_synchronous_extensions_share_transaction(self):
        def receiver(sender, instance, using, **kwargs):
            RelatedModel.objects.using(using).create(simple=instance)

        post_save.connect(receiver, sender=SimpleModel)
        try:
            async with transaction.atomic():
                await SimpleModel.objects.acreate(field=1)
                self.assertEqual(await RelatedModel.objects.acount(), 1)
                with self.assertRaises(transaction.TransactionManagementError):
                    await sync_to_async(SimpleModel.objects.create)(field=2)
                transaction.set_rollback(True)
        finally:
            post_save.disconnect(receiver, sender=SimpleModel)
        self.assertFalse(await RelatedModel.objects.aexists())
        self.assertFalse(await SimpleModel.objects.aexists())

    def test_private_sqlite_database_keeps_its_original_connection(self):
        if connection.vendor != "sqlite":
            self.skipTest("Requires SQLite.")
        original = connections["default"]

        async def write():
            async with transaction.atomic():
                self.assertTrue(await SimpleModel.objects.filter(field=1).aexists())
                await SimpleModel.objects.acreate(field=2)
                transaction.set_rollback(True)
            self.assertEqual(await SimpleModel.objects.acount(), 1)

        for name in (":memory:", "file::memory:?cache=private"):
            with self.subTest(name=name):
                private = type(original)(
                    {**original.settings_dict, "NAME": name}, "default"
                )
                connections["default"] = private
                try:
                    with private.schema_editor() as editor:
                        editor.create_model(SimpleModel)
                    SimpleModel.objects.create(field=1)
                    async_to_sync(write)()
                finally:
                    private._close_async_worker_connection()
                    connections["default"] = original


class AmbientAtomicTests(TestCase):
    available_apps = ["async"]

    @classmethod
    def setUpTestData(cls):
        SimpleModel.objects.create(field=1)

    async def test_testcase_connection_and_savepoint(self):
        async with transaction.atomic():
            self.assertEqual(await SimpleModel.objects.acount(), 1)
            await SimpleModel.objects.acreate(field=2)
            async with transaction.atomic():
                await SimpleModel.objects.acreate(field=3)
                transaction.set_rollback(True)
            self.assertEqual(await SimpleModel.objects.acount(), 2)

            async def child():
                await SimpleModel.objects.acreate(field=4)

            with self.assertRaises(transaction.TransactionManagementError):
                await asyncio.create_task(child())
        self.assertEqual(await SimpleModel.objects.acount(), 2)
