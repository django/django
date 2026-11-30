Native async ORM implementation plan
====================================

This plan targets Django at 7028aa69a2. Applications should be able to use
the existing async ORM methods for reads, writes, and related objects, and to
group them with ``async with transaction.atomic()``. On a native backend,
every Django-owned database round trip on that path must use an awaitable
driver operation. Query construction, row conversion, and cache hits can run
as ordinary Python code.

Start with PostgreSQL and psycopg 3. It is already a supported driver, and
provides both AsyncConnection and AsyncCursor. Keep the existing thread-sensitive
implementation available for sync-only backends and drivers. Publish native
support per backend and operation as it passes the tests below.

Implementation order
--------------------

1. Prove one public read on a cold connection
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Start in ``django/db/models/query.py``. Today ``aexists()`` calls
``sync_to_async(self.exists)``. Reuse the evaluated queryset's cache and the
existing ``Query.exists()`` SQL transformation. For an unevaluated queryset,
follow its selected alias through ``django/db/models/sql/query.py`` and
``compiler.py`` to a psycopg async cursor. Retain backend compiler dispatch.
Introduce only the private backend hooks needed to connect, execute, fetch one
row, and close. Add the remaining hooks alongside the first operation using each.

Acquire the connection for the operation, and release it in a finally block.
Implement async session initialization and exception translation in the
PostgreSQL backend. Audit version checks, feature properties, cursor factories,
type adapters, timezone and role setup for hidden synchronous I/O. Preserve
custom queryset overrides via the existing compatibility path where needed.

First acceptance test: on real PostgreSQL, start with committed fixture data
and a cold connection. Make opening a synchronous cursor or connection fail,
and assert the native cursor executes one existence query on the routed alias.
Check hits, misses, cached and statically empty querysets, and cleanup on
cancellation. Run the original API tests against SQLite as a compatibility check.

2. Extend evaluation, streaming, and related reads
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Share SQL generation and row conversion with the sync compiler. Implement the
fetch modes needed by scalar reads, aggregates, and iteration. Port built-in
model and values iterables, raw querysets, and the remaining read methods,
including ``aexplain()``. Cover custom iterables and backend compiler overrides.
Audit compilation paths that query backend features or execute auxiliary SQL.

Normal async iteration populates the same result cache that sync iteration
reads. Publish it only after successful evaluation. ``aiterator()`` streams
without populating it. Honor chunk size and server-side cursor settings, keep
the connection leased while the cursor is open, and release it on exhaustion,
explicit iterator closure, or cancellation. Port prefetch and related
descriptors together. Check nested prefetch, explicit database aliases,
per-chunk query counts, and access to prefetched objects without extra I/O.

3. Establish transaction ownership before multi-statement writes
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Extend ``django/db/transaction.py`` so an async atomic block pins one native
connection per alias to its owning task until exit. Nested blocks in the same
task reuse it. An independently scheduled child gets its own connection, even
when it inherits context variables. Define and test what happens when sync
extension code needs the active transaction. Never switch to an independent
connection midway through an atomic operation.

Match autocommit restoration, savepoints, durable blocks, broken-transaction
errors, and ordering and discard rules for on-commit callbacks. Roll back on
exceptions and cancellation. If cleanup cannot establish a reusable session,
discard the connection. Test these rules from a second connection observing
committed state, including two tasks on the same alias and two aliases in one
task. Exercise row locking and document the behavior of async views with
``ATOMIC_REQUESTS`` before enabling that integration.

4. Port writes, model hooks, and related managers
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Start with insert and update compilers, returned fields, and row counts. Then
port model save, refresh, and delete, bulk operations, the cascade collector,
race recovery in get-or-create, locking in update-or-create, and reverse and
many-to-many managers. Share validation, query construction, batching, and
cache invalidation with existing implementations. Match generated primary keys,
multi-table inheritance, conflict handling, signal ordering, and return values.

Exercise overridden model and queryset methods, custom fields, deletion hooks,
and signal receivers. Retain a coherent compatibility path for synchronous
extensions that perform ORM work. Choose that path before the operation begins
when it needs a shared transaction. Add a rollback test in which an extension
writes and then raises. Both writes must roll back.

