from django.core.exceptions import FieldError
from django.db import models
from django.db.models import F
from django.test import SimpleTestCase
from django.test.utils import isolate_apps

from .models import Comment, User


class CompositeFieldOutputFieldTests(SimpleTestCase):
    def test_init_validation(self):
        msg = "CompositeField arguments must be Field instances, got str."
        with self.assertRaisesMessage(TypeError, msg):
            models.CompositeField("name", models.IntegerField(name="age"))
        msg = "CompositeField requires at least two fields"
        with self.assertRaisesMessage(ValueError, msg):
            models.CompositeField(models.CharField(name="name"))
        inner = models.CompositeField(
            models.TextField(name="key"),
            models.TextField(name="value"),
        )
        msg = "CompositeField cannot contain another CompositeField."
        with self.assertRaisesMessage(TypeError, msg):
            models.CompositeField(inner, models.IntegerField(name="number"))
        msg = "CompositeField fields must have a name."
        with self.assertRaisesMessage(ValueError, msg):
            models.CompositeField(models.IntegerField(), models.TextField())
        msg = "CompositeField field names must be unique."
        with self.assertRaisesMessage(ValueError, msg):
            models.CompositeField(
                models.IntegerField(name="value"),
                models.TextField(name="value"),
            )

    def test_fields(self):
        info = User.objects.values("email", "age").query.output_field
        email = User._meta.get_field("email")
        age = User._meta.get_field("age")

        self.assertEqual(
            [(path, type(field), field.name) for path, field in info.get_fields()],
            [
                (("email",), models.EmailField, "email"),
                (("age",), models.IntegerField, "age"),
            ],
        )
        self.assertIsNot(info.get_field("email"), email)
        self.assertIsNot(info.get_field("age"), age)
        with self.assertRaisesMessage(FieldError, "'missing' not found"):
            info.get_field("missing")

    def test_repr(self):
        info = User.objects.values("email", "age").query.output_field
        self.assertEqual(repr(info), "<CompositeField: email, age>")

    def test_fields_from_select(self):
        query = User.objects.all().query
        query.add_fields(["email", "age"])

        self.assertEqual(query.output_field.field_names, ("email", "age"))

    def test_empty_select(self):
        self.assertIsNone(User.objects.all().query.output_field)

    def test_single_field_select(self):
        output_field = User.objects.values("email").query.output_field

        self.assertIs(output_field, User._meta.get_field("email"))

    def test_null(self):
        self.assertIs(
            User.objects.values("email", "age").query.output_field.null,
            False,
        )
        self.assertIs(
            User.objects.values("organization", "age").query.output_field.null,
            True,
        )

    def test_fields_use_selected_names(self):
        output_field = (
            Comment.objects.annotate(score=models.Value(1), copy_text=F("text"))
            .values("score", "copy_text")
            .query.output_field
        )

        self.assertEqual(output_field.field_names, ("score", "copy_text"))
        self.assertEqual(
            [(field.name, field.db_column) for _, field in output_field.get_fields()],
            [("score", None), ("copy_text", None)],
        )
        self.assertEqual(Comment._meta.get_field("text").db_column, "comment_text")

    def test_fields_from_annotations(self):
        output_field = Comment.objects.annotate(
            score=models.Value(1), rank=models.Value(2)
        ).query.output_field
        self.assertEqual(output_field.field_names, ("score", "rank"))

    def test_clone(self):
        output_field = models.CompositeField(
            models.IntegerField(name="number"),
            models.TextField(name="key", db_column="item_key"),
            models.TextField(name="value"),
        )

        clone = output_field.clone()

        self.assertIsNot(clone, output_field)
        self.assertEqual(
            [
                (path, type(field), field.db_column)
                for path, field in clone.get_fields()
            ],
            [
                (("number",), models.IntegerField, None),
                (("key",), models.TextField, "item_key"),
                (("value",), models.TextField, None),
            ],
        )
        for path, field in output_field.get_fields():
            with self.subTest(path=path):
                self.assertIsNot(clone.get_field("__".join(path)), field)

    @isolate_apps("composite_field")
    def test_model_field_not_supported(self):
        msg = "CompositeField cannot be used as a model field."
        with self.assertRaisesMessage(TypeError, msg):

            class Profile(models.Model):
                info = models.CompositeField(
                    models.EmailField(name="email"),
                    models.IntegerField(name="age"),
                )

                class Meta:
                    app_label = "composite_field"
