import asyncio
from contextlib import aclosing
from unittest import TestCase, mock

from asgiref.sync import async_to_sync

from django.contrib.gis.geos import Point
from django.db import connections, transaction
from django.test import TransactionTestCase

from .models import City


class AsyncSpatialTests(TransactionTestCase):
    available_apps = ["gis_tests.geoapp"]

    def setUp(self):
        wrapper = connections["default"]
        if wrapper.vendor == "mysql" and wrapper._can_use_async_driver():
            self.assertTrue(wrapper._supports_async_queries())
            connections.close_all()
            self.enterContext(
                mock.patch.object(
                    type(wrapper),
                    "cursor",
                    side_effect=AssertionError("Synchronous spatial cursor used"),
                )
            )

    async def test_geometry_round_trip_and_stream(self):
        point = Point(12, 34, srid=4326)
        self.assertFalse(await City.objects.filter(point=point).aexists())
        city = await City.objects.acreate(name="First", point=point)
        self.assertEqual((await City.objects.aget(pk=city.pk)).point, point)
        replacement = Point(23, 45, srid=4326)
        await City.objects.acreate(name="Second", point=replacement)
        queryset = City.objects.order_by("pk").values_list("point", flat=True)
        async with aclosing(queryset.aiterator(chunk_size=1)) as points:
            self.assertEqual(await anext(points), point)
        self.assertIsNone(queryset._result_cache)

        await City.objects.filter(pk=city.pk).aupdate(point=replacement)
        await city.arefresh_from_db()
        self.assertEqual(city.point, replacement)

    async def test_atomic_commit_and_rollback(self):
        points = City.objects.values_list("point", flat=True)
        first = Point(12, 34, srid=4326)
        second = Point(23, 45, srid=4326)

        async def read_points():
            return [point async for point in points.all()]

        async with transaction.atomic():
            await City.objects.acreate(name="First", point=first)
            with self.assertRaisesMessage(ValueError, "rollback"):
                async with transaction.atomic():
                    await City.objects.acreate(name="Second", point=second)
                    raise ValueError("rollback")
            self.assertEqual(await read_points(), [first])
            # SpatiaLite's shared-memory test database locks the table during
            # a write transaction. Read it after commit instead.
            if connections["default"].vendor != "sqlite":
                self.assertEqual(await asyncio.create_task(read_points()), [])
        self.assertEqual(await asyncio.create_task(read_points()), [first])

        with self.assertRaisesMessage(ValueError, "rollback"):
            async with transaction.atomic():
                await City.objects.all().aupdate(point=second)
                await City.objects.acreate(name="Second", point=second)
                raise ValueError("rollback")
        self.assertEqual(await read_points(), [first])


class OracleSpatialWorkerTests(TestCase):
    @async_to_sync
    async def test_thin_worker_uses_spatial_binds_and_lob_conversion(self):
        await self.check_spatial_worker(thin=True)

    @async_to_sync
    async def test_thick_worker_uses_spatial_binds_and_lob_conversion(self):
        await self.check_spatial_worker(thin=False)

    async def check_spatial_worker(self, *, thin):
        try:
            import oracledb
        except ImportError:
            self.skipTest("requires python-oracledb")

        alias = "oracle_spatial_contract"
        config = {
            **connections.databases["default"],
            "ENGINE": "django.contrib.gis.db.backends.oracle",
            "NAME": "oracle.invalid/FREEPDB1",
            "HOST": "",
            "PORT": "",
            "OPTIONS": {"experimental_async": True},
            "AUTOCOMMIT": True,
            "CONN_MAX_AGE": 0,
        }
        point = Point(12, 34, srid=4326)
        driver_connection = mock.create_autospec(oracledb.Connection, instance=True)
        driver_connection.version = "23.9.0.0.0"
        cursor = mock.create_autospec(oracledb.Cursor, instance=True)
        cursor.connection = driver_connection
        cursor.rowcount = 1
        lob = mock.create_autospec(oracledb.LOB, instance=True)
        lob.read.return_value = bytes(point.wkb)
        cursor.fetchmany.return_value = [(lob,)]
        driver_connection.cursor.return_value = cursor
        queryset = City.objects.using(alias).filter(pk=1)
        with (
            mock.patch.dict(connections.databases, {alias: config}),
            mock.patch.object(oracledb, "is_thin_mode", return_value=thin),
            mock.patch.object(oracledb, "connect", return_value=driver_connection),
            mock.patch.object(
                oracledb,
                "connect_async",
                side_effect=AssertionError("Oracle Spatial uses the worker"),
            ),
        ):
            try:
                async with transaction.atomic(using=alias):
                    self.assertEqual(await queryset.aupdate(point=point), 1)
                    sql, params = cursor.execute.call_args.args
                    self.assertIn("SDO_GEOMETRY(", sql)
                    self.assertIn(
                        driver_connection.createlob.return_value, params.values()
                    )
                    driver_connection.createlob.assert_called_once_with(
                        oracledb.CLOB, point.wkt
                    )
                    cursor.close.reset_mock()
                    async with aclosing(
                        queryset.values_list("point", flat=True).aiterator(chunk_size=1)
                    ) as points:
                        self.assertEqual(await anext(points), point)
                    self.assertIn(
                        "SDO_UTIL.TO_WKBGEOMETRY(", cursor.execute.call_args.args[0]
                    )
                    cursor.close.assert_called_once()
                driver_connection.commit.assert_called_once()
                lob.read.assert_called_once()

                with self.assertRaisesRegex(ValueError, "rollback"):
                    async with transaction.atomic(using=alias):
                        await queryset.aupdate(point=point)
                        raise ValueError("rollback")
                driver_connection.rollback.assert_called_once()
            finally:
                del connections[alias]