5. Complete backend integration and verification
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Verify debugger query logging, execute wrappers, connection-created signals,
test query capture, health checks, and async pool checkout and return. Exercise
request completion, ASGI disconnects, streaming response closure, and scripts
using successive event loops. Bound the lifetime of leases outside requests too.
For each remaining built-in backend, record its driver, available async I/O,
transaction support, and test coverage. Extend the same contract to drivers
with native support. Explicitly identify thread-backed configurations in the
async topic and database reference. Keep backend opt-in available to third
parties.

Use ``python tests/runtests.py async backends transactions transaction_hooks
prefetch_related multiple_database`` with SQLite and with a PostgreSQL test
settings module. Add native multi-connection coverage using
``TransactionTestCase``: the current async queryset tests use ``TestCase``
and create fixtures inside a synchronous test transaction. Preserve visibility
and rollback for existing tests. Repeat native tests with synchronous database
entry points trapped, including connection initialization and cursor fetches.
Hold a PostgreSQL query on a lock and verify an independent coroutine can make
progress and release it. Cancel a waiting query and verify the lease is
released and a subsequent query succeeds. Run the broader ORM regression suite
on both execution paths before declaring the PostgreSQL implementation complete.

Driver reference: https://www.psycopg.org/psycopg3/docs/advanced/async.html

Backend contract
----------------

The base wrapper opts out. A backend can override
``_supports_async_queries()`` and provide ``_async_cursor(chunked=False)`` as
an async context manager, while preserving ``_requires_sync_queries()`` and
any backend-specific compatibility conditions in its capability decision.
The cursor exposes awaitable execute and fetch methods and the metadata
used by the SQL compiler (including description and rowcount). Backends
retain compiler dispatch and must initialize any server metadata needed
for compilation before yielding a cursor. Backend exceptions use Django's
usual database exception translation.

The experimental async atomic implementation additionally requires
``_async_connection()``, an async context manager yielding a session with
awaitable rollback and a cursor that can execute savepoint SQL. The wrapper
may adapt driver
autocommit and commit through ``_async_set_autocommit()`` and
``_async_commit()``, and supplies a synchronous
``_async_transaction_failed(connection)`` status check. Django releases
savepoints only when ``can_release_savepoints`` is enabled. The cursor hook
must use the owning task's session when a transaction is active. Session
release must discard unsafe connections. Write compilers use
``_async_fetch_returned_rows()`` on database operations to let backends decode
output parameters. These hooks are private.

PostgreSQL with psycopg 3 has a native implementation. PostgreSQL with
psycopg2 has a polling API in autocommit mode and still uses the synchronous
ORM connection in a worker. SQLite's sqlite3 and MySQL/MariaDB's mysqlclient
drivers use synchronous DB-API transactions and cursors. MySQL and MariaDB
also offer an experimental native path with aiomysql. Oracle Thin has an
experimental native path via ``OPTIONS["experimental_async"] = True``.
It uses standalone python-oracledb 4.0.2 async connections. Thick mode,
pooling, nondefault autocommit or connection lifetime, disabled RETURNING,
custom connection classes, backend subclasses, and connection-created
listeners use the worker path. Oracle never releases savepoints explicitly.

Oracle contract tests use autospecced driver objects and cover public
``aexists()`` with repeated values sharing a bind name, ``aiterator()``
and early stream close, raw reads with named binds and async LOB
creation/materialization, ``acreate()`` and ``asave()`` with RETURNING INTO,
``aupdate()`` row counts, query logging, nested savepoint rollback, outer
commit, deferred integrity error translation, cancellation rollback and
connection close, and fallback in Thick mode, pooling, and default settings.
The live Oracle Free 23.26.4 Thin tests exercise public reads, writes with
generated keys, early stream closure, nested savepoint rollback, and
visibility from a separate session before and after commit or rollback.
They also cancel a real row-lock wait inside async atomic and verify
rollback, release of the waiter's lock and connection, and a subsequent
write. The tests disable synchronous cursors. The disposable server was
tested with the image's ``DISABLE_OOB`` and ``BREAK_POLL_SKIP`` SQL*Net
overrides removed and ``disable_oob=True`` in the Thin driver options. The
original image settings delayed the break response in a standalone driver
reproduction. The same server and its bundled 23.26.4 client libraries
were used to exercise the Thick worker path for the plain ORM and
Oracle Spatial.

