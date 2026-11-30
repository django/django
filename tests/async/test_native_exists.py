import asyncio
import json
from contextlib import aclosing
from unittest import skipUnless
from unittest.mock import patch

from django.db import connection, connections
from django.db.models import Prefetch, QuerySet, Sum
from django.db.models.query import ModelIterable
from django.db.models.sql.compiler import SQLCompiler
from django.test import TransactionTestCase

from .models import ManyToManyModel, RelatedModel, SimpleModel


@skipUnless(connection.vendor == "postgresql", "PostgreSQL is required.")
class NativeExistsTests(TransactionTestCase):
    available_apps = ["async"]
    databases = {"default", "other"}

    def setUp(self):
        if not hasattr(connection.Database, "AsyncConnection"):
            self.skipTest("psycopg 3 is required.")
        SimpleModel.objects.using("other").create(field=1)
        self.cached = SimpleModel.objects.using("other").all()
        list(self.cached)
        connections.close_all()

    async def test_cold_connection_and_alias(self):
        database = connections["other"].Database
        opened = []
        statements = []
        fetched = []
        connect = database.AsyncConnection.connect
        execute = database.AsyncClientCursor.execute
        fetchone = database.AsyncClientCursor.fetchone

        async def async_connect(*args, **kwargs):
            conn = await connect(*args, **kwargs)
            opened.append(conn)
            return conn

        async def async_execute(cursor, sql, params=None, **kwargs):
            statements.append(sql)
            return await execute(cursor, sql, params, **kwargs)

        async def async_fetchone(cursor):
            fetched.append(cursor)
            return await fetchone(cursor)

        with (
            patch.object(database, "connect", side_effect=AssertionError),
            patch.object(database.Connection, "cursor", side_effect=AssertionError),
            patch.object(database.AsyncConnection, "connect", async_connect),
            patch.object(database.AsyncClientCursor, "execute", async_execute),
            patch.object(database.AsyncClientCursor, "fetchone", async_fetchone),
        ):
            qs = SimpleModel.objects.using("other")
            self.assertIs(await qs.filter(field=1).aexists(), True)
            self.assertIs(await qs.filter(field=2).aexists(), False)
            self.assertIs(await self.cached.aexists(), True)
            self.assertIs(await qs.none().aexists(), False)
        self.assertEqual(len(opened), 2)
        self.assertTrue(all(conn.closed for conn in opened))
        existence_queries = [sql for sql in statements if "LIMIT 1" in sql]
        self.assertEqual(len(existence_queries), 2)
        self.assertEqual(len(fetched), 2)
        self.assertTrue(all(cursor.closed for cursor in fetched))

    async def test_explain_uses_async_connection(self):
        database = connections["other"].Database
        with (
            patch.object(database, "connect", side_effect=AssertionError),
            patch.object(database.Connection, "cursor", side_effect=AssertionError),
        ):
            result = await SimpleModel.objects.using("other").aexplain(format="json")
        self.assertEqual(
            json.loads(result)[0]["Plan"]["Relation Name"], "async_simplemodel"
        )

    async def test_cancellation_releases_connection(self):
        database = connections["other"].Database
        executing = asyncio.Event()
        opened = []
        connect = database.AsyncConnection.connect
        execute = database.AsyncClientCursor.execute

        async def async_connect(*args, **kwargs):
            conn = await connect(*args, **kwargs)
            opened.append(conn)
            return conn

        async def async_execute(cursor, sql, params=None, **kwargs):
            if "LIMIT 1" in sql:
                executing.set()
            return await execute(cursor, sql, params, **kwargs)

        locker = await database.AsyncConnection.connect(
            **connections["other"].get_connection_params()
            | {"cursor_factory": database.AsyncClientCursor}
        )
        try:
            async with locker.cursor() as cursor:
                await cursor.execute(
                    'LOCK TABLE "async_simplemodel" IN ACCESS EXCLUSIVE MODE'
                )
            with (
                patch.object(database.AsyncConnection, "connect", async_connect),
                patch.object(database.AsyncClientCursor, "execute", async_execute),
            ):
                query = asyncio.create_task(
                    SimpleModel.objects.using("other").aexists()
                )
                try:
                    await asyncio.wait_for(executing.wait(), timeout=5)
                    self.assertIs(
                        await asyncio.wait_for(
                            SimpleModel.objects.using("default").aexists(), timeout=5
                        ),
                        False,
                    )
                    self.assertFalse(query.done())
                finally:
                    query.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await asyncio.wait_for(query, timeout=5)
            self.assertEqual(len(opened), 2)
            self.assertTrue(all(conn.closed for conn in opened))
        finally:
            await locker.close()
        self.assertIs(await SimpleModel.objects.using("other").aexists(), True)


