import asyncio
import logging
import warnings
from concurrent.futures import ThreadPoolExecutor
from contextlib import ContextDecorator, ExitStack, contextmanager
from contextvars import ContextVar
from functools import wraps
from inspect import iscoroutinefunction
from threading import get_ident

from asgiref.sync import sync_to_async

from django.db import (
    DEFAULT_DB_ALIAS,
    DatabaseError,
    Error,
    ProgrammingError,
    connections,
)
from django.db.backends.utils import debug_transaction
from django.utils.deprecation import RemovedInDjango2028Warning
from django.utils.warnings import django_file_prefixes


class TransactionManagementError(ProgrammingError):
    """Transaction management is used improperly."""

    pass


_async_transactions = ContextVar("async_transactions", default=())


def _async_transaction(using, *, sync=False):
    states = _async_transactions.get()
    if not states:
        return
    if using is None:
        using = DEFAULT_DB_ALIAS
    try:
        task = asyncio.current_task()
    except RuntimeError:
        task = None
    # Worker threads inherit the context. Only Django's owning worker may
    # act on a thread-backed transaction.
    for state in reversed(states):
        if state.active and state.wrapper.alias == using:
            if state.task is task or (sync and task is None):
                return state
            if task is not None and _worker_access.get() is not None:
                raise TransactionManagementError(
                    "An async callback cannot use a synchronous extension's "
                    "transaction."
                )


def _thread_worker():
    task = asyncio.current_task()
    return next(
        (
            state.worker
            for state in _async_transactions.get()
            if isinstance(state, _ThreadTransaction)
            and state.active
            and state.task is task
        ),
        None,
    )


def _orm_sync_to_async(func):
    async def call(*args, **kwargs):
        states = _async_transactions.get()
        if not states:
            return await sync_to_async(func)(*args, **kwargs)
        worker = _thread_worker()
        task = asyncio.current_task()
        owned = tuple(state for state in states if state.active and state.task is task)
        # Work spawned by a synchronous extension must not escape the
        # extension's transaction through an async callback.
        if (
            owned != states
            and _worker_access.get() is not None
            and any(state.active for state in states)
        ):
            raise TransactionManagementError(
                "An async callback cannot use a synchronous extension's transaction."
            )
        token = _async_transactions.set(owned)
        try:
            if worker is None:
                return await sync_to_async(func)(*args, **kwargs)
            try:
                return await worker.run(func, *args, **kwargs)
            except asyncio.CancelledError:
                # Synchronous driver calls may still be running when the
                # await is cancelled. Drain the worker before returning.
                await _complete(worker.run(lambda: None))
                raise
        finally:
            _async_transactions.reset(token)

    return call


_worker_access = ContextVar("async_transaction_worker_access", default=None)


class _TransactionWorker:
    def __init__(self, borrowed):
        self.executor = None if borrowed else ThreadPoolExecutor(max_workers=1)

    def stream_owner(self, using):
        state = _async_transaction(using)
        if isinstance(state, _ThreadTransaction):
            return state
        return next(
            state
            for state in _async_transactions.get()
            if getattr(state, "worker", None) is self
            and state.active
            and state.task is asyncio.current_task()
        )

    async def run(self, func, *args, **kwargs):
        def invoke():
            token = _worker_access.set((self, get_ident()))
            try:
                return func(*args, **kwargs)
            finally:
                _worker_access.reset(token)

        if self.executor is None:
            return await sync_to_async(invoke)()
        return await sync_to_async(
            invoke, thread_sensitive=False, executor=self.executor
        )()

    def close(self):
        for wrapper in connections.all(initialized_only=True):
            wrapper._close_async_worker_connection()


async def _complete(awaitable):
    """Drain transaction control even if the caller is cancelled repeatedly."""
    operation = asyncio.ensure_future(awaitable)
    cancellation = None
    while not operation.done():
        try:
            await asyncio.shield(operation)
        except asyncio.CancelledError as exc:
            cancellation = exc
    return operation.result(), cancellation


