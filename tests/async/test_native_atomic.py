import asyncio
from contextlib import aclosing
from unittest import mock, skipUnless

from asgiref.sync import sync_to_async

from django.db import (
    IntegrityError,
    OperationalError,
    connection,
    connections,
    transaction,
)
from django.db.models import QuerySet
from django.db.models.signals import m2m_changed, post_save
from django.db.models.sql.compiler import SQLInsertCompiler
from django.db.transaction import TransactionManagementError
from django.test import TransactionTestCase

from .models import (
    ExtensionModel,
    ExtensionRelation,
    GeneratedModel,
    InheritedModel,
    ManyToManyModel,
    RelatedModel,
    SimpleModel,
)


@skipUnless(connection.vendor == "postgresql", "PostgreSQL is required.")
class NativeAtomicTests(TransactionTestCase):
    available_apps = ["async"]
    databases = {"default", "other"}

    def setUp(self):
        if not hasattr(connection.Database, "AsyncConnection"):
            self.skipTest("psycopg 3 is required.")
        connections.close_all()

    async def insert(self, value, using="default"):
        # Exercise transaction control before native ORM writes are available.
        async with connections[using]._async_cursor() as cursor:
            await cursor.execute(
                "INSERT INTO async_simplemodel (field, created) VALUES (%s, NOW())",
                [value],
            )

    async def test_visibility_aliases_and_independent_task(self):
        default = SimpleModel.objects.all()
        other = SimpleModel.objects.using("other")
        async with transaction.atomic():
            await self.insert(1)
            self.assertTrue(await default.aexists())

            async def independent():
                async with transaction.atomic(durable=True):
                    self.assertFalse(await default.aexists())
                    await self.insert(2)
                    self.assertTrue(await default.filter(field=2).aexists())

            await asyncio.create_task(independent())
            async with transaction.atomic(using="other", durable=True):
                await self.insert(3, "other")
                self.assertTrue(await other.filter(field=3).aexists())
                self.assertTrue(await default.filter(field=1).aexists())
        self.assertEqual(
            [
                value
                async for value in default.order_by("field").values_list(
                    "field", flat=True
                )
            ],
            [1, 2],
        )
        self.assertTrue(await other.filter(field=3).aexists())

    async def test_savepoint_rollback_broken_state_and_callbacks(self):
        callbacks = []
        async with transaction.atomic():
            transaction.on_commit(
                lambda: callbacks.append(SimpleModel.objects.get().field)
            )
            await self.insert(1)
            async with transaction.atomic():
                transaction.on_commit(lambda: callbacks.append(2))
                await self.insert(2)
                with self.assertRaises(OperationalError):
                    async with connections["default"]._async_cursor() as cursor:
                        await cursor.execute(
                            "DO $$ BEGIN RAISE EXCEPTION "
                            "USING ERRCODE = '55P03'; END $$"
                        )
                self.assertTrue(transaction.get_rollback())
                with self.assertRaises(TransactionManagementError):
                    await SimpleModel.objects.aexists()
            self.assertFalse(transaction.get_rollback())
            self.assertFalse(await SimpleModel.objects.filter(field=2).aexists())
            with self.assertRaises(RuntimeError):
                async with transaction.atomic(durable=True):
                    pass
            async with transaction.atomic():
                transaction.on_commit(lambda: callbacks.append(3))
            self.assertEqual(callbacks, [])
        self.assertEqual(callbacks, [1, 3])

    async def test_savepoint_false_marks_outer_for_rollback(self):
        async with transaction.atomic():
            await self.insert(1)
            async with transaction.atomic(savepoint=False):
                transaction.set_rollback(True)
            self.assertTrue(transaction.get_rollback())
        self.assertFalse(await SimpleModel.objects.aexists())

    async def test_cancellation_rolls_back_and_releases_lock(self):
        await SimpleModel.objects.acreate(field=1)
        ready = asyncio.Event()

        async def worker():
            async with transaction.atomic():
                await SimpleModel.objects.acreate(field=2)
                await SimpleModel.objects.filter(field=2).aupdate(field=3)
                qs = SimpleModel.objects.filter(field=1).select_for_update()
                async with aclosing(qs.aiterator(chunk_size=1)) as rows:
                    self.assertEqual((await anext(rows)).field, 1)
                ready.set()
                await asyncio.Future()

        task = asyncio.create_task(worker())
        try:
            await asyncio.wait_for(ready.wait(), timeout=5)
            with self.assertRaises(OperationalError):
                async with transaction.atomic():
                    await SimpleModel.objects.select_for_update(nowait=True).aget(
                        field=1
                    )
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertFalse(await SimpleModel.objects.filter(field__in=[2, 3]).aexists())
        async with transaction.atomic():
            self.assertEqual(
                (
                    await SimpleModel.objects.select_for_update(nowait=True).aget(
                        field=1
                    )
                ).field,
                1,
            )

    async def test_sync_fallback_cannot_write(self):
        await SimpleModel.objects.acreate(field=0)
        async with transaction.atomic():

            def extension():
                with connections["default"].cursor() as cursor:
                    cursor.execute("DELETE FROM async_simplemodel")

            with self.assertRaises(TransactionManagementError):
                await sync_to_async(extension)()
            self.assertTrue(await SimpleModel.objects.filter(field=0).aexists())
        self.assertEqual(await SimpleModel.objects.acount(), 1)

    async def test_native_writes_rollback_after_failure(self):
        qs = SimpleModel.objects.all()
        with mock.patch(
            "django.db.backends.postgresql.base.DatabaseWrapper.cursor",
            side_effect=AssertionError("synchronous cursor used"),
        ):
            with self.assertRaisesMessage(RuntimeError, "rollback"):
                async with transaction.atomic():
                    obj = await qs.acreate(field=1)
                    obj.field = 2
                    await obj.asave(update_fields={"field"})
                    await obj.arefresh_from_db()
                    self.assertEqual(obj.field, 2)
                    objs = await qs.abulk_create(
                        [SimpleModel(field=3), SimpleModel(field=4)], batch_size=1
                    )
                    objs[0].field = 5
                    self.assertEqual(await qs.abulk_update(objs[:1], ["field"]), 1)
                    obj, created = await qs.aget_or_create(field=6)
                    self.assertTrue(created)
                    obj, created = await qs.aupdate_or_create(
                        pk=obj.pk, defaults={"field": 7}
                    )
                    self.assertFalse(created)
                    self.assertEqual(await qs.acount(), 4)
                    self.assertEqual(await asyncio.create_task(qs.acount()), 0)
                    raise RuntimeError("rollback")
            self.assertEqual(await qs.acount(), 0)

    async def test_native_database_failure_rolls_back_prior_writes(self):
        queryset = SimpleModel.objects.all()
        with mock.patch(
            "django.db.backends.postgresql.base.DatabaseWrapper.cursor",
            side_effect=AssertionError("synchronous cursor used"),
        ):
            with self.assertRaises(IntegrityError):
                async with transaction.atomic():
                    await queryset.acreate(pk=123, field=1)
                    await queryset.acreate(pk=124, field=2)
                    await queryset.acreate(pk=123, field=3)
            self.assertEqual(await asyncio.create_task(queryset.acount()), 0)

    async def test_native_related_mutations_and_cascade(self):
        with mock.patch(
            "django.db.backends.postgresql.base.DatabaseWrapper.cursor",
            side_effect=AssertionError("synchronous cursor used"),
        ):
            async with transaction.atomic():
                obj = await SimpleModel.objects.acreate(field=1)
                child = await obj.relatedmodel_set.acreate()
                await obj.relatedmodel_set.aremove(child)
                await obj.relatedmodel_set.aadd(child)
                await obj.relatedmodel_set.aset([child], bulk=False, clear=True)
                group = await ManyToManyModel.objects.acreate()
                another = await group.simples.acreate(field=2)
                await group.simples.aset([obj, another])
                await group.simples.aremove(another)
                await group.simples.aclear()
                await group.simples.aadd(obj)
                count, by_model = await obj.adelete()
                self.assertEqual(count, 3)
                self.assertEqual(by_model[RelatedModel._meta.label], 1)
                self.assertIsNone(obj.pk)
                self.assertFalse(await group.simples.aexists())
                self.assertFalse(await RelatedModel.objects.aexists())

    async def test_sync_save_signal_uses_one_transaction(self):
        def receiver(sender, instance, using, **kwargs):
            RelatedModel.objects.using(using).create(simple=instance)
            raise RuntimeError("extension failure")

        post_save.connect(receiver, sender=SimpleModel)
        try:
            with self.assertRaisesMessage(RuntimeError, "extension failure"):
                await SimpleModel.objects.aupdate_or_create(field=1)
            self.assertFalse(await asyncio.create_task(SimpleModel.objects.aexists()))
            self.assertFalse(await asyncio.create_task(RelatedModel.objects.aexists()))
            async with transaction.atomic():
                with self.assertRaises(TransactionManagementError):
                    await SimpleModel.objects.acreate(field=2)
                self.assertFalse(await SimpleModel.objects.aexists())
        finally:
            post_save.disconnect(receiver, sender=SimpleModel)

    async def test_native_inheritance_generated_values_and_conflicts(self):
        with mock.patch(
            "django.db.backends.postgresql.base.DatabaseWrapper.cursor",
            side_effect=AssertionError("synchronous cursor used"),
        ):
            obj = await InheritedModel.objects.acreate(field=1, extra=2)
            self.assertEqual(
                await InheritedModel.objects.filter(pk=obj.pk).aupdate(
                    field=3, extra=4
                ),
                1,
            )
            await obj.arefresh_from_db()
            self.assertEqual((obj.field, obj.extra), (3, 4))
            deferred = await InheritedModel.objects.only("extra").aget(pk=obj.pk)
            await deferred.asave(update_fields={"field"})
            self.assertEqual(deferred.field, 3)
            obj.field = 5
            await obj.asave(update_fields={"field"})
            self.assertEqual((await SimpleModel.objects.aget(pk=obj.pk)).field, 5)
            self.assertEqual((await obj.adelete())[0], 2)
            obj = await GeneratedModel.objects.acreate(value=2)
            self.assertEqual(obj.doubled, 4)
            obj.value = 3
            await obj.asave(update_fields={"value"})
            self.assertEqual(obj.doubled, 6)
            replacement = GeneratedModel(pk=obj.pk, value=4)
            await GeneratedModel.objects.abulk_create(
                [replacement],
                update_conflicts=True,
                update_fields=["value"],
                unique_fields=["pk"],
            )
            self.assertEqual(replacement.doubled, 8)
            ignored = GeneratedModel(pk=obj.pk, value=5)
            await GeneratedModel.objects.abulk_create([ignored], ignore_conflicts=True)
            self.assertEqual((await GeneratedModel.objects.aget(pk=obj.pk)).value, 4)

    async def test_native_get_or_create_recovers_from_concurrent_insert(self):
        inserting = asyncio.Event()
        insert = SQLInsertCompiler._async_insert

        async def observe_insert(compiler, returning_fields):
            if compiler.query.objs[0].field == 2:
                inserting.set()
            return await insert(compiler, returning_fields)

        with (
            mock.patch(
                "django.db.backends.postgresql.base.DatabaseWrapper.cursor",
                side_effect=AssertionError("synchronous cursor used"),
            ),
            mock.patch.object(SQLInsertCompiler, "_async_insert", observe_insert),
        ):
            async with transaction.atomic():
                await SimpleModel.objects.acreate(pk=123, field=1)
                worker = asyncio.create_task(
                    SimpleModel.objects.aget_or_create(pk=123, defaults={"field": 2})
                )
                await asyncio.wait_for(inserting.wait(), timeout=5)
            obj, created = await worker
            self.assertFalse(created)
            self.assertEqual(obj.field, 1)

    async def test_sync_m2m_receiver_rolls_back_join_and_receiver_writes(self):
        group = await ManyToManyModel.objects.acreate()
        target = await SimpleModel.objects.acreate(field=1)

        def receiver(sender, action, using, **kwargs):
            if action == "post_add":
                SimpleModel.objects.using(using).create(field=2)
                raise RuntimeError("extension failure")

        through = ManyToManyModel.simples.through
        m2m_changed.connect(receiver, sender=through)
        try:
            with self.assertRaisesMessage(RuntimeError, "extension failure"):
                await group.simples.aadd(target)
            self.assertFalse(await asyncio.create_task(group.simples.aexists()))
            self.assertFalse(
                await asyncio.create_task(SimpleModel.objects.filter(field=2).aexists())
            )
            async with transaction.atomic():
                with self.assertRaises(TransactionManagementError):
                    await group.simples.aadd(target)
                self.assertFalse(await group.simples.aexists())
        finally:
            m2m_changed.disconnect(receiver, sender=through)

    async def test_sync_model_field_queryset_and_delete_extensions(self):
        class CustomQuerySet(QuerySet):
            def update(self, **kwargs):
                return super().update(field=kwargs["field"] + 10)

        obj = await ExtensionModel.objects.acreate(field=1)
        await obj.arefresh_from_db()
        self.assertEqual(obj.field, 12)
        await ExtensionRelation.objects.acreate(target=obj)
        queryset = CustomQuerySet(model=SimpleModel)
        simple = await queryset.acreate(field=1)
        self.assertEqual(await queryset.filter(pk=simple.pk).aupdate(field=2), 1)
        await simple.arefresh_from_db()
        self.assertEqual(simple.field, 12)
        async with transaction.atomic():
            with self.assertRaises(TransactionManagementError):
                await obj.adelete()
            with self.assertRaises(TransactionManagementError):
                await queryset.aupdate(field=3)
            self.assertTrue(await ExtensionRelation.objects.aexists())
        self.assertEqual((await obj.adelete())[0], 2)