@skipUnless(connection.vendor == "postgresql", "PostgreSQL is required.")
class NativeReadTests(TransactionTestCase):
    available_apps = ["async"]
    databases = {"default", "other"}

    def setUp(self):
        database = connections["other"].Database
        if not hasattr(database, "AsyncConnection"):
            self.skipTest("psycopg 3 is required.")
        for value in (1, 2):
            obj = SimpleModel.objects.using("other").create(field=value)
            RelatedModel.objects.using("other").create(simple=obj)
        parent = ManyToManyModel.objects.using("other").create()
        parent.simples.set(SimpleModel.objects.using("other").all())
        connections.close_all()
        self.database = database
        self.enterContext(patch.object(database, "connect", side_effect=AssertionError))
        self.enterContext(
            patch.object(database.Connection, "cursor", side_effect=AssertionError)
        )

    def tearDown(self):
        # The test runner flushes both databases after tearDown().
        self.doCleanups()

    async def test_evaluation_and_scalar_reads(self):
        qs = SimpleModel.objects.using("other").order_by("field")
        self.assertEqual([obj.field async for obj in qs], [1, 2])
        self.assertIs(list(qs)[0], qs._result_cache[0])
        self.assertEqual(await qs.acount(), 2)
        self.assertEqual(await qs.all().acount(), 2)
        self.assertEqual(await qs.all()[:1].acount(), 1)
        self.assertEqual(await qs.aaggregate(total=Sum("field")), {"total": 3})
        self.assertEqual(
            await qs.none().aaggregate(total=Sum("field")), {"total": None}
        )
        obj = await qs.aget(field=1)
        self.assertTrue(await qs.all().acontains(obj))
        self.assertIs(await qs.afirst(), qs._result_cache[0])
        self.assertEqual(await qs.all().afirst(), obj)
        self.assertEqual((await qs.alast()).field, 2)
        self.assertEqual(await qs.aearliest("field"), obj)
        self.assertEqual((await qs.alatest("field")).field, 2)
        self.assertEqual(await qs.ain_bulk([obj.pk]), {obj.pk: obj})
        self.assertEqual(
            [row async for row in qs.values("field")], [{"field": 1}, {"field": 2}]
        )
        self.assertEqual([row async for row in qs.values_list("field")], [(1,), (2,)])
        self.assertEqual(
            [row.field async for row in qs.values_list("field", named=True)], [1, 2]
        )
        self.assertEqual(
            [row async for row in qs.values_list("field", flat=True)], [1, 2]
        )
        raw = qs.raw(
            'SELECT id, field AS value FROM "async_simplemodel" WHERE field = %s',
            [1],
            translations={"value": "field"},
        )
        self.assertEqual([row.field async for row in raw], [1])
        self.assertEqual(raw.columns, ["id", "field"])
        self.assertIs(list(raw)[0], raw._result_cache[0])
        raw_with_prefetch = raw.prefetch_related("relatedmodel_set")
        [obj] = [row async for row in raw_with_prefetch]
        self.assertIs(obj.relatedmodel_set.all()[0].simple, obj)

    async def test_synchronous_extensions_are_preserved(self):
        class CustomIterable(ModelIterable):
            def __iter__(self):
                yield SimpleModel(field=9)

        class CustomQuerySet(QuerySet):
            def first(self):
                return SimpleModel(field=10)

        qs = CustomQuerySet(SimpleModel, using="other")
        qs._iterable_class = CustomIterable
        self.assertEqual([obj.field async for obj in qs], [9])
        self.assertEqual([obj.field async for obj in qs.aiterator()], [9])
        self.assertEqual((await qs.afirst()).field, 10)

        class CustomCompiler(SQLCompiler):
            def execute_sql(self, *args, **kwargs):
                return (7,)

        with patch(
            "django.db.backends.postgresql.compiler.SQLCompiler", CustomCompiler
        ):
            self.assertEqual(await qs.all().acount(), 7)

    async def test_nested_prefetch(self):
        qs = ManyToManyModel.objects.using("other").prefetch_related(
            "simples__relatedmodel_set"
        )
        parent = await qs.aget()
        self.assertEqual(len(parent.simples.all()), 2)
        for obj in parent.simples.all():
            self.assertIs(obj.relatedmodel_set.all()[0].simple, obj)

        related = (
            await RelatedModel.objects.using("other")
            .prefetch_related("simple")
            .afirst()
        )
        self.assertTrue(RelatedModel.simple.is_cached(related))
        self.assertEqual(related.simple.field, 1)

    async def test_failed_evaluation_does_not_publish_partial_cache(self):
        qs = SimpleModel.objects.using("other").order_by("field")
        fetchmany = self.database.AsyncClientCursor.fetchmany
        cursors = []

        async def interrupt_after_first_row(cursor, size):
            cursors.append(cursor)
            if len(cursors) == 1:
                return await fetchmany(cursor, 1)
            raise asyncio.CancelledError

        with patch.object(
            self.database.AsyncClientCursor, "fetchmany", interrupt_after_first_row
        ):
            with self.assertRaises(asyncio.CancelledError):
                async for obj in qs:
                    self.fail("Iteration yielded an object before caching completed.")
        self.assertIsNone(qs._result_cache)
        self.assertTrue(cursors[0].closed)
        self.assertTrue(cursors[0].connection.closed)
        self.assertEqual([obj.field async for obj in qs], [1, 2])

    async def test_streaming_with_server_side_binding(self):
        qs = SimpleModel.objects.using("other").filter(field=2)
        with patch.dict(
            connections["other"].settings_dict["OPTIONS"], server_side_binding=True
        ):
            self.assertEqual(
                [obj.field async for obj in qs.aiterator(chunk_size=1)], [2]
            )

    async def test_streaming_with_server_side_cursors_disabled(self):
        from django.db.backends.postgresql.base import AsyncServerSideCursor

        qs = SimpleModel.objects.using("other").order_by("field")
        with (
            patch.dict(
                connections["other"].settings_dict, DISABLE_SERVER_SIDE_CURSORS=True
            ),
            patch.object(AsyncServerSideCursor, "execute", side_effect=AssertionError),
        ):
            self.assertEqual(
                [obj.field async for obj in qs.aiterator(chunk_size=1)], [1, 2]
            )
        self.assertIsNone(qs._result_cache)

    async def test_streaming_closure_and_chunked_prefetch(self):
        database = self.database
        opened = []
        connect = database.AsyncConnection.connect

        async def async_connect(*args, **kwargs):
            conn = await connect(*args, **kwargs)
            opened.append(conn)
            return conn

        qs = (
            SimpleModel.objects.using("other")
            .order_by("field")
            .prefetch_related(
                Prefetch(
                    "relatedmodel_set",
                    RelatedModel.objects.using("other").prefetch_related("simple"),
                )
            )
        )
        with patch.object(database.AsyncConnection, "connect", async_connect):
            async with aclosing(qs.aiterator(chunk_size=1)) as iterator:
                obj = await anext(iterator)
                self.assertIs(obj.relatedmodel_set.all()[0].simple, obj)
                self.assertEqual(len(opened), 2)
                self.assertFalse(opened[0].closed)
                self.assertTrue(opened[1].closed)
                obj = await anext(iterator)
                self.assertIs(obj.relatedmodel_set.all()[0].simple, obj)
                self.assertEqual(len(opened), 3)
        self.assertTrue(all(conn.closed for conn in opened))
        self.assertIsNone(qs._result_cache)

    async def test_cancelled_stream_closes_lease(self):
        from django.db.backends.postgresql.base import AsyncServerSideCursor

        opened = []
        fetching = asyncio.Event()

        async def fetchmany(cursor, size):
            opened.append(cursor)
            fetching.set()
            await asyncio.Future()

        qs = SimpleModel.objects.using("other")
        iterator = qs.aiterator(chunk_size=1)
        with patch.object(AsyncServerSideCursor, "fetchmany", fetchmany):
            task = asyncio.create_task(anext(iterator))
            try:
                await asyncio.wait_for(fetching.wait(), timeout=5)
            finally:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(task, timeout=5)
        self.assertTrue(opened[0].closed)
        self.assertTrue(opened[0].connection.closed)
        self.assertTrue(await qs.aexists())