class _ThreadTransaction:
    def __init__(self, wrapper, worker):
        self.wrapper = wrapper
        self.worker = worker
        self.task = asyncio.current_task()
        self.active = True
        self.blocks = []
        self.streams = set()

    def enter_block(self, block):
        wrapper = get_connection(block.using)
        if wrapper._async_thread_transaction is not None:
            _reject_sync_access(wrapper.alias, wrapper)
        if not self.blocks:
            self.wrapper = wrapper
            wrapper._async_thread_transaction = self
        try:
            block.__enter__()
        except BaseException:
            if not self.blocks:
                wrapper._async_thread_transaction = None
            raise
        self.blocks.append(block)

    def exit_block(self, exc_type, exc_value, traceback):
        block = self.blocks.pop()
        try:
            if not self.blocks:
                try:
                    with ExitStack() as stack:
                        for close in self.streams:
                            stack.callback(close)
                finally:
                    self.streams.clear()
        except BaseException as exc:
            block.__exit__(type(exc), exc, exc.__traceback__)
            raise
        else:
            block.__exit__(exc_type, exc_value, traceback)
        finally:
            if not self.blocks:
                self.wrapper._async_thread_transaction = None

    async def enter(self, block):
        _, cancellation = await _complete(self.worker.run(self.enter_block, block))
        if cancellation is not None:
            await self.exit(
                type(cancellation), cancellation, cancellation.__traceback__
            )
            raise cancellation

    async def exit(self, exc_type, exc_value, traceback):
        _, cancellation = await _complete(
            self.worker.run(self.exit_block, exc_type, exc_value, traceback)
        )
        if cancellation is not None:
            raise cancellation


async def _start_thread_transaction(block, ambient, borrowed):
    worker = _thread_worker()
    if worker is not None and worker.executor is not None and borrowed:
        raise TransactionManagementError(
            "The existing synchronous connection requires its original worker."
        )
    state = _ThreadTransaction(ambient, worker or _TransactionWorker(borrowed))
    _async_transactions.set((*_async_transactions.get(), state))
    try:
        await state.enter(block)
    except BaseException:
        await _finish_thread_transaction(state)
        raise


async def _finish_thread_transaction(state):
    state.active = False
    _async_transactions.set(
        tuple(item for item in _async_transactions.get() if item is not state)
    )
    if state.worker.executor is not None and _thread_worker() is None:
        try:
            _, cancellation = await _complete(state.worker.run(state.worker.close))
            if cancellation is not None:
                raise cancellation
        finally:
            state.worker.executor.shutdown(wait=False)


def _reject_native_fallback(using):
    if isinstance(_async_transaction(using), _AsyncTransaction):
        _reject_sync_access(using)


def _reject_sync_access(using, wrapper=None):
    state = _async_transaction(using, sync=True)
    claimed = getattr(wrapper, "_async_thread_transaction", None)
    if isinstance(state, _ThreadTransaction):
        if (
            _worker_access.get() == (state.worker, get_ident())
            and (wrapper is None or wrapper is state.wrapper)
            and (claimed is None or claimed is state)
        ):
            return
    if isinstance(state, _AsyncTransaction):
        raise TransactionManagementError(
            "Synchronous database access is forbidden inside an async atomic block."
        )
    if state is not None or claimed is not None:
        raise TransactionManagementError(
            "Synchronous database access is forbidden outside the owning "
            "worker of an async atomic block."
        )
    if (
        wrapper is not None
        and (access := _worker_access.get()) is not None
        and access[0].executor is not None
        and wrapper._async_requires_ambient_worker()
    ):
        raise TransactionManagementError(
            "The existing synchronous connection requires its original worker."
        )


