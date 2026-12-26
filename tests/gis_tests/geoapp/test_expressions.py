from django.contrib.gis.db.models import (
    F,
    GeometryField,
    PointField,
    Value,
    functions,
)
from django.contrib.gis.geos import Point, Polygon
from django.db import connection
from django.db.models import Case, Count, Min, Subquery, When
from django.db.models.expressions import DatabaseDefault
from django.test import TestCase, skipUnlessDBFeature

from .models import (
    City,
    GeneratedPointModel,
    ManyPointModel,
    MultiFields,
    PointDBDefaultModel,
)


class GeoExpressionsTests(TestCase):
    fixtures = ["geoapp_initial"]

    def test_geometry_value_annotation(self):
        p = Point(1, 1, srid=4326)
        point = City.objects.annotate(p=Value(p, GeometryField(srid=4326))).first().p
        self.assertEqual(point, p)

    @skipUnlessDBFeature("supports_transform")
    def test_geometry_value_annotation_different_srid(self):
        p = Point(1, 1, srid=32140)
        point = City.objects.annotate(p=Value(p, GeometryField(srid=4326))).first().p
        self.assertTrue(point.equals_exact(p.transform(4326, clone=True), 10**-5))
        self.assertEqual(point.srid, 4326)

    @skipUnlessDBFeature("supports_geography")
    def test_geography_value(self):
        p = Polygon(((1, 1), (1, 2), (2, 2), (2, 1), (1, 1)))
        area = (
            City.objects.annotate(
                a=functions.Area(Value(p, GeometryField(srid=4326, geography=True)))
            )
            .first()
            .a
        )
        self.assertAlmostEqual(area.sq_km, 12305.1, 0)

    def test_update_from_other_field(self):
        p1 = Point(1, 1, srid=4326)
        p2 = Point(2, 2, srid=4326)
        obj = ManyPointModel.objects.create(
            point1=p1,
            point2=p2,
            point3=p2.transform(3857, clone=True),
        )
        # Updating a point to a point of the same SRID.
        ManyPointModel.objects.filter(pk=obj.pk).update(point2=F("point1"))
        obj.refresh_from_db()
        self.assertEqual(obj.point2, p1)
        # Updating a point to a point with a different SRID.
        if connection.features.supports_transform:
            ManyPointModel.objects.filter(pk=obj.pk).update(point3=F("point1"))
            obj.refresh_from_db()
            self.assertTrue(
                obj.point3.equals_exact(p1.transform(3857, clone=True), 0.1)
            )

    @skipUnlessDBFeature("has_Distance_function")
    def test_multiple_annotation(self):
        multi_field = MultiFields.objects.create(
            point=Point(1, 1),
            city=City.objects.get(name="Houston"),
            poly=Polygon(((1, 1), (1, 2), (2, 2), (2, 1), (1, 1))),
        )
        qs = (
            City.objects.values("name")
            .order_by("name")
            .annotate(
                distance=Min(
                    functions.Distance("multifields__point", multi_field.city.point)
                ),
            )
            .annotate(count=Count("multifields"))
        )
        self.assertTrue(qs.first())

    @skipUnlessDBFeature("has_Translate_function")
    def test_update_with_expression(self):
        city = City.objects.create(point=Point(1, 1, srid=4326))
        City.objects.filter(pk=city.pk).update(point=functions.Translate("point", 1, 1))
        city.refresh_from_db()
        self.assertEqual(city.point, Point(2, 2, srid=4326))


