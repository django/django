import asyncio
from contextlib import aclosing, suppress
from unittest import SkipTest
from unittest.mock import MagicMock, create_autospec, patch

from django.db import IntegrityError, connections, transaction
from django.db.models import F
from django.db.models.sql.compiler import SQLCompiler
from django.db.transaction import _async_transaction
from django.test import TransactionTestCase, override_settings

from .models import SimpleModel


class NativeOracleContractTests(TransactionTestCase):
    available_apps = ["async"]

    def setUp(self):
        try:
            import oracledb
        except ImportError:
            raise SkipTest("requires python-oracledb")
        from django.db.backends.oracle.base import DatabaseWrapper

        self.driver = oracledb
        self.enterContext(patch.object(oracledb, "is_thin_mode", return_value=True))
        self.original = connections["default"]
        self.wrapper = DatabaseWrapper(
            {
                **self.original.settings_dict,
                "NAME": "oracle.invalid/FREEPDB1",
                "HOST": "",
                "PORT": "",
                "OPTIONS": {"experimental_async": True},
                "AUTOCOMMIT": True,
                "CONN_MAX_AGE": 0,
            },
            "default",
        )
        self.enterContext(
            patch.object(
                self.wrapper, "cursor", side_effect=AssertionError("sync Oracle cursor")
            )
        )
        self.connection = create_autospec(oracledb.AsyncConnection, instance=True)
        self.connection.version = "23.9.0.0.0"
        self.connection.__aenter__.return_value = self.connection
        self.cursor = create_autospec(oracledb.AsyncCursor, instance=True)
        self.cursor.connection = self.connection
        self.cursor.__aenter__.return_value = self.cursor
        self.cursor.rowcount = 2
        self.connection.cursor.return_value = self.cursor

    async def test_public_reads_and_stream_close(self):
        connections["default"] = self.wrapper
        try:
            with patch.object(
                self.driver, "connect_async", return_value=self.connection
            ) as connect:
                self.cursor.fetchone.return_value = (1,)
                self.assertTrue(await SimpleModel.objects.filter(field=3).aexists())
                sql, params = self.cursor.execute.call_args.args
                self.assertIn(":arg", sql)
                self.assertIn(3, params.values())
                self.assertTrue(
                    await SimpleModel.objects.filter(field=3, pk__gt=3).aexists()
                )
                sql, params = self.cursor.execute.call_args.args
                (bind_name,) = [name for name, value in params.items() if value == 3]
                self.assertEqual(sql.count(f":{bind_name}"), 2)
                self.cursor.fetchmany.return_value = [(17,)]
                async with aclosing(
                    SimpleModel.objects.values_list("field", flat=True).aiterator(
                        chunk_size=1
                    )
                ) as rows:
                    self.assertEqual(await anext(rows), 17)
                self.cursor.fetchmany.assert_awaited_once_with(1)
                self.assertEqual(connect.call_count, 3)
                self.assertNotIn("experimental_async", connect.call_args.kwargs)
                self.assertEqual(self.connection.__aexit__.await_count, 3)
        finally:
            connections["default"] = self.original

    async def test_public_raw_named_bind_and_lob_fetch(self):
        connections["default"] = self.wrapper
        try:
            with patch.object(
                self.driver, "connect_async", return_value=self.connection
            ):
                lob = create_autospec(self.driver.AsyncLOB, instance=True)
                lob.read.return_value = "long text"
                data = "a" * 4001
                self.connection.createlob.return_value = lob
                self.cursor.description = [
                    MagicMock(name="column"),
                    MagicMock(name="column"),
                ]
                self.cursor.description[0].name = "ID"
                self.cursor.description[1].name = "EXTRA"
                self.cursor.fetchall.return_value = [(1, lob)]
                rows = [
                    row
                    async for row in SimpleModel.objects.raw(
                        "SELECT %(ident)s AS ID, %(data)s AS EXTRA FROM DUAL",
                        {"ident": 1, "data": data},
                    )
                ]
                self.assertEqual((rows[0].pk, rows[0].extra), (1, "long text"))
                self.cursor.execute.assert_awaited_with(
                    "SELECT :ident AS ID, :data AS EXTRA FROM DUAL",
                    {"ident": 1, "data": lob},
                )
                self.connection.createlob.assert_awaited_once_with(
                    self.driver.DB_TYPE_CLOB, data
                )
                lob.read.assert_awaited_once()
        finally:
            connections["default"] = self.original

    @override_settings(DEBUG=True)
    async def test_public_writes_and_nested_atomic(self):
        connections["default"] = self.wrapper
        try:
            with patch.object(
                self.driver, "connect_async", return_value=self.connection
            ) as connect:
                variable = self.cursor.var.return_value
                variable.getvalue.return_value = [41]
                async with transaction.atomic():
                    self.assertIs(self.connection.autocommit, False)
                    obj = await SimpleModel.objects.acreate(field=3)
                    self.assertEqual(obj.pk, 41)
                    sql, params = self.cursor.execute.call_args.args
                    self.assertIn("RETURNING", sql)
                    self.assertIs(list(params.values())[-1], variable)
                    variable.getvalue.return_value = [7]
                    obj.field = F("field") + 4
                    await obj.asave(update_fields=["field"])
                    self.assertEqual(obj.field, 7)
                    sql, params = self.cursor.execute.call_args.args
                    self.assertIn("RETURNING", sql)
                    self.assertIs(list(params.values())[-1], variable)
                    with self.assertRaises(ValueError):
                        async with transaction.atomic():
                            count = await SimpleModel.objects.aupdate(field=4)
                            self.assertEqual(count, 2)
                            raise ValueError
                    async with transaction.atomic():
                        await SimpleModel.objects.aupdate(field=5)
                statements = [
                    call.args[0] for call in self.cursor.execute.await_args_list
                ]
                self.assertIn("ROLLBACK TO SAVEPOINT django_async_1", statements)
                self.assertFalse(any(sql.startswith("RELEASE") for sql in statements))
                self.assertTrue(
                    any("RETURNING" in query["sql"] for query in self.wrapper.queries)
                )
                self.connection.commit.assert_awaited_once()
                connect.assert_called_once()
                self.connection.__aexit__.assert_awaited_once()
        finally:
            connections["default"] = self.original

    async def test_cancelled_query_rolls_back_and_closes(self):
        async def execute(sql, params=None):
            if sql.startswith("SELECT") and "ASYNC_SIMPLEMODEL" in sql:
                executing.set()
                await asyncio.Future()

        async def query():
            connections["default"] = self.wrapper
            async with transaction.atomic():
                await SimpleModel.objects.aexists()

        executing = asyncio.Event()
        self.cursor.execute.side_effect = execute
        with patch.object(self.driver, "connect_async", return_value=self.connection):
            task = asyncio.create_task(query())
            try:
                await asyncio.wait_for(executing.wait(), timeout=5)
            finally:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
        self.connection.rollback.assert_awaited_once()
        self.connection.commit.assert_not_awaited()
        self.connection.__aexit__.assert_awaited_once()

    async def test_deferred_integrity_error_translation(self):
        connections["default"] = self.wrapper
        try:
            error = self.driver.DatabaseError(
                MagicMock(code=2091, message="ORA-02291: integrity constraint")
            )
            self.connection.commit.side_effect = error
            with (
                patch.object(
                    self.driver, "connect_async", return_value=self.connection
                ),
                self.assertRaises(IntegrityError),
            ):
                async with transaction.atomic():
                    pass
            self.connection.__aexit__.assert_awaited_once()
        finally:
            connections["default"] = self.original

    async def test_fallback(self):
        connections["default"] = self.wrapper
        options = self.wrapper.settings_dict["OPTIONS"]
        try:
            with (
                patch.object(self.driver, "connect_async") as connect,
                patch.object(SQLCompiler, "has_results", return_value=True) as exists,
            ):
                for changes, thin in [
                    ({"experimental_async": False}, True),
                    ({}, False),
                    ({"pool": True}, True),
                ]:
                    with (
                        self.subTest(changes=changes, thin=thin),
                        patch.dict(options, changes),
                        patch.object(self.driver, "is_thin_mode", return_value=thin),
                    ):
                        self.assertTrue(await SimpleModel.objects.aexists())
                        with patch.object(
                            transaction, "_start_thread_transaction"
                        ) as start:
                            await transaction.atomic().__aenter__()
                        start.assert_awaited_once()
                self.assertEqual(exists.call_count, 3)
                connect.assert_not_called()
        finally:
            connections["default"] = self.original