class _AsyncTransaction:
    def __init__(self, wrapper, lease, connection):
        self.wrapper = wrapper
        self.lease = lease
        self.connection = connection
        self.task = asyncio.current_task()
        self.active = True
        self.frames = []
        self.savepoint_count = 0
        self.needs_rollback = False
        self.callbacks = []
        self.cursors = set()

    @property
    def broken(self):
        return self.needs_rollback or self.wrapper._async_transaction_failed(
            self.connection
        )

    def validate(self):
        if self.broken:
            raise TransactionManagementError(
                "An error occurred in the current transaction. You can't "
                "execute queries until the end of the 'atomic' block."
            )

    async def execute(self, sql):
        with debug_transaction(self.wrapper, sql), self.wrapper.wrap_database_errors:
            async with self.connection.cursor() as cursor:
                await cursor.execute(sql)

    async def release_savepoint(self, sid):
        if self.wrapper.features.can_release_savepoints:
            await self.execute(f"RELEASE SAVEPOINT {sid}")

    async def enter(self, block):
        sid = None
        if self.frames:
            if block.durable:
                raise RuntimeError(
                    "A durable atomic block cannot be nested within another "
                    "atomic block."
                )
            if block.savepoint and not self.broken:
                self.savepoint_count += 1
                sid = f"django_async_{self.savepoint_count}"
                try:
                    await self.execute(f"SAVEPOINT {sid}")
                except BaseException:
                    self.needs_rollback = True
                    raise
        self.frames.append((sid, len(self.callbacks)))

    async def exit(self, exc_type):
        sid, callback_count = self.frames.pop()
        rollback = exc_type is not None or self.broken
        if self.frames:
            if rollback:
                del self.callbacks[callback_count:]
                if sid is None:
                    self.needs_rollback = True
                    return
            if sid is not None:
                try:
                    if rollback:
                        await self.execute(f"ROLLBACK TO SAVEPOINT {sid}")
                        self.needs_rollback = False
                    await self.release_savepoint(sid)
                except DatabaseError:
                    self.needs_rollback = True
                    if not rollback:
                        del self.callbacks[callback_count:]
                        try:
                            await self.execute(f"ROLLBACK TO SAVEPOINT {sid}")
                            await self.release_savepoint(sid)
                        except Error:
                            pass
                        else:
                            self.needs_rollback = False
                        raise
                except BaseException:
                    self.needs_rollback = True
                    raise
            return

        try:
            with (
                debug_transaction(self.wrapper, "ROLLBACK" if rollback else "COMMIT"),
                self.wrapper.wrap_database_errors,
            ):
                if rollback:
                    await self.connection.rollback()
                else:
                    await self.wrapper._async_commit(self.connection)
        except Error:
            if not rollback:
                raise
        finally:
            self.active = False
            _async_transactions.reset(self.token)
            try:
                with self.wrapper.wrap_database_errors:
                    for cursor in self.cursors:
                        await cursor.close()
            finally:
                self.cursors.clear()
                await self.lease.__aexit__(None, None, None)

        if not rollback and self.callbacks:
            await sync_to_async(self.run_callbacks)()

    def run_callbacks(self):
        for callback, robust in self.callbacks:
            if not robust:
                callback()
                continue
            try:
                callback()
            except Exception as exc:
                logging.getLogger("django.db.backends.base").error(
                    "Error calling %s in on_commit() during transaction (%s).",
                    getattr(callback, "__qualname__", callback),
                    exc,
                    exc_info=True,
                )


def get_connection(using=None):
    """
    Get a database connection by name, or the default database connection
    if no name is provided. This is a private API.
    """
    if using is None:
        using = DEFAULT_DB_ALIAS
    return connections[using]


def get_autocommit(using=None):
    """Get the autocommit status of the connection."""
    if _async_transaction(using) is not None:
        return False
    return get_connection(using).get_autocommit()


def set_autocommit(autocommit, using=None):
    """Set the autocommit status of the connection."""
    return get_connection(using).set_autocommit(autocommit)


def commit(using=None):
    """Commit a transaction."""
    get_connection(using).commit()


def rollback(using=None):
    """Roll back a transaction."""
    get_connection(using).rollback()


def savepoint(using=None):
    warnings.warn(
        "savepoint() is deprecated. Use savepoint_create() instead.",
        category=RemovedInDjango2028Warning,
        skip_file_prefixes=django_file_prefixes(),
    )
    return savepoint_create(using=using)


