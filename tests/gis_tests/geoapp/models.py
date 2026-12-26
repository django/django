from django.contrib.gis.db import models
from django.contrib.gis.geos import Point

from ..utils import gisfield_may_be_null


class NamedModel(models.Model):
    name = models.CharField(max_length=30)

    class Meta:
        abstract = True

    def __str__(self):
        return self.name


class Country(NamedModel):
    mpoly = models.MultiPolygonField()  # SRID, by default, is 4326


class CountryWebMercator(NamedModel):
    mpoly = models.MultiPolygonField(srid=3857)


class City(NamedModel):
    point = models.PointField()

    class Meta:
        app_label = "geoapp"


# This is an inherited model from City
class PennsylvaniaCity(City):
    county = models.CharField(max_length=30)
    founded = models.DateTimeField(null=True)

    class Meta:
        app_label = "geoapp"


class State(NamedModel):
    poly = models.PolygonField(
        null=gisfield_may_be_null
    )  # Allowing NULL geometries here.

    class Meta:
        app_label = "geoapp"


class Track(NamedModel):
    line = models.LineStringField()


class MultiFields(NamedModel):
    city = models.ForeignKey(City, models.CASCADE)
    point = models.PointField()
    poly = models.PolygonField()


class UniqueTogetherModel(models.Model):
    city = models.CharField(max_length=30)
    point = models.PointField()

    class Meta:
        unique_together = ("city", "point")
        required_db_features = ["supports_geometry_field_unique_index"]


class Truth(models.Model):
    val = models.BooleanField(default=False)


class Feature(NamedModel):
    geom = models.GeometryField()


class ThreeDimensionalFeature(NamedModel):
    geom = models.GeometryField(dim=3)

    class Meta:
        required_db_features = {"supports_3d_storage"}


class MinusOneSRID(models.Model):
    geom = models.PointField(srid=-1)  # Minus one SRID.


class NoneSRID(models.Model):
    # srid=-1 is the documented way to express an unknown srid. This srid=None
    # usage is not supported, but it's being tested here to cover a regression.
    poly = models.PolygonField(srid=None, null=gisfield_may_be_null)

    class Meta:
        app_label = "geoapp"
        managed = False
        db_table = State._meta.db_table


class NonConcreteField(models.IntegerField):
    def db_type(self, connection):
        return None

    def get_attname_column(self):
        attname, column = super().get_attname_column()
        return attname, None


class NonConcreteModel(NamedModel):
    non_concrete = NonConcreteField()
    point = models.PointField(geography=True)


class ManyPointModel(NamedModel):
    point1 = models.PointField()
    point2 = models.PointField()
    point3 = models.PointField(srid=3857)


class PointDBDefaultModel(models.Model):
    # ExpressionWrapper() is needed because MySQL requires parentheses around
    # geometry defaults, which aren't added for literal values.
    point = models.PointField(
        db_default=models.ExpressionWrapper(
            models.Value(Point(5, 5, srid=4326), models.PointField()),
            output_field=models.PointField(),
        )
    )

    class Meta:
        required_db_features = {
            "supports_expression_defaults",
            "supports_geometry_field_db_default",
        }


class GeneratedPointModel(models.Model):
    point = models.PointField()
    generated = models.GeneratedField(
        expression=models.ExpressionWrapper(
            models.F("point"), output_field=models.PointField()
        ),
        output_field=models.PointField(),
        db_persist=True,
    )

    class Meta:
        required_db_features = {
            "supports_geometry_generated_field",
            "supports_stored_generated_columns",
        }


class Points(models.Model):
    geom = models.MultiPointField()


class Lines(models.Model):
    geom = models.MultiLineStringField()


class GeometryCollectionModel(models.Model):
    geom = models.GeometryCollectionField(max_geom_collections=5)