Driver references:

* https://www.psycopg.org/docs/advanced.html#asynchronous-support
* https://www.psycopg.org/psycopg3/docs/api/pool.html
* https://docs.python.org/3/library/sqlite3.html
* https://github.com/PyMySQL/mysqlclient/blob/main/doc/user_guide.rst
* https://aiomysql.readthedocs.io/en/stable/
* https://python-oracledb.readthedocs.io/en/v4.0.0/api_manual/async_connection.html

Rollout to all built-in database backends
-----------------------------------------

The implementation above is the starting point for extending the same public
API to every backend that connects to a database. Use the existing backend's
transaction semantics on each driver, including its limitations on locks,
savepoints, and isolation.

1. Implement task-owned async atomic blocks for thread-backed drivers. Keep
   the connection and its transactions on one owning worker, including when
   synchronous extensions participate. Start with SQLite and test real writes,
   nested rollback, concurrent tasks, cancellation, and connection cleanup.
   Cover file databases and the supported in-memory configurations explicitly.
2. Provide a native network I/O path for MySQL and MariaDB using an async
   driver. Verify parameter binding, session setup, server capabilities,
   generated keys, row counts, and streaming against each server. Preserve
   existing mysqlclient applications with the thread-backed path.
3. Exercise the compatibility path for PostgreSQL with psycopg2 and Oracle
   Thick alongside the native psycopg 3 and experimental Oracle Thin paths.
   Cover the four GeoDjango backends through their normal entry points,
   including geometry conversion and spatial connection setup. Preserve the
   dummy backend's configuration error. Record unavailable services explicitly.
4. Run a common suite through the public ORM API for each available backend.
   Confirm commit visibility from another connection, rollback of multiple
   writes, cache and iterator behavior, and continued event-loop progress during
   database waits. Publish the execution mode and verification level per driver.

Thread-backed verification
~~~~~~~~~~~~~~~~~~~~~~~~~~

The public async ORM and transaction suites ran against SQLite 3.53.1
(shared-memory and file databases, with private-memory cases in the suite)
and PostgreSQL 18 with psycopg2 2.9.13. The native PostgreSQL suite ran against
the same server with psycopg 3.3.9. The SQLite and psycopg2 runs exercised nested
rollback, commit callbacks, task and alias isolation, stream cleanup, and
cancellation while the transaction worker was busy. The dummy backend
retained its existing missing-engine configuration error.

Native MySQL and MariaDB verification
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Step 2 uses aiomysql 0.3.2 with explicit opt-in and standalone connections.
The synchronous mysqlclient driver remains installed for schema work and the
thread-backed path. Native sessions share MySQL compiler features and
session defaults, use matched-row counts, and use MySQL's generated insert
ID or MariaDB's INSERT RETURNING. Outside atomic blocks, streaming uses
unbuffered cursors and discards the result connection on early close. An
atomic block owns one task-local connection and uses buffered cursors so
other commands can run while an iterator is open.

The public async ORM and transaction suites ran against MySQL 8.4.13 and
MariaDB 11.8.10 in isolated containers, both with aiomysql enabled and with
mysqlclient worker access. The MySQL-specific public ORM tests
forbid synchronous cursor use and exercise cold metadata discovery, generated
keys and defaults, matched-row counts, named binds, binary and temporal
conversion, early stream close, nested rollback, cross-task visibility,
and cancellation during a server query. The suites also passed on SQLite
and PostgreSQL 18 with psycopg 3 and psycopg2. Live tests used TCP connections
with local test authentication. Unix sockets, other authentication methods,
were outside that run.