def savepoint_create(using=None):
    """
    Create a savepoint (if supported and required by the backend) inside the
    current transaction. Return an identifier for the savepoint that will be
    used for the subsequent rollback or commit.
    """
    return get_connection(using).savepoint()


def savepoint_rollback(sid, using=None):
    """
    Roll back the most recent savepoint (if one exists). Do nothing if
    savepoints are not supported.
    """
    get_connection(using).savepoint_rollback(sid)


def savepoint_commit(sid, using=None):
    """
    Commit the most recent savepoint (if one exists). Do nothing if
    savepoints are not supported.
    """
    get_connection(using).savepoint_commit(sid)


def clean_savepoints(using=None):
    """
    Reset the counter used to generate unique savepoint ids in this thread.
    """
    get_connection(using).clean_savepoints()


def get_rollback(using=None):
    """Get the "needs rollback" flag -- for *advanced use* only."""
    if (state := _async_transaction(using)) is not None:
        return (
            state.wrapper.get_rollback()
            if isinstance(state, _ThreadTransaction)
            else state.broken
        )
    wrapper = get_connection(using)
    _reject_sync_access(using, wrapper)
    return wrapper.get_rollback()


def set_rollback(rollback, using=None):
    """
    Set or unset the "needs rollback" flag -- for *advanced use* only.

    When `rollback` is `True`, trigger a rollback when exiting the innermost
    enclosing atomic block that has `savepoint=True` (that's the default). Use
    this to force a rollback without raising an exception.

    When `rollback` is `False`, prevent such a rollback. Use this only after
    rolling back to a known-good state! Otherwise, you break the atomic block
    and data corruption may occur.
    """
    if (state := _async_transaction(using)) is not None:
        if isinstance(state, _ThreadTransaction):
            state.wrapper.set_rollback(rollback)
        else:
            state.needs_rollback = rollback
        return
    wrapper = get_connection(using)
    _reject_sync_access(using, wrapper)
    return wrapper.set_rollback(rollback)


@contextmanager
def mark_for_rollback_on_error(using=None):
    """
    Internal low-level utility to mark a transaction as "needs rollback" when
    an exception is raised while not enforcing the enclosed block to be in a
    transaction. This is needed by Model.save() and friends to avoid starting a
    transaction when in autocommit mode and a single query is executed.

    It's equivalent to:

        connection = get_connection(using)
        if connection.get_autocommit():
            yield
        else:
            with transaction.atomic(using=using, savepoint=False):
                yield

    but it uses low-level utilities to avoid performance overhead.
    """
    try:
        yield
    except Exception as exc:
        if isinstance(state := _async_transaction(using), _AsyncTransaction):
            state.needs_rollback = True
            raise
        connection = get_connection(using)
        _reject_sync_access(using, connection)
        if connection.in_atomic_block:
            connection.needs_rollback = True
            connection.rollback_exc = exc
        raise


def on_commit(func, using=None, robust=False):
    """
    Register `func` to be called when the current transaction is committed.
    If the current transaction is rolled back, `func` will not be called.
    """
    if (state := _async_transaction(using)) is not None:
        if isinstance(state, _ThreadTransaction):
            return state.wrapper.on_commit(func, robust)
        if not callable(func):
            raise TypeError("on_commit()'s callback must be a callable.")
        state.callbacks.append((func, robust))
        return
    wrapper = get_connection(using)
    _reject_sync_access(using, wrapper)
    wrapper.on_commit(func, robust)


#################################
# Decorators / context managers #
#################################


