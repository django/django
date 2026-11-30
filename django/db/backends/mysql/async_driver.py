import asyncio
from contextlib import asynccontextmanager

import aiomysql

from django.contrib.gis.db.backends.base.adapter import WKTAdapter
from django.db import IntegrityError
from django.db.backends.utils import CursorDebugWrapper
from django.db.utils import DatabaseErrorWrapper


class BinaryBindingCursor(aiomysql.Cursor):
    def _escape_args(self, args, conn):
        # aiomysql's bytes escaping uses backslashes even with
        # NO_BACKSLASH_ESCAPES. Hex literals preserve all byte values.
        def escape(value):
            if isinstance(value, WKTAdapter):
                value = value.wkt
            return (
                "X'%s'" % value.hex()
                if isinstance(value, bytes)
                else conn.escape(value)
            )

        if isinstance(args, (tuple, list)):
            return tuple(map(escape, args))
        if isinstance(args, dict):
            return {key: escape(value) for key, value in args.items()}
        return escape(args)


class StreamingCursor(aiomysql.SSCursor, BinaryBindingCursor):
    async def close(self):
        if (
            not self.closed
            and self._result is not None
            and (self._result.unbuffered_active or self._result.has_next)
        ):
            # Streaming sessions are never shared. Drop unread packets
            # instead of draining an arbitrarily large result on close.
            self._connection.close()
            self._connection = None
        else:
            await super().close()


class AsyncSession:
    Database = aiomysql

    def __init__(self, connection, integrity_codes):
        self.connection = connection
        self.integrity_codes = integrity_codes
        self.errors_occurred = False

    async def rollback(self):
        if not self.connection.closed:
            with DatabaseErrorWrapper(self):
                await self.connection.rollback()

    @asynccontextmanager
    async def cursor(self, *, chunked=False, state=None):
        with DatabaseErrorWrapper(self):
            cursor = await self.connection.cursor(
                StreamingCursor if chunked else BinaryBindingCursor
            )
            if state is not None:
                state.cursors.add(cursor)
            try:
                yield cursor
            except asyncio.CancelledError:
                # A partially consumed response cannot be reused, even if
                # cancellation occurred outside the driver's packet reader.
                self.connection.close()
                raise
            except aiomysql.OperationalError as exc:
                if exc.args[0] == 1213:  # Deadlock rolls back the transaction.
                    self.connection.close()
                if exc.args[0] in self.integrity_codes:
                    raise IntegrityError(*exc.args) from exc
                raise
            finally:
                if (
                    state is not None
                    and state.active
                    and state.task is asyncio.current_task()
                ):
                    state.cursors.discard(cursor)
                if not self.connection.closed and (
                    state is None
                    or (state.active and state.task is asyncio.current_task())
                ):
                    try:
                        await cursor.close()
                    except asyncio.CancelledError:
                        self.connection.close()
                        raise


class AsyncCursorDebugWrapper(CursorDebugWrapper):
    async def execute(self, sql, params=None):
        with self.debug_sql(sql, params, use_last_executed_query=True):
            return await self.cursor.execute(sql, params)
