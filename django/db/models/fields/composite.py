import json
from functools import cached_property

from django.core import checks
from django.core.exceptions import FieldError
from django.db.models import NOT_PROVIDED, Field
from django.db.models.constants import LOOKUP_SEP
from django.db.models.expressions import ColPairs
from django.db.models.fields.tuple_lookups import (
    TupleExact,
    TupleGreaterThan,
    TupleGreaterThanOrEqual,
    TupleIn,
    TupleIsNull,
    TupleLessThan,
    TupleLessThanOrEqual,
)


class AttributeSetter:
    def __init__(self, name, value):
        setattr(self, name, value)


class CompositeAttribute:
    def __init__(self, field):
        self.field = field

    @property
    def attnames(self):
        return [field.attname for field in self.field.fields]

    def __get__(self, instance, cls=None):
        return tuple(getattr(instance, attname) for attname in self.attnames)

    def __set__(self, instance, values):
        attnames = self.attnames
        length = len(attnames)

        if values is None:
            values = (None,) * length

        if not isinstance(values, (list, tuple)):
            raise ValueError(f"{self.field.name!r} must be a list or a tuple.")
        if length != len(values):
            raise ValueError(f"{self.field.name!r} must have {length} elements.")

        for attname, value in zip(attnames, values):
            setattr(instance, attname, value)


class CompositeFieldBase(Field):
    is_composite = True

    def get_fields(self):
        for name, field in zip(self.field_names, self.fields, strict=True):
            path = tuple(name.split(LOOKUP_SEP))
            yield path, field

    def get_field(self, name):
        path = tuple(name.split(LOOKUP_SEP))
        for field_path, field in self.get_fields():
            if field_path == path:
                return field
        raise FieldError(f"{name!r} not found")


class CompositeField(CompositeFieldBase):
    def __init__(self, *fields):
        for field in fields:
            if not isinstance(field, Field):
                raise TypeError(
                    "CompositeField arguments must be Field instances, got "
                    f"{field.__class__.__name__}."
                )
            if isinstance(field, CompositeField):
                raise TypeError("CompositeField cannot contain another CompositeField.")
            if field.name is None:
                raise ValueError("CompositeField fields must have a name.")
            assert LOOKUP_SEP not in field.name

        self.field_names = tuple(field.name for field in fields)
        if len(set(self.field_names)) != len(self.field_names):
            raise ValueError("CompositeField field names must be unique.")
        self.fields = fields
        if len(self.fields) < 2:
            raise ValueError("CompositeField requires at least two fields")
        super().__init__(null=any(field.null for field in fields))

    def __repr__(self):
        return f"<{self.__class__.__qualname__}: {', '.join(self.field_names)}>"

    def contribute_to_class(self, cls, name, private_only=False):
        raise TypeError("CompositeField cannot be used as a model field.")

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        for field_name, field in zip(self.field_names, self.fields, strict=True):
            field = field.clone()
            field.name = field_name
            args.append(field)
        return name, path, args, kwargs


CompositeFieldBase.register_lookup(TupleExact)
CompositeFieldBase.register_lookup(TupleGreaterThan)
CompositeFieldBase.register_lookup(TupleGreaterThanOrEqual)
CompositeFieldBase.register_lookup(TupleLessThan)
CompositeFieldBase.register_lookup(TupleLessThanOrEqual)
CompositeFieldBase.register_lookup(TupleIn)
CompositeFieldBase.register_lookup(TupleIsNull)


class CompositePrimaryKey(CompositeFieldBase):
    descriptor_class = CompositeAttribute

    def __init__(self, *args, **kwargs):
        if (
            not args
            or not all(isinstance(field, str) for field in args)
            or len(set(args)) != len(args)
        ):
            raise ValueError("CompositePrimaryKey args must be unique strings.")
        if len(args) == 1:
            raise ValueError("CompositePrimaryKey must include at least two fields.")
        if kwargs.get("default", NOT_PROVIDED) is not NOT_PROVIDED:
            raise ValueError("CompositePrimaryKey cannot have a default.")
        if kwargs.get("db_default", NOT_PROVIDED) is not NOT_PROVIDED:
            raise ValueError("CompositePrimaryKey cannot have a database default.")
        if kwargs.get("db_column", None) is not None:
            raise ValueError("CompositePrimaryKey cannot have a db_column.")
        if kwargs.setdefault("editable", False):
            raise ValueError("CompositePrimaryKey cannot be editable.")
        if not kwargs.setdefault("primary_key", True):
            raise ValueError("CompositePrimaryKey must be a primary key.")
        if not kwargs.setdefault("blank", True):
            raise ValueError("CompositePrimaryKey must be blank.")

        self.field_names = args
        super().__init__(**kwargs)

    def deconstruct(self):
        # args is always [] so it can be ignored.
        name, path, _, kwargs = super().deconstruct()
        return name, path, self.field_names, kwargs

    @cached_property
    def fields(self):
        meta = self.model._meta
        return tuple(meta.get_field(field_name) for field_name in self.field_names)

    @cached_property
    def columns(self):
        return tuple(field.column for field in self.fields)

    def contribute_to_class(self, cls, name, private_only=False):
        super().contribute_to_class(cls, name, private_only=private_only)
        cls._meta.pk = self
        setattr(cls, self.attname, self.descriptor_class(self))

    def get_attname_column(self):
        return self.get_attname(), None

    def __iter__(self):
        return iter(self.fields)

    def __len__(self):
        return len(self.field_names)

    @cached_property
    def cached_col(self):
        return ColPairs(self.model._meta.db_table, self.fields, self.fields, self)

    def get_col(self, alias, output_field=None):
        if alias == self.model._meta.db_table and (
            output_field is None or output_field == self
        ):
            return self.cached_col

        return ColPairs(alias, self.fields, self.fields, output_field)

    def get_pk_value_on_save(self, instance):
        values = []

        for field in self.fields:
            value = field.value_from_object(instance)
            if value is None:
                value = field.get_pk_value_on_save(instance)
            values.append(value)

        return tuple(values)

    def _check_field_name(self):
        if self.name == "pk":
            return []
        return [
            checks.Error(
                "'CompositePrimaryKey' must be named 'pk'.",
                obj=self,
                id="fields.E013",
            )
        ]

    def value_to_string(self, obj):
        values = []
        vals = self.value_from_object(obj)
        for field, value in zip(self.fields, vals):
            obj = AttributeSetter(field.attname, value)
            values.append(field.value_to_string(obj))
        return json.dumps(values, ensure_ascii=False)

    def to_python(self, value):
        if isinstance(value, str):
            # Assume we're deserializing.
            vals = json.loads(value)
            value = [
                field.to_python(val)
                for field, val in zip(self.fields, vals, strict=True)
            ]
        return value


def unnest(fields):
    result = []

    for field in fields:
        if isinstance(field, CompositePrimaryKey):
            result.extend(field.fields)
        else:
            result.append(field)

    return result
