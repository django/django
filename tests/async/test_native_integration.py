import asyncio
from contextlib import aclosing, asynccontextmanager
from unittest import skipUnless
from unittest.mock import AsyncMock, patch

from asgiref.sync import async_to_sync
from asgiref.testing import ApplicationCommunicator

from django.core.handlers.asgi import ASGIHandler
from django.db import connection, connections, transaction
from django.db.backends.signals import connection_created
from django.db.utils import _async_connection_scope
from django.http import StreamingHttpResponse
from django.test import AsyncRequestFactory, TransactionTestCase

from .models import SimpleModel


@skipUnless(connection.vendor == "postgresql", "PostgreSQL is required.")
class NativeIntegrationTests(TransactionTestCase):
    available_apps = ["async"]

    def setUp(self):
        if not hasattr(connection.Database, "AsyncConnection"):
            self.skipTest("psycopg 3 is required.")
        SimpleModel.objects.create(field=1)

    def enable_pool(self):
        try:
            import psycopg_pool  # noqa: F401
        except ImportError:
            self.skipTest("psycopg_pool is required.")
        self.enterContext(
            patch.dict(
                connection.settings_dict["OPTIONS"], pool={"min_size": 0, "max_size": 1}
            )
        )
        self.enterContext(patch.dict(connection.settings_dict, CONN_HEALTH_CHECKS=True))

    def test_pool_reuses_healthy_connections_and_closes_on_successive_loops(self):
        self.enable_pool()
        leases = []
        pools = []

        async def exercise():
            wrapper = connections["default"]
            async with _async_connection_scope() as (_, active_pools):
                async with transaction.atomic():
                    async with aclosing(SimpleModel.objects.aiterator()) as rows:
                        self.assertEqual((await anext(rows)).field, 1)
                async with wrapper._async_connection() as first:
                    self.assertTrue(first.autocommit)
                async with wrapper._async_connection() as again:
                    self.assertIs(again, first)
                    pid = again.info.backend_pid
                params = wrapper.get_connection_params()
                params.pop("cursor_factory")
                async with await wrapper.Database.AsyncConnection.connect(
                    **params
                ) as admin:
                    async with admin.cursor() as cursor:
                        await cursor.execute(
                            "SELECT pg_terminate_backend(%s, 5000)", [pid]
                        )
                        self.assertEqual(await cursor.fetchone(), (True,))
                async with wrapper._async_connection() as replacement:
                    self.assertIsNot(replacement, first)
                    leases.append(replacement)
                pools.extend(active_pools.values())
            self.assertTrue(pools[-1].closed)
            self.assertTrue(leases[-1].closed)

        with patch.object(
            type(connections["default"]), "cursor", side_effect=AssertionError
        ):
            asyncio.run(exercise())
            asyncio.run(exercise())
        self.assertIsNot(pools[0], pools[1])

    async def test_closing_escaped_stream_does_not_touch_reused_transaction(self):
        self.enable_pool()
        async with _async_connection_scope():
            async with aclosing(SimpleModel.objects.aiterator()) as rows:
                async with transaction.atomic():
                    self.assertEqual((await anext(rows)).field, 1)
                async with transaction.atomic():
                    self.assertTrue(await SimpleModel.objects.aexists())
                    await rows.aclose()
                    self.assertTrue(await SimpleModel.objects.aexists())

    async def test_asgi_scope_closes_pool_on_cancellation(self):
        self.enable_pool()
        ready = asyncio.Event()
        leased = []

        async def handle(*args):
            async with connections["default"]._async_connection() as conn:
                leased.append(conn)
            ready.set()
            await asyncio.Future()

        handler = ASGIHandler()
        with patch.object(handler, "handle", handle):
            task = asyncio.create_task(handler({"type": "http"}, None, None))
            await ready.wait()
            self.assertFalse(leased[0].closed)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertTrue(leased[0].closed)

    async def test_asgi_stream_returns_lease_on_completion_and_disconnect(self):
        self.enable_pool()

        for disconnect in (False, True):
            with self.subTest(disconnect=disconnect):
                pools = []

                async def stream():
                    async with aclosing(SimpleModel.objects.aiterator()) as rows:
                        async for row in rows:
                            async with _async_connection_scope() as (_, active_pools):
                                pools.extend(active_pools.values())
                            yield str(row.field)
                            if disconnect:
                                await asyncio.Future()

                response = StreamingHttpResponse(stream())
                handler = ASGIHandler()
                scope = AsyncRequestFactory()._base_scope(path="/", method="GET")
                with patch.object(handler, "run_get_response", return_value=response):
                    communicator = ApplicationCommunicator(handler, scope)
                    await communicator.send_input({"type": "http.request"})
                    await communicator.receive_output()
                    self.assertEqual(
                        (await communicator.receive_output())["body"], b"1"
                    )
                    if disconnect:
                        await communicator.send_input({"type": "http.disconnect"})
                    else:
                        await communicator.receive_output()
                    await communicator.wait()

                self.assertTrue(response.closed)
                self.assertEqual(len(pools), 1)
                self.assertTrue(pools[0].closed)

    async def test_debug_logging_is_native(self):
        with (
            self.settings(DEBUG=True),
            self.assertLogs("django.db.backends", "DEBUG") as logs,
            patch.object(
                type(connections["default"]), "cursor", side_effect=AssertionError
            ),
        ):
            self.assertTrue(await SimpleModel.objects.filter(field=1).aexists())
        self.assertEqual(len(logs.records), 1)
        self.assertIn("SELECT", logs.records[0].sql)
        self.assertEqual(connections["default"].queries[-1]["sql"], logs.records[0].sql)

    def test_sync_hooks_keep_the_worker_connection_and_query_capture(self):
        wrapper = connections["default"]
        wrapper.close()
        seen = []

        def receiver(sender, connection, **kwargs):
            self.assertIs(connection, wrapper)
            with connection.cursor() as cursor:
                cursor.execute("SELECT 42")
                seen.append(cursor.fetchone()[0])

        def execute(next_execute, sql, params, many, context):
            self.assertIs(context["connection"], wrapper)
            seen.append("execute")
            return next_execute(sql, params, many, context)

        async def exists():
            return await SimpleModel.objects.aexists()

        connection_created.connect(receiver, sender=type(wrapper))
        try:
            with wrapper.execute_wrapper(execute):
                self.assertTrue(async_to_sync(exists)())
        finally:
            connection_created.disconnect(receiver, sender=type(wrapper))
        self.assertEqual(seen, ["execute", 42, "execute"])
        with wrapper.execute_wrapper(execute):
            self.assertTrue(async_to_sync(exists)())
        self.assertEqual(seen, ["execute", 42, "execute", "execute"])
        with self.assertNumQueries(1):
            self.assertTrue(async_to_sync(exists)())


class BackendOptInTests(TransactionTestCase):
    available_apps = ["async"]

    async def test_native_compiler_dispatches_to_backend_cursor(self):
        original = connections["default"]
        cursor = AsyncMock()
        cursor.fetchone.return_value = (1,)

        class ThirdPartyWrapper(type(original)):
            def _supports_async_queries(self):
                return True

            @asynccontextmanager
            async def _async_cursor(self, *, chunked=False):
                yield cursor

        wrapper = ThirdPartyWrapper(original.settings_dict, "default")
        with patch.object(wrapper, "cursor", side_effect=AssertionError):
            connections["default"] = wrapper
            try:
                self.assertTrue(await SimpleModel.objects.aexists())
            finally:
                connections["default"] = original
        cursor.execute.assert_awaited_once()
        cursor.fetchone.assert_awaited_once()
