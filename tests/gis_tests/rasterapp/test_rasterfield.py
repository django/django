import json
from pathlib import Path
from unittest import mock

from django.contrib.gis.db.models.fields import BaseSpatialField
from django.contrib.gis.db.models.functions import Distance
from django.contrib.gis.db.models.lookups import (
    DistanceLookupBase,
    GISLookup,
    RasterBandTransform,
)
from django.contrib.gis.gdal import GDALException, GDALRaster
from django.contrib.gis.gdal.driver import Driver
from django.contrib.gis.geos import GEOSGeometry
from django.contrib.gis.measure import D
from django.contrib.gis.shortcuts import numpy
from django.core.exceptions import ValidationError
from django.db import connection
from django.db.models import F, Func, Q
from django.forms import modelform_factory
from django.test import SimpleTestCase, TransactionTestCase, skipUnlessDBFeature
from django.test.utils import CaptureQueriesContext

from ..data.rasters.textrasters import JSON_RASTER
from ..test_data import TEST_DATA
from .models import RasterModel, RasterRelatedModel


@skipUnlessDBFeature("supports_raster")
class RasterFieldTest(TransactionTestCase):
    available_apps = ["gis_tests.rasterapp"]

    def setUp(self):
        rast = GDALRaster(
            {
                "srid": 4326,
                "origin": [0, 0],
                "scale": [-1, 1],
                "skew": [0, 0],
                "width": 5,
                "height": 5,
                "nr_of_bands": 2,
                "bands": [{"data": range(25)}, {"data": range(25, 50)}],
            }
        )
        model_instance = RasterModel.objects.create(
            rast=rast,
            rastprojected=rast,
            geom="POINT (-95.37040 29.70486)",
        )
        RasterRelatedModel.objects.create(rastermodel=model_instance)

    def test_field_null_value(self):
        """
        Test creating a model where the RasterField has a null value.
        """
        r = RasterModel.objects.create(rast=None)
        r.refresh_from_db()
        self.assertIsNone(r.rast)

    def test_dict_assignment_rejects_non_memory_drivers(self):
        rast = json.loads(JSON_RASTER)
        path = Path(TEST_DATA) / "rasters" / "new_raster.tif"

        # The default MEM driver is fine.
        rast["name"] = str(path)
        r = RasterModel(rast=rast)
        r.rast

        # Other drivers are not.
        rast["driver"] = "tif"
        r = RasterModel(rast=rast)
        msg = (
            "Only in-memory (MEM) data definitions can be assigned to "
            "RasterField (got: 'tif'). Wrap the definition in GDALRaster() to "
            "use another driver."
        )
        with self.assertRaisesMessage(GDALException, msg):
            r.rast
        # Explicitly wrap in GDALRaster instead.
        self.addCleanup(path.unlink)
        r = RasterModel(rast=GDALRaster(rast))
        self.assertIs(path.exists(), True)

        # No exception for virtual filepaths: some drivers still write to disk.
        rast["name"] = "/vsimem/raster.tif"
        r = RasterModel(rast=rast)
        with self.assertRaisesMessage(GDALException, msg):
            r.rast

    def test_access_band_data_directly_from_queryset(self):
        RasterModel.objects.create(rast=JSON_RASTER)
        qs = RasterModel.objects.all()
        qs[0].rast.bands[0].data()

    def test_deserialize_with_pixeltype_flags(self):
        no_data = 3
        rast = GDALRaster(
            {
                "srid": 4326,
                "origin": [0, 0],
                "scale": [-1, 1],
                "skew": [0, 0],
                "width": 1,
                "height": 1,
                "nr_of_bands": 1,
                "bands": [{"data": [no_data], "nodata_value": no_data}],
            }
        )
        r = RasterModel.objects.create(rast=rast)
        RasterModel.objects.filter(pk=r.pk).update(
            rast=Func(F("rast"), function="ST_SetBandIsNoData"),
        )
        r.refresh_from_db()
        band = r.rast.bands[0].data()
        if numpy:
            band = band.flatten().tolist()
        self.assertEqual(band, [no_data])
        self.assertEqual(r.rast.bands[0].nodata_value, no_data)

    def test_deserialize_unsupported_signed_byte(self):
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT ST_AsBinary(
                    ST_AddBand(
                        ST_MakeEmptyRaster(
                            2, 2, 0, 0, 1, -1, 0, 0, 4326
                        ),
                        '8BSI'::text,
                        -5::double precision,
                        -128::double precision
                    )
                )
                """)
            raster = bytes(cursor.fetchone()[0]).hex()

        from django.contrib.gis.db.backends.postgis.pgraster import (
            from_pgraster,
        )

        with self.assertRaisesMessage(
            ValidationError,
            "Unsupported PostGIS raster pixel type: 3.",
        ):
            from_pgraster(raster)

    def test_deserialize_unsupported_pixel_types(self):
        from django.contrib.gis.db.backends.postgis.const import (
            POSTGIS_HEADER_STRUCTURE,
        )
        from django.contrib.gis.db.backends.postgis.pgraster import (
            from_pgraster,
            pack,
        )

        header = pack(
            POSTGIS_HEADER_STRUCTURE,
            (1, 0, 1, 1, -1, 0, 0, 0, 0, 4326, 1, 1),
        ).hex()

        for pixeltype in (3, 9, 12, 13, 14, 15):
            with self.subTest(pixeltype=pixeltype):
                with self.assertRaisesMessage(
                    ValidationError,
                    f"Unsupported PostGIS raster pixel type: {pixeltype}.",
                ):
                    from_pgraster(header + bytes([pixeltype]).hex())

    def test_deserialize_out_of_database_band(self):
        from django.contrib.gis.db.backends.postgis.const import (
            BANDTYPE_FLAG_OFFLINE,
            POSTGIS_HEADER_STRUCTURE,
        )
        from django.contrib.gis.db.backends.postgis.pgraster import (
            from_pgraster,
            pack,
        )

        header = pack(
            POSTGIS_HEADER_STRUCTURE,
            (1, 0, 1, 1, -1, 0, 0, 0, 0, 4326, 1, 1),
        ).hex()

        band = bytes([BANDTYPE_FLAG_OFFLINE | 4]).hex()

        with self.assertRaisesMessage(
            ValidationError,
            "Out-of-database raster bands are not supported.",
        ):
            from_pgraster(header + band)

    def test_deserialize_sub_byte_pixel_types(self):
        from django.contrib.gis.db.backends.postgis.pgraster import (
            from_pgraster,
        )

        for pixeltype, maximum in (
            ("1BB", 1),
            ("2BUI", 3),
            ("4BUI", 15),
        ):
            with self.subTest(pixeltype=pixeltype):
                with connection.cursor() as cursor:
                    cursor.execute(
                        """
                        SELECT ST_AsBinary(
                            ST_AddBand(
                                ST_MakeEmptyRaster(
                                    2, 2, 0, 0, 1, -1, 0, 0, 4326
                                ),
                                %s::text,
                                %s::double precision,
                                0::double precision
                            )
                        )
                        """,
                        [pixeltype, maximum],
                    )
                    raster = bytes(cursor.fetchone()[0]).hex()

                result = from_pgraster(raster)
                self.assertEqual(result["datatype"], 1)
                self.assertEqual(
                    result["bands"][0]["data"],
                    bytes([maximum] * 4),
                )
                self.assertEqual(result["bands"][0]["nodata_value"], 0)

    def test_model_creation(self):
        """
        Test RasterField through a test model.
        """
        # Create model instance from JSON raster
        r = RasterModel.objects.create(rast=JSON_RASTER)
        r.refresh_from_db()
        # Test raster metadata properties
        self.assertEqual((5, 5), (r.rast.width, r.rast.height))
        self.assertEqual([0.0, -1.0, 0.0, 0.0, 0.0, 1.0], r.rast.geotransform)
        self.assertIsNone(r.rast.bands[0].nodata_value)
        # Compare srs
        self.assertEqual(r.rast.srs.srid, 4326)
        # Compare pixel values
        band = r.rast.bands[0].data()
        # If numpy, convert result to list
        if numpy:
            band = band.flatten().tolist()
        # Loop through rows in band data and assert single
        # value is as expected.
        self.assertEqual(
            [
                0.0,
                1.0,
                2.0,
                3.0,
                4.0,
                5.0,
                6.0,
                7.0,
                8.0,
                9.0,
                10.0,
                11.0,
                12.0,
                13.0,
                14.0,
                15.0,
                16.0,
                17.0,
                18.0,
                19.0,
                20.0,
                21.0,
                22.0,
                23.0,
                24.0,
            ],
            band,
        )

    def test_implicit_raster_transformation(self):
        """
        Test automatic transformation of rasters with srid different from the
        field srid.
        """
        # Parse json raster
        rast = json.loads(JSON_RASTER)
        # Update srid to another value
        rast["srid"] = 3086
        # Save model and get it from db
        r = RasterModel.objects.create(rast=rast)
        r.refresh_from_db()
        # Confirm raster has been transformed to the default srid
        self.assertEqual(r.rast.srs.srid, 4326)
        # Confirm geotransform is in lat/lon
        expected = [
            -87.9298551266551,
            9.459646421449934e-06,
            0.0,
            23.94249275457565,
            0.0,
            -9.459646421449934e-06,
        ]
        for val, exp in zip(r.rast.geotransform, expected):
            self.assertAlmostEqual(exp, val)

    def test_instantiate_raster_driver_from_index(self):
        rast = json.loads(JSON_RASTER)
        # Update driver to the index for MEM (varies by build).
        rast["driver"] = next(
            i for i in range(Driver.driver_count()) if Driver(i).name == "MEM"
        )
        r = RasterModel.objects.create(rast=rast)
        self.assertEqual(r.rast.driver.name, "MEM")

    def test_verbose_name_arg(self):
        """
        RasterField should accept a positional verbose name argument.
        """
        self.assertEqual(
            RasterModel._meta.get_field("rast").verbose_name, "A Verbose Raster Name"
        )

    def test_all_gis_lookups_with_rasters(self):
        """
        Evaluate all possible lookups for all input combinations (i.e.
        raster-raster, raster-geom, geom-raster) and for projected and
        unprojected coordinate systems. This test just checks that the lookup
        can be called, but doesn't check if the result makes logical sense.
        """
        from django.contrib.gis.db.backends.postgis.operations import PostGISOperations

        # Create test raster and geom.
        rast = GDALRaster(json.loads(JSON_RASTER))
        stx_pnt = GEOSGeometry("POINT (-95.370401017314293 29.704867409475465)", 4326)
        stx_pnt.transform(3086)

        lookups = [
            (name, lookup)
            for name, lookup in BaseSpatialField.get_lookups().items()
            if issubclass(lookup, GISLookup)
        ]
        self.assertNotEqual(lookups, [], "No lookups found")
        # Loop through all the GIS lookups.
        for name, lookup in lookups:
            # Construct lookup filter strings.
            combo_keys = [
                field + name
                for field in [
                    "rast__",
                    "rast__",
                    "rastprojected__0__",
                    "rast__",
                    "rastprojected__",
                    "geom__",
                    "rast__",
                ]
            ]
            if issubclass(lookup, DistanceLookupBase):
                # Set lookup values for distance lookups.
                combo_values = [
                    (rast, 50, "spheroid"),
                    (rast, 0, 50, "spheroid"),
                    (rast, 0, D(km=1)),
                    (stx_pnt, 0, 500),
                    (stx_pnt, D(km=1000)),
                    (rast, 500),
                    (GDALRaster(json.loads(JSON_RASTER)), 500),
                ]
            elif name == "relate":
                # Set lookup values for the relate lookup.
                combo_values = [
                    (rast, "T*T***FF*"),
                    (rast, 0, "T*T***FF*"),
                    (rast, 0, "T*T***FF*"),
                    (stx_pnt, 0, "T*T***FF*"),
                    (stx_pnt, "T*T***FF*"),
                    (rast, "T*T***FF*"),
                    (GDALRaster(json.loads(JSON_RASTER)), "T*T***FF*"),
                ]
            elif name == "isvalid":
                # The isvalid lookup doesn't make sense for rasters.
                continue
            elif PostGISOperations.gis_operators[name].func:
                # Set lookup values for all function based operators.
                combo_values = [
                    rast,
                    (rast, 0),
                    (rast, 0),
                    (stx_pnt, 0),
                    stx_pnt,
                    rast,
                    GDALRaster(json.loads(JSON_RASTER)),
                ]
            else:
                # Override band lookup for these, as it's not supported.
                combo_keys[2] = "rastprojected__" + name
                # Set lookup values for all other operators.
                combo_values = [
                    rast,
                    None,
                    rast,
                    stx_pnt,
                    stx_pnt,
                    rast,
                    GDALRaster(json.loads(JSON_RASTER)),
                ]

            # Create query filter combinations.
            self.assertEqual(
                len(combo_keys),
                len(combo_values),
                "Number of lookup names and values should be the same",
            )
            combos = [x for x in zip(combo_keys, combo_values) if x[1]]
            self.assertEqual(
                [(n, x) for n, x in enumerate(combos) if x in combos[:n]],
                [],
                "There are repeated test lookups",
            )
            combos = [{k: v} for k, v in combos]

            for combo in combos:
                # Apply this query filter.
                qs = RasterModel.objects.filter(**combo)

                # Evaluate normal filter qs.
                self.assertIn(qs.count(), [0, 1])

            # Evaluate on conditional Q expressions.
            qs = RasterModel.objects.filter(Q(**combos[0]) & Q(**combos[1]))
            self.assertIn(qs.count(), [0, 1])

    def test_geometry_lookup_falls_back_to_default_max_geom_collections(self):
        def make_geom(depth):
            geom = "POINT(0 0)"
            for _ in range(depth):
                geom = f"GEOMETRYCOLLECTION({geom})"
            return geom

        msg = "WKT contains too many possible GeometryCollections."
        # RasterField has no max_geom_collections, so the module default
        # (patched here) applies. Under the limit parses; over it is rejected.
        with mock.patch("django.contrib.gis.db.models.fields.MAX_GEOM_COLLECTIONS", 5):
            self.assertEqual(RasterModel.objects.filter(rast=make_geom(4)).count(), 0)
            with self.assertRaisesMessage(ValueError, msg):
                RasterModel.objects.filter(rast=make_geom(6))

    def test_dwithin_gis_lookup_output_with_rasters(self):
        """
        Check the logical functionality of the dwithin lookup for different
        input parameters.
        """
        # Create test raster and geom.
        rast = GDALRaster(json.loads(JSON_RASTER))
        stx_pnt = GEOSGeometry("POINT (-95.370401017314293 29.704867409475465)", 4326)
        stx_pnt.transform(3086)

        # Filter raster with different lookup raster formats.
        qs = RasterModel.objects.filter(rastprojected__dwithin=(rast, D(km=1)))
        self.assertEqual(qs.count(), 1)

        # Filter in an unprojected coordinate system.
        qs = RasterModel.objects.filter(rast__dwithin=(rast, 40))
        self.assertEqual(qs.count(), 1)

        # Filter with band index transform.
        qs = RasterModel.objects.filter(rast__1__dwithin=(rast, 1, 40))
        self.assertEqual(qs.count(), 1)
        qs = RasterModel.objects.filter(rast__1__dwithin=(rast, 40))
        self.assertEqual(qs.count(), 1)
        qs = RasterModel.objects.filter(rast__dwithin=(rast, 1, 40))
        self.assertEqual(qs.count(), 1)

        # Filter raster by geom.
        qs = RasterModel.objects.filter(rast__dwithin=(stx_pnt, 500))
        self.assertEqual(qs.count(), 1)

        qs = RasterModel.objects.filter(rastprojected__dwithin=(stx_pnt, D(km=10000)))
        self.assertEqual(qs.count(), 1)

        qs = RasterModel.objects.filter(rast__dwithin=(stx_pnt, 5))
        self.assertEqual(qs.count(), 0)

        qs = RasterModel.objects.filter(rastprojected__dwithin=(stx_pnt, D(km=100)))
        self.assertEqual(qs.count(), 0)

        # Filter geom by raster.
        qs = RasterModel.objects.filter(geom__dwithin=(rast, 500))
        self.assertEqual(qs.count(), 1)

        # Filter through related model.
        qs = RasterRelatedModel.objects.filter(rastermodel__rast__dwithin=(rast, 40))
        self.assertEqual(qs.count(), 1)

        # Filter through related model with band index transform
        qs = RasterRelatedModel.objects.filter(rastermodel__rast__1__dwithin=(rast, 40))
        self.assertEqual(qs.count(), 1)

        # Filter through conditional statements.
        qs = RasterModel.objects.filter(
            Q(rast__dwithin=(rast, 40))
            & Q(rastprojected__dwithin=(stx_pnt, D(km=10000)))
        )
        self.assertEqual(qs.count(), 1)

        # Filter through different lookup.
        qs = RasterModel.objects.filter(rastprojected__bbcontains=rast)
        self.assertEqual(qs.count(), 1)

    def test_lookup_input_tuple_too_long(self):
        rast = GDALRaster(json.loads(JSON_RASTER))
        msg = "Tuple too long for lookup bbcontains."
        with self.assertRaisesMessage(ValueError, msg):
            RasterModel.objects.filter(rast__bbcontains=(rast, 1, 2))

    def test_lookup_input_band_not_allowed(self):
        rast = GDALRaster(json.loads(JSON_RASTER))
        qs = RasterModel.objects.filter(rast__bbcontains=(rast, 1))
        msg = "Band indices are not allowed for this operator, it works on bbox only."
        with self.assertRaisesMessage(ValueError, msg):
            qs.count()

    def test_lookup_invalid_band_rhs(self):
        rast = GDALRaster(json.loads(JSON_RASTER))
        qs = RasterModel.objects.filter(rast__contains=(rast, "evil"))
        msg = "Band index must be an integer, but got 'str'."
        with self.assertRaisesMessage(TypeError, msg):
            qs.count()

    def test_lookup_invalid_band_lhs(self):
        """
        Typical left-hand side usage is protected against non-integers, but for
        defense-in-depth purposes, construct custom lookups that evade the
        `int()` and `+ 1` checks in the lookups shipped by django.contrib.gis.
        """

        # Evade the int() call in RasterField.get_transform().
        class MyRasterBandTransform(RasterBandTransform):
            band_index = "evil"

            def process_band_indices(self, *args, **kwargs):
                self.band_lhs = self.lhs.band_index
                self.band_rhs, *self.rhs_params = self.rhs_params

        # Evade the `+ 1` call in BaseSpatialField.process_band_indices().
        ContainsLookup = RasterModel._meta.get_field("rast").get_lookup("contains")

        class MyContainsLookup(ContainsLookup):
            def process_band_indices(self, *args, **kwargs):
                self.band_lhs = self.lhs.band_index
                self.band_rhs, *self.rhs_params = self.rhs_params

        RasterField = RasterModel._meta.get_field("rast")
        RasterField.register_lookup(MyContainsLookup, "contains")
        self.addCleanup(RasterField.register_lookup, ContainsLookup, "contains")

        qs = RasterModel.objects.annotate(
            transformed=MyRasterBandTransform("rast")
        ).filter(transformed__contains=(F("transformed"), 1))
        msg = "Band index must be an integer, but got 'str'."
        with self.assertRaisesMessage(TypeError, msg):
            list(qs)

    def test_isvalid_lookup_with_raster_error(self):
        qs = RasterModel.objects.filter(rast__isvalid=True)
        msg = (
            "IsValid function requires a GeometryField in position 1, got RasterField."
        )
        with self.assertRaisesMessage(TypeError, msg):
            qs.count()

    def test_result_of_gis_lookup_with_rasters(self):
        # Point is in the interior
        qs = RasterModel.objects.filter(
            rast__contains=GEOSGeometry("POINT (-0.5 0.5)", 4326)
        )
        self.assertEqual(qs.count(), 1)
        # Point is in the exterior
        qs = RasterModel.objects.filter(
            rast__contains=GEOSGeometry("POINT (0.5 0.5)", 4326)
        )
        self.assertEqual(qs.count(), 0)
        # A point on the boundary is not contained properly
        qs = RasterModel.objects.filter(
            rast__contains_properly=GEOSGeometry("POINT (0 0)", 4326)
        )
        self.assertEqual(qs.count(), 0)
        # Raster is located left of the point
        qs = RasterModel.objects.filter(rast__left=GEOSGeometry("POINT (1 0)", 4326))
        self.assertEqual(qs.count(), 1)

    def test_lookup_with_raster_bbox(self):
        rast = GDALRaster(json.loads(JSON_RASTER))
        # Shift raster upward
        rast.origin.y = 2
        # The raster in the model is not strictly below
        qs = RasterModel.objects.filter(rast__strictly_below=rast)
        self.assertEqual(qs.count(), 0)
        # Shift raster further upward
        rast.origin.y = 6
        # The raster in the model is strictly below
        qs = RasterModel.objects.filter(rast__strictly_below=rast)
        self.assertEqual(qs.count(), 1)

    def test_lookup_with_polygonized_raster(self):
        rast = GDALRaster(json.loads(JSON_RASTER))
        # Move raster to overlap with the model point on the left side
        rast.origin.x = -95.37040 + 1
        rast.origin.y = 29.70486
        # Raster overlaps with point in model
        qs = RasterModel.objects.filter(geom__intersects=rast)
        self.assertEqual(qs.count(), 1)
        # Change left side of raster to be nodata values
        rast.bands[0].data(data=[0, 0, 0, 1, 1], shape=(5, 1))
        rast.bands[0].nodata_value = 0
        qs = RasterModel.objects.filter(geom__intersects=rast)
        # Raster does not overlap anymore after polygonization
        # where the nodata zone is not included.
        self.assertEqual(qs.count(), 0)

    def test_lookup_value_error(self):
        # Test with invalid string lookup parameter
        obj = "POINT()"
        msg = "Couldn't create spatial object from lookup value '%s'." % obj
        with self.assertRaisesMessage(ValueError, msg):
            RasterModel.objects.filter(geom__intersects=obj)

    def test_db_function_errors(self):
        """
        Errors are raised when using DB functions with raster content.
        """
        point = GEOSGeometry("SRID=3086;POINT (-697024.9213808845 683729.1705516104)")
        rast = GDALRaster(json.loads(JSON_RASTER))
        msg = "Distance function requires a geometric argument in position 2."
        with self.assertRaisesMessage(TypeError, msg):
            RasterModel.objects.annotate(distance_from_point=Distance("geom", rast))
        with self.assertRaisesMessage(TypeError, msg):
            RasterModel.objects.annotate(
                distance_from_point=Distance("rastprojected", rast)
            )
        msg = (
            "Distance function requires a GeometryField in position 1, got RasterField."
        )
        with self.assertRaisesMessage(TypeError, msg):
            RasterModel.objects.annotate(
                distance_from_point=Distance("rastprojected", point)
            ).count()

    def test_lhs_with_index_rhs_without_index(self):
        with CaptureQueriesContext(connection) as queries:
            RasterModel.objects.filter(
                rast__0__contains=GDALRaster(json.loads(JSON_RASTER))
            ).exists()
        # It's easier to check the indexes in the generated SQL than to write
        # tests that cover all index combinations.
        self.assertRegex(queries[-1]["sql"], r"WHERE ST_Contains\([^)]*, 1, [^)]*, 1\)")


class RasterFieldFormTest(SimpleTestCase):
    def test_raster_field_defaults_editable_false(self):
        RasterModelForm = modelform_factory(RasterModel, fields="__all__")
        self.assertNotIn("rast", RasterModelForm.base_fields)
        # Defined with editable=True, should implement validation.
        self.assertIn("rastprojected", RasterModelForm.base_fields)
