from django.db import models
from django.utils import timezone


class RelatedModel(models.Model):
    simple = models.ForeignKey("SimpleModel", models.CASCADE, null=True)


class SimpleModel(models.Model):
    field = models.IntegerField()
    created = models.DateTimeField(default=timezone.now)


class ManyToManyModel(models.Model):
    simples = models.ManyToManyField("SimpleModel")


class InheritedModel(SimpleModel):
    extra = models.IntegerField()


class GeneratedModel(models.Model):
    value = models.IntegerField()
    doubled = models.GeneratedField(
        expression=models.F("value") * 2,
        output_field=models.IntegerField(),
        db_persist=True,
    )

    class Meta:
        required_db_features = {"supports_stored_generated_columns"}


class IncrementingField(models.IntegerField):
    def pre_save(self, model_instance, add):
        return super().pre_save(model_instance, add) + 1


class ExtensionModel(models.Model):
    field = IncrementingField()

    def save(self, **kwargs):
        self.field += 10
        return super().save(**kwargs)


def extension_on_delete(collector, field, sub_objs, using):
    models.CASCADE(collector, field, sub_objs, using)


class ExtensionRelation(models.Model):
    target = models.ForeignKey(ExtensionModel, on_delete=extension_on_delete)