class NativeOracleLiveTests(TransactionTestCase):
    available_apps = ["async"]

    def setUp(self):
        wrapper = connections["default"]
        if wrapper.vendor != "oracle" or not wrapper._supports_async_queries():
            self.skipTest(
                "requires an eligible Oracle Thin alias with experimental_async"
            )
        wrapper.close()
        self.enterContext(
            patch.object(
                type(wrapper),
                "cursor",
                side_effect=AssertionError("sync Oracle cursor"),
            )
        )

    async def test_public_reads_writes_and_transaction_visibility(self):
        async def read_fields():
            rows = SimpleModel.objects.order_by("pk").values_list("field", flat=True)
            return [field async for field in rows]

        async with transaction.atomic():
            obj = await SimpleModel.objects.acreate(field=7)
            self.assertIsNotNone(obj.pk)
            self.assertTrue(await SimpleModel.objects.filter(pk=obj.pk).aexists())
            self.assertEqual(await asyncio.create_task(read_fields()), [])
            with self.assertRaisesMessage(ValueError, "rollback"):
                async with transaction.atomic():
                    self.assertEqual(
                        await SimpleModel.objects.filter(pk=obj.pk).aupdate(field=23),
                        1,
                    )
                    raise ValueError("rollback")
            self.assertEqual((await SimpleModel.objects.aget(pk=obj.pk)).field, 7)
        self.assertEqual(await asyncio.create_task(read_fields()), [7])

        await SimpleModel.objects.acreate(field=11)
        rows = SimpleModel.objects.order_by("pk").values_list("field", flat=True)
        async with aclosing(rows.aiterator(chunk_size=1)) as stream:
            self.assertEqual(await anext(stream), 7)
        self.assertIsNone(rows._result_cache)
        self.assertEqual(
            [field async for field in rows.aiterator(chunk_size=1)], [7, 11]
        )

        with self.assertRaisesMessage(ValueError, "rollback"):
            async with transaction.atomic():
                await SimpleModel.objects.all().aupdate(field=31)
                raise ValueError("rollback")
        self.assertEqual(await asyncio.create_task(read_fields()), [7, 11])

    async def test_cancel_outstanding_lock_wait(self):
        blocker = await SimpleModel.objects.acreate(field=1)
        locked_by_waiter = await SimpleModel.objects.acreate(field=2)
        ready = asyncio.Event()
        waiter_connection = None

        async def wait_for_lock():
            nonlocal waiter_connection
            async with transaction.atomic():
                waiter_connection = _async_transaction("default").connection
                await SimpleModel.objects.filter(pk=locked_by_waiter.pk).aupdate(
                    field=3
                )
                # Bound the server-side wait even if it ignores the driver's break.
                wrapper = connections["default"]
                table = wrapper.ops.quote_name(SimpleModel._meta.db_table)
                async with wrapper._async_cursor() as cursor:
                    ready.set()
                    await cursor.execute(
                        f'SELECT "ID" FROM {table} WHERE "ID" = %s FOR UPDATE WAIT 10',
                        [blocker.pk],
                    )

        waiter = None
        try:
            async with asyncio.timeout(20):
                async with transaction.atomic():
                    await SimpleModel.objects.select_for_update().aget(pk=blocker.pk)
                    waiter = asyncio.create_task(wait_for_lock())
                    await ready.wait()
                    done, _ = await asyncio.wait({waiter}, timeout=0.25)
                    if done:
                        waiter.result()
                        self.fail("The competing row lock should block the query.")

                    waiter.cancel()
                    done, _ = await asyncio.wait({waiter}, timeout=5)
                    self.assertIn(
                        waiter, done, "Oracle did not interrupt the lock wait."
                    )
                    with self.assertRaises(asyncio.CancelledError):
                        await waiter

                    driver = connections["default"].Database
                    with self.assertRaises(driver.InterfaceError):
                        await waiter_connection.ping()
                    obj = await SimpleModel.objects.select_for_update(nowait=True).aget(
                        pk=locked_by_waiter.pk
                    )
                    self.assertEqual(obj.field, 2)
        finally:
            if waiter is not None and not waiter.done():
                waiter.cancel()
                with suppress(asyncio.CancelledError):
                    await waiter

        self.assertEqual(
            await SimpleModel.objects.filter(pk=blocker.pk).aupdate(field=4), 1
        )