class AssignExpressionTests(TestCase):
    """Expressions can be assigned to spatial fields on model instances."""

    @classmethod
    def setUpTestData(cls):
        cls.p1 = Point(1, 1, srid=4326)
        cls.p2 = Point(2, 2, srid=4326)
        cls.obj = ManyPointModel.objects.create(
            name="test",
            point1=cls.p1,
            point2=cls.p2,
            point3=Point(0, 0, srid=3857),
        )

    def assertSavedPoint(self, obj, field_name, expected):
        # Check the value set by save() before the one fetched by a new query.
        self.assertEqual(getattr(obj, field_name), expected)
        obj.refresh_from_db()
        self.assertEqual(getattr(obj, field_name), expected)

    def test_read_before_save(self):
        for expression in [
            F("point1"),
            Value(self.p1, PointField()),
            functions.Centroid("point1"),
        ]:
            with self.subTest(expression=expression):
                self.obj.point2 = expression
                self.assertIs(self.obj.point2, expression)

    def test_init(self):
        expression = F("point1")
        obj = ManyPointModel(point1=self.p1, point2=expression)
        self.assertIs(obj.point2, expression)

    def test_save_f(self):
        self.obj.point2 = F("point1")
        self.obj.save()
        self.assertSavedPoint(self.obj, "point2", self.p1)

    def test_save_value(self):
        point = Point(3, 3, srid=4326)
        self.obj.point2 = Value(point, PointField())
        self.obj.save()
        self.assertSavedPoint(self.obj, "point2", point)

    def test_save_case(self):
        self.obj.point2 = Case(
            When(name="test", then=F("point1")),
            default=F("point2"),
        )
        self.obj.save()
        self.assertSavedPoint(self.obj, "point2", self.p1)

    @skipUnlessDBFeature("has_Translate_function")
    def test_save_function(self):
        self.obj.point2 = functions.Translate("point1", 3, 4)
        self.obj.save()
        self.assertSavedPoint(self.obj, "point2", Point(4, 5, srid=4326))

    def test_save_multiple_fields(self):
        point = Point(3, 3, srid=4326)
        self.obj.point1 = F("point2")
        self.obj.point2 = Value(point, PointField())
        self.obj.save()
        self.assertEqual(self.obj.point1, self.p2)
        self.assertEqual(self.obj.point2, point)

    @skipUnlessDBFeature("supports_transform")
    def test_save_f_different_srid(self):
        self.obj.point3 = F("point1")
        self.obj.save()
        self.assertEqual(self.obj.point3.srid, 3857)
        self.assertTrue(
            self.obj.point3.equals_exact(self.p1.transform(3857, clone=True), 0.1)
        )

    def test_create(self):
        obj = ManyPointModel.objects.create(
            point1=self.p1,
            point2=Value(self.p2, PointField()),
            point3=Point(0, 0, srid=3857),
        )
        self.assertSavedPoint(obj, "point2", self.p2)

    def test_bulk_create(self):
        ManyPointModel.objects.bulk_create(
            ManyPointModel(
                point1=self.p1,
                point2=Value(point, PointField()),
                point3=Point(0, 0, srid=3857),
            )
            for point in [self.p1, self.p2]
        )
        self.assertCountEqual(
            ManyPointModel.objects.exclude(pk=self.obj.pk).values_list(
                "point2", flat=True
            ),
            [self.p1, self.p2],
        )

    def test_bulk_update(self):
        self.obj.point2 = F("point1")
        ManyPointModel.objects.bulk_update([self.obj], ["point2"])
        self.obj.refresh_from_db()
        self.assertEqual(self.obj.point2, self.p1)

    def test_subquery_not_allowed(self):
        msg = "Cannot set ManyPointModel SpatialProxy (POINT) with value of type"
        with self.assertRaisesMessage(TypeError, msg):
            self.obj.point2 = Subquery(ManyPointModel.objects.values("point1")[:1])

    @skipUnlessDBFeature(
        "supports_geometry_generated_field", "supports_stored_generated_columns"
    )
    def test_generated_field_create(self):
        obj = GeneratedPointModel.objects.create(point=self.p1)
        self.assertSavedPoint(obj, "generated", self.p1)

    def test_db_default_init(self):
        self.assertIsInstance(PointDBDefaultModel().point, DatabaseDefault)

    @skipUnlessDBFeature(
        "supports_expression_defaults", "supports_geometry_field_db_default"
    )
    def test_db_default_create(self):
        obj = PointDBDefaultModel.objects.create()
        self.assertSavedPoint(obj, "point", Point(5, 5, srid=4326))
