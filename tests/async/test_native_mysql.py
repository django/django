import asyncio
import datetime
from contextlib import aclosing
from unittest import mock, skipUnless

from django.db import IntegrityError, connection, connections, transaction
from django.test import TransactionTestCase

from .models import GeneratedModel, SimpleModel


@skipUnless(connection.vendor == "mysql", "MySQL or MariaDB is required.")
class NativeMySQLTests(TransactionTestCase):
    available_apps = ["async"]

    def setUp(self):
        if connection.settings_dict["OPTIONS"].get("experimental_async") is not True:
            self.skipTest("Native MySQL must be enabled.")
        self.mariadb = connection.mysql_is_mariadb
        connections.close_all()
        self.enterContext(
            mock.patch.object(
                type(connections["default"]),
                "cursor",
                side_effect=AssertionError("Synchronous cursor used"),
            )
        )

    async def test_session_options(self):
        original = connections["default"]
        wrapper = type(original)(
            {
                **original.settings_dict,
                "OPTIONS": {
                    "experimental_async": True,
                    "init_command": "SET @django_async_test = 42",
                    "isolation_level": "repeatable read",
                    "sql_mode": "NO_BACKSLASH_ESCAPES",
                },
            },
            original.alias,
        )
        self.assertTrue(wrapper._supports_async_queries())
        self.assertNotIn("experimental_async", wrapper.get_connection_params())
        async with wrapper._async_cursor() as cursor:
            variable = "tx_isolation" if self.mariadb else "transaction_isolation"
            await cursor.execute(f"SELECT @django_async_test, @@session.{variable}")
            self.assertEqual(await cursor.fetchone(), (42, "REPEATABLE-READ"))
        self.assertEqual(wrapper.sql_mode, {"NO_BACKSLASH_ESCAPES"})

    def test_worker_configurations(self):
        original = connections["default"]
        for overrides in (
            {"OPTIONS": {}},
            {"OPTIONS": {"experimental_async": True, "ssl": {}}},
            {"OPTIONS": {"experimental_async": True, "pool": True}},
            {"HOST": "localhost"},
            {"HOST": ""},
            {"CONN_MAX_AGE": 10},
            {"AUTOCOMMIT": False},
        ):
            with self.subTest(overrides=overrides):
                wrapper = type(original)({**original.settings_dict, **overrides})
                self.assertFalse(wrapper._supports_async_queries())

    async def test_generated_values_and_matched_rows(self):
        obj = await GeneratedModel.objects.acreate(value=2)
        self.assertIsNotNone(obj.pk)
        if self.mariadb:
            self.assertEqual(obj.doubled, 4)
        self.assertEqual(
            await GeneratedModel.objects.filter(pk=obj.pk).aupdate(value=2), 1
        )
        obj.value = 5
        await obj.asave(update_fields={"value"})
        await obj.arefresh_from_db(fields={"doubled"})
        self.assertEqual(obj.doubled, 10)
        batch = await GeneratedModel.objects.abulk_create(
            [GeneratedModel(value=3), GeneratedModel(value=4)]
        )
        if self.mariadb:
            self.assertEqual([obj.doubled for obj in batch], [6, 8])
            self.assertTrue(all(obj.pk for obj in batch))
        else:
            self.assertTrue(all(obj.pk is None for obj in batch))
        self.assertEqual(await GeneratedModel.objects.acount(), 3)

    async def test_binding_and_conversions(self):
        wrapper = connections["default"]
        async with wrapper._async_cursor() as cursor:
            await cursor.execute("SET SESSION sql_mode = 'NO_BACKSLASH_ESCAPES'")
            value = "quote' backslash\\ 100% 🌎"
            binary = b"\x00\xff\\'"
            await cursor.execute(
                "SELECT %(value)s, %(binary)s, CAST('12:34:56.123456' AS TIME(6)), "
                "CAST('12.30' AS DECIMAL(5,2)), @@autocommit",
                {"value": value, "binary": binary},
            )
            row = await cursor.fetchone()
            self.assertEqual(
                row[:3], (value, binary, datetime.time(12, 34, 56, 123456))
            )
            self.assertEqual(str(row[3]), "12.30")
            self.assertEqual(row[4], 1)
            variable = "tx_isolation" if self.mariadb else "transaction_isolation"
            await cursor.execute(f"SELECT @@session.{variable}")
            self.assertEqual(await cursor.fetchone(), ("READ-COMMITTED",))

    async def test_raw_named_bindings(self):
        obj = await SimpleModel.objects.acreate(field=10)
        queryset = SimpleModel.objects.raw(
            "SELECT * FROM async_simplemodel WHERE field = %(value)s",
            {"value": 10},
        )
        self.assertEqual([row async for row in queryset], [obj])

    async def test_stream_and_savepoints(self):
        await SimpleModel.objects.abulk_create([SimpleModel(field=i) for i in range(3)])
        rows = SimpleModel.objects.order_by("field").values_list("field", flat=True)
        async with aclosing(rows.aiterator(chunk_size=1)) as stream:
            self.assertEqual(await anext(stream), 0)
            self.assertEqual(await rows.acount(), 3)
        async with transaction.atomic():
            # Exercise a savepoint before any transactional DML.
            with self.assertRaises(IntegrityError):
                async with transaction.atomic():
                    obj = await SimpleModel.objects.acreate(field=4)
                    await SimpleModel.objects.acreate(pk=obj.pk, field=5)
            self.assertFalse(await rows.filter(field=4).aexists())
            async with aclosing(rows.aiterator(chunk_size=1)) as stream:
                self.assertEqual(await anext(stream), 0)
                await SimpleModel.objects.acreate(field=6)
                self.assertFalse(
                    await asyncio.create_task(rows.filter(field=6).aexists())
                )
                self.assertEqual(await anext(stream), 1)
        self.assertTrue(await rows.filter(field=6).aexists())

    async def test_cancel_inflight_query_rolls_back(self):
        running = asyncio.Event()

        async def write():
            async with transaction.atomic():
                await SimpleModel.objects.acreate(field=1)
                async with connections["default"]._async_cursor() as cursor:
                    running.set()
                    await cursor.execute("SELECT SLEEP(10)")

        task = asyncio.create_task(write())
        await running.wait()
        self.assertFalse(task.done())
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=2)
        self.assertFalse(await SimpleModel.objects.aexists())