Backend configuration and verification
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Every usable configuration below supports the async ORM API and explicit async
atomic blocks. Native configurations can still use worker execution for
synchronous extensions, subject to the active transaction's execution mode.

.. list-table::
   :header-rows: 1
   :widths: 24 37 13 26

   * - Backend
     - Driver and configuration
     - ORM I/O
     - Verification
   * - PostgreSQL
     - psycopg 3, eligible default configuration
     - Native
     - PostgreSQL 18, live ORM and transaction suites
   * - PostgreSQL
     - psycopg2 or synchronous compatibility configuration
     - Worker
     - PostgreSQL 18 with psycopg2, live ORM and transaction suites
   * - SQLite
     - sqlite3, file or supported in-memory database
     - Worker
     - SQLite 3.53.1, live ORM and transaction suites
   * - MySQL / MariaDB
     - mysqlclient, default or ineligible aiomysql settings
     - Worker
     - MySQL 8.4.13 and MariaDB 11.8.10, live ORM and transaction suites
   * - MySQL / MariaDB
     - aiomysql 0.3.2, eligible connection with ``experimental_async=True``
     - Native
     - Both servers, live ORM, transaction, and driver-specific suites
   * - Oracle
     - python-oracledb Thin, eligible standalone connection with
       ``experimental_async=True``
     - Native
     - Driver contracts and live Oracle Free 23.26.4 ORM, transaction,
       streaming, and row-lock cancellation tests
   * - Oracle
     - python-oracledb, default Thin, Thick, or compatibility settings
     - Worker
     - Driver selection contracts and live Oracle Free 23.26.4 worker
       tests with default Thin and Thick client 23.26.4
   * - PostGIS
     - psycopg 3 or psycopg2
     - Worker
     - PostgreSQL 18 / PostGIS 3.6.4, live GIS and common suites
   * - SpatiaLite
     - sqlite3 with the SpatiaLite extension, shared memory or file
     - Worker
     - SpatiaLite 5.1.0, live GIS and common suites, plus a file smoke test
   * - GIS MySQL / MariaDB
     - mysqlclient, default or ineligible aiomysql settings
     - Worker
     - MySQL 8.4.13 and MariaDB 11.8.10, live GIS and common suites
   * - GIS MySQL / MariaDB
     - Same aiomysql opt-in as MySQL / MariaDB
     - Native
     - Both servers, live GIS, common, and driver-specific suites
   * - Oracle Spatial
     - python-oracledb Thin or Thick, including when opted in
     - Worker
     - Oracle Free 23.26.4, live GIS and common suites in Thin mode and
       live async geometry and transaction tests with Thick client 23.26.4.
       Thin and Thick driver contracts cover spatial binds and LOB reads.
   * - Dummy
     - No engine configured
     - N/A
     - Missing-engine error covered

GeoDjango MySQL reuses the parent's asynchronous server discovery before
compiling spatial SQL and binds the existing WKT adapter as a string.
PostGIS needs per-database geometry, geography, and raster type registration.
Awaiting psycopg's type lookup would cover connection initialization, but a
cold distance or measurement query can also resolve an SRID through a
synchronous ORM lookup inside compilation. Oracle Spatial has the same SRID
dependency, and its synchronous geometry and extent converters consume
driver LOB objects. Both backends keep those operations and their transaction
on the owning worker. SpatiaLite loads its extension on the worker connection.

The shared spatial tests use public ORM calls for geometry lookups, writes,
conversion, iterator closure, and atomic commit and rollback. The aiomysql
runs reject synchronous cursors. The common spatial-backend runs include
``gis_tests``, the public async queryset, model, related-manager, and worker
transaction tests, and ``transactions``, ``transaction_hooks``,
``prefetch_related``, and ``multiple_database``. The MySQL and MariaDB
runs also select the aiomysql-specific public ORM tests.

The Oracle Spatial contract exercises the actual worker transaction, SQL
compiler, and cursor wrapper with a mocked python-oracledb connection. It
checks SDO_GEOMETRY binds through a CLOB, WKB geometry reconstruction from a
LOB, iterator closure, commit, and rollback.