class Atomic(ContextDecorator):
    """
    Guarantee the atomic execution of a given block.

    An instance can be used either as a decorator or as a context manager.

    When it's used as a decorator, __call__ wraps the execution of the
    decorated function in the instance itself, used as a context manager.

    When it's used as a context manager, __enter__ creates a transaction or a
    savepoint, depending on whether a transaction is already in progress, and
    __exit__ commits the transaction or releases the savepoint on normal exit,
    and rolls back the transaction or to the savepoint on exceptions.

    It's possible to disable the creation of savepoints if the goal is to
    ensure that some code runs within a transaction without creating overhead.

    A stack of savepoint identifiers is maintained as an attribute of the
    connection. None denotes the absence of a savepoint.

    This allows reentrancy even if the same AtomicWrapper is reused. For
    example, it's possible to define `oa = atomic('other')` and use `@oa` or
    `with oa:` multiple times.

    Since database connections are thread-local, this is thread-safe.

    An atomic block can be tagged as durable. In this case, a RuntimeError is
    raised if it's nested within another atomic block. This guarantees
    that database changes in a durable block are committed to the database when
    the block exits without error.

    This is a private API.
    """

    def __init__(self, using, savepoint, durable):
        self.using = using
        self.savepoint = savepoint
        self.durable = durable
        self._from_testcase = False

    async def __aenter__(self):
        if (state := _async_transaction(self.using)) is not None:
            await state.enter(self)
            return

        wrapper = get_connection(self.using)

        def connection_state():
            ambient = get_connection(self.using)
            alias_requires_worker = (
                ambient._requires_sync_queries()
                or ambient._async_requires_ambient_worker()
            )
            # Synchronous ORM extensions may also use other aliases. Keep
            # existing synchronous database state on its original worker.
            use_ambient = alias_requires_worker or any(
                conn._requires_sync_queries()
                or (
                    conn.connection is not None
                    and conn._async_requires_ambient_worker()
                )
                for conn in connections.all(initialized_only=True)
                if conn is not ambient
            )
            return ambient, alias_requires_worker, use_ambient

        ambient, alias_requires_worker, use_ambient = await sync_to_async(
            connection_state
        )()
        if alias_requires_worker or not wrapper._supports_async_queries():
            await _start_thread_transaction(self, ambient, use_ambient)
            return

        lease = wrapper._async_connection()
        connection = await lease.__aenter__()
        try:
            with debug_transaction(wrapper, "BEGIN"), wrapper.wrap_database_errors:
                await wrapper._async_set_autocommit(connection, False)
            state = _AsyncTransaction(wrapper, lease, connection)
            await state.enter(self)
        except BaseException:
            await lease.__aexit__(None, None, None)
            raise
        state.token = _async_transactions.set((*_async_transactions.get(), state))

    async def __aexit__(self, exc_type, exc_value, traceback):
        state = _async_transaction(self.using)
        if isinstance(state, _ThreadTransaction):
            try:
                await state.exit(exc_type, exc_value, traceback)
            finally:
                if not state.blocks:
                    await _finish_thread_transaction(state)
        else:
            await state.exit(exc_type)

    def __enter__(self):
        connection = get_connection(self.using)
        _reject_sync_access(self.using, connection)

        if (
            self.durable
            and connection.atomic_blocks
            and not connection.atomic_blocks[-1]._from_testcase
        ):
            raise RuntimeError(
                "A durable atomic block cannot be nested within another "
                "atomic block."
            )
        if not connection.in_atomic_block:
            # Reset state when entering an outermost atomic block.
            connection.commit_on_exit = True
            connection.needs_rollback = False
            if not connection.get_autocommit():
                # Pretend we're already in an atomic block to bypass the code
                # that disables autocommit to enter a transaction, and make a
                # note to deal with this case in __exit__.
                connection.in_atomic_block = True
                connection.commit_on_exit = False

        if connection.in_atomic_block:
            # We're already in a transaction; create a savepoint, unless we
            # were told not to or we're already waiting for a rollback. The
            # second condition avoids creating useless savepoints and prevents
            # overwriting needs_rollback until the rollback is performed.
            if self.savepoint and not connection.needs_rollback:
                sid = connection.savepoint()
                connection.savepoint_ids.append(sid)
            else:
                connection.savepoint_ids.append(None)
        else:
            connection.set_autocommit(
                False, force_begin_transaction_with_broken_autocommit=True
            )
            connection.in_atomic_block = True

        if connection.in_atomic_block:
            connection.atomic_blocks.append(self)

    def __exit__(self, exc_type, exc_value, traceback):
        connection = get_connection(self.using)

        if connection.in_atomic_block:
            connection.atomic_blocks.pop()

        if connection.savepoint_ids:
            sid = connection.savepoint_ids.pop()
        else:
            # Prematurely unset this flag to allow using commit or rollback.
            connection.in_atomic_block = False

        try:
            if connection.closed_in_transaction:
                # The database will perform a rollback by itself.
                # Wait until we exit the outermost block.
                pass

            elif exc_type is None and not connection.needs_rollback:
                if connection.in_atomic_block:
                    # Release savepoint if there is one
                    if sid is not None:
                        try:
                            connection.savepoint_commit(sid)
                        except DatabaseError:
                            try:
                                connection.savepoint_rollback(sid)
                                # The savepoint won't be reused. Release it to
                                # minimize overhead for the database server.
                                connection.savepoint_commit(sid)
                            except Error:
                                # If rolling back to a savepoint fails, mark
                                # for rollback at a higher level and avoid
                                # shadowing the original exception.
                                connection.needs_rollback = True
                            raise
                else:
                    # Commit transaction
                    try:
                        connection.commit()
                    except DatabaseError:
                        try:
                            connection.rollback()
                        except Error:
                            # An error during rollback means that something
                            # went wrong with the connection. Drop it.
                            connection.close()
                        raise
            else:
                # This flag will be set to True again if there isn't a
                # savepoint allowing to perform the rollback at this level.
                connection.needs_rollback = False
                if connection.in_atomic_block:
                    # Roll back to savepoint if there is one, mark for rollback
                    # otherwise.
                    if sid is None:
                        connection.needs_rollback = True
                    else:
                        try:
                            connection.savepoint_rollback(sid)
                            # The savepoint won't be reused. Release it to
                            # minimize overhead for the database server.
                            connection.savepoint_commit(sid)
                        except Error:
                            # If rolling back to a savepoint fails, mark for
                            # rollback at a higher level and avoid shadowing
                            # the original exception.
                            connection.needs_rollback = True
                else:
                    # Roll back transaction
                    try:
                        connection.rollback()
                    except Error:
                        # An error during rollback means that something
                        # went wrong with the connection. Drop it.
                        connection.close()

        finally:
            # Outermost block exit when autocommit was enabled.
            if not connection.in_atomic_block:
                if connection.closed_in_transaction:
                    connection.connection = None
                else:
                    connection.set_autocommit(True)
            # Outermost block exit when autocommit was disabled.
            elif not connection.savepoint_ids and not connection.commit_on_exit:
                if connection.closed_in_transaction:
                    connection.connection = None
                else:
                    connection.in_atomic_block = False


def atomic(using=None, savepoint=True, durable=False):
    # Bare decorator: @atomic -- although the first argument is called
    # `using`, it's actually the function being decorated.
    if callable(using):
        return Atomic(DEFAULT_DB_ALIAS, savepoint, durable)(using)
    # Decorator: @atomic(...) or context manager: with atomic(...): ...
    else:
        return Atomic(using, savepoint, durable)


def _non_atomic_requests(view, using):
    try:
        databases = view._non_atomic_requests | {using}
    except AttributeError:
        databases = {using}

    if iscoroutinefunction(view):

        @wraps(view)
        async def wrapper(*args, **kwargs):
            return await view(*args, **kwargs)

    else:

        @wraps(view)
        def wrapper(*args, **kwargs):
            return view(*args, **kwargs)

    wrapper._non_atomic_requests = databases
    return wrapper


def non_atomic_requests(using=None):
    if callable(using):
        return _non_atomic_requests(using, DEFAULT_DB_ALIAS)
    else:
        if using is None:
            using = DEFAULT_DB_ALIAS
        return lambda view: _non_atomic_requests(view, using)
