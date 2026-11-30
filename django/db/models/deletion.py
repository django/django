from collections import Counter, defaultdict
from functools import partial, reduce
from itertools import chain
from operator import attrgetter, or_

from django.db import IntegrityError, connections, models, transaction
from django.db.models import query_utils, signals, sql
from django.db.models.sql.constants import GET_ITERATOR_CHUNK_SIZE


class ProtectedError(IntegrityError):
    def __init__(self, msg, protected_objects):
        self.protected_objects = protected_objects
        super().__init__(msg, protected_objects)


class RestrictedError(IntegrityError):
    def __init__(self, msg, restricted_objects):
        self.restricted_objects = restricted_objects
        super().__init__(msg, restricted_objects)


def CASCADE(collector, field, sub_objs, using):
    collector.collect(
        sub_objs,
        source=field.remote_field.model,
        source_attr=field.name,
        nullable=field.null,
        fail_on_restricted=False,
    )
    if field.null and not connections[using].features.can_defer_constraint_checks:
        collector.add_field_update(field, None, sub_objs)


def PROTECT(collector, field, sub_objs, using):
    raise ProtectedError(
        "Cannot delete some instances of model '%s' because they are "
        "referenced through a protected foreign key: '%s.%s'"
        % (
            field.remote_field.model.__name__,
            sub_objs[0].__class__.__name__,
            field.name,
        ),
        sub_objs,
    )


def RESTRICT(collector, field, sub_objs, using):
    collector.add_restricted_objects(field, sub_objs)
    collector.add_dependency(field.remote_field.model, field.model)


def SET(value):
    if callable(value):

        def set_on_delete(collector, field, sub_objs, using):
            collector.add_field_update(field, value(), sub_objs)

    else:

        def set_on_delete(collector, field, sub_objs, using):
            collector.add_field_update(field, value, sub_objs)

        set_on_delete.lazy_sub_objs = True
        set_on_delete._native_set = True

    set_on_delete.deconstruct = lambda: ("django.db.models.SET", (value,), {})
    return set_on_delete


def SET_NULL(collector, field, sub_objs, using):
    collector.add_field_update(field, None, sub_objs)


SET_NULL.lazy_sub_objs = True


def SET_DEFAULT(collector, field, sub_objs, using):
    collector.add_field_update(field, field.get_default(), sub_objs)


def DO_NOTHING(collector, field, sub_objs, using):
    pass


class DatabaseOnDelete:
    def __init__(self, operation, name, forced_collector=None):
        self.operation = operation
        self.forced_collector = forced_collector
        self.__name__ = name

    __call__ = DO_NOTHING

    def on_delete_sql(self, schema_editor):
        return schema_editor.connection.ops.fk_on_delete_sql(self.operation)

    def __str__(self):
        return self.__name__


DB_CASCADE = DatabaseOnDelete("CASCADE", "DB_CASCADE", CASCADE)
DB_SET_DEFAULT = DatabaseOnDelete("SET DEFAULT", "DB_SET_DEFAULT")
DB_SET_NULL = DatabaseOnDelete("SET NULL", "DB_SET_NULL")

SKIP_COLLECTION = frozenset([DO_NOTHING, DB_CASCADE, DB_SET_DEFAULT, DB_SET_NULL])


def get_candidate_relations_to_delete(opts):
    # The candidate relations are the ones that come from N-1 and 1-1
    # relations. N-N  (i.e., many-to-many) relations aren't candidates for
    # deletion.
    return (
        f
        for f in opts.get_fields(include_hidden=True)
        if f.auto_created and not f.concrete and (f.one_to_one or f.one_to_many)
    )


class Collector:
    def __init__(self, using, origin=None, force_collection=False):
        self.using = using
        # A Model or QuerySet object.
        self.origin = origin
        # Force collecting objects for deletion on the Python-level.
        self.force_collection = force_collection
        # Initially, {model: {instances}}, later values become lists.
        self.data = defaultdict(set)
        # {(field, value): [instances, …]}
        self.field_updates = defaultdict(list)
        # {model: {field: {instances}}}
        self.restricted_objects = defaultdict(partial(defaultdict, set))
        # fast_deletes is a list of queryset-likes that can be deleted without
        # fetching the objects into memory.
        self.fast_deletes = []

        # Tracks deletion-order dependency for databases without transactions
        # or ability to defer constraint checks. Only concrete model classes
        # should be included, as the dependencies exist only between actual
        # database tables; proxy models are represented here by their concrete
        # parent.
        self.dependencies = defaultdict(set)  # {model: {models}}

    def add(self, objs, source=None, nullable=False, reverse_dependency=False):
        """
        Add 'objs' to the collection of objects to be deleted. If the call is
        the result of a cascade, 'source' should be the model that caused it,
        and 'nullable' should be set to True if the relation can be null.

        Return a list of all objects that were not already collected.
        """
        if not objs:
            return []
        new_objs = []
        model = objs[0].__class__
        instances = self.data[model]
        for obj in objs:
            if obj not in instances:
                new_objs.append(obj)
        instances.update(new_objs)
        # Nullable relationships can be ignored -- they are nulled out before
        # deleting, and therefore do not affect the order in which objects have
        # to be deleted.
        if source is not None and not nullable:
            self.add_dependency(source, model, reverse_dependency=reverse_dependency)
        return new_objs

    def add_dependency(self, model, dependency, reverse_dependency=False):
        if reverse_dependency:
            model, dependency = dependency, model
        self.dependencies[model._meta.concrete_model].add(
            dependency._meta.concrete_model
        )
        self.data.setdefault(dependency, self.data.default_factory())

    def add_field_update(self, field, value, objs):
        """
        Schedule a field update. 'objs' must be a homogeneous iterable
        collection of model instances (e.g. a QuerySet).
        """
        self.field_updates[field, value].append(objs)

    def add_restricted_objects(self, field, objs):
        if objs:
            model = objs[0].__class__
            self.restricted_objects[model][field].update(objs)

    def clear_restricted_objects_from_set(self, model, objs):
        if model in self.restricted_objects:
            self.restricted_objects[model] = {
                field: items - objs
                for field, items in self.restricted_objects[model].items()
            }

    def clear_restricted_objects_from_queryset(self, model, qs):
        if model in self.restricted_objects:
            objs = set(
                qs.filter(
                    pk__in=[
                        obj.pk
                        for objs in self.restricted_objects[model].values()
                        for obj in objs
                    ]
                )
            )
            self.clear_restricted_objects_from_set(model, objs)

    def _has_signal_listeners(self, model):
        return signals.pre_delete.has_listeners(
            model
        ) or signals.post_delete.has_listeners(model)

    def can_fast_delete(self, objs, from_field=None):
        """
        Determine if the objects in the given queryset-like or single object
        can be fast-deleted. This can be done if there are no cascades, no
        parents and no signal listeners for the object class.

        The 'from_field' tells where we are coming from - we need this to
        determine if the objects are in fact to be deleted. Allow also
        skipping parent -> child -> parent chain preventing fast delete of
        the child.
        """
        if self.force_collection:
            return False
        if from_field and from_field.remote_field.on_delete is not CASCADE:
            return False
        if hasattr(objs, "_meta"):
            model = objs._meta.model
        elif hasattr(objs, "model") and hasattr(objs, "_raw_delete"):
            model = objs.model
        else:
            return False
        if self._has_signal_listeners(model):
            return False
        # The use of from_field comes from the need to avoid cascade back to
        # parent when parent delete is cascading to child.
        opts = model._meta
        return (
            all(
                link == from_field
                for link in opts.concrete_model._meta.parents.values()
            )
            and
            # Foreign keys pointing to this model.
            all(
                related.field.remote_field.on_delete in SKIP_COLLECTION
                for related in get_candidate_relations_to_delete(opts)
            )
            and (
                # Something like generic foreign key.
                not any(
                    hasattr(field, "bulk_related_objects")
                    for field in opts.private_fields
                )
            )
        )

    def get_del_batches(self, objs, fields):
        """
        Return the objs in suitably sized batches for the used connection.
        """
        conn_batch_size = max(
            connections[self.using].ops.bulk_batch_size(fields, objs), 1
        )
        if len(objs) > conn_batch_size:
            return [
                objs[i : i + conn_batch_size]
                for i in range(0, len(objs), conn_batch_size)
            ]
        else:
            return [objs]

    def collect(
        self,
        objs,
        source=None,
        nullable=False,
        collect_related=True,
        source_attr=None,
        reverse_dependency=False,
        keep_parents=False,
        fail_on_restricted=True,
    ):
        """
        Add 'objs' to the collection of objects to be deleted as well as all
        parent instances. 'objs' must be a homogeneous iterable collection of
        model instances (e.g. a QuerySet). If 'collect_related' is True,
        related objects will be handled by their respective on_delete handler.

        If the call is the result of a cascade, 'source' should be the model
        that caused it and 'nullable' should be set to True, if the relation
        can be null.

        If 'reverse_dependency' is True, 'source' will be deleted before the
        current model, rather than after. (Needed for cascading to parent
        models, the one case in which the cascade follows the forwards
        direction of an FK rather than the reverse direction.)

        If 'keep_parents' is True, data of parent model's will be not deleted.

        If 'fail_on_restricted' is False, error won't be raised even if it's
        prohibited to delete such objects due to RESTRICT, that defers
        restricted object checking in recursive calls where the top-level call
        may need to collect more objects to determine whether restricted ones
        can be deleted.
        """
        steps = self._collect_steps(
            objs,
            source,
            nullable,
            collect_related,
            source_attr,
            reverse_dependency,
            keep_parents,
            fail_on_restricted,
        )
        for operation, args in steps:
            if operation == "fetch":
                continue
            if operation == "parents":
                objs, parent_objs, ptr = args
                parent_objs.extend(getattr(obj, ptr.name) for obj in objs)
            elif operation == "on_delete":
                handler, field, related, protected, key = args
                try:
                    handler(self, field, related, self.using)
                except ProtectedError as error:
                    protected[key] += error.protected_objects
            elif operation == "restricted":
                self.clear_restricted_objects_from_queryset(args.model, args)
            else:
                related, kwargs = args
                self.collect(related, **kwargs)

    def _collect_steps(
        self,
        objs,
        source=None,
        nullable=False,
        collect_related=True,
        source_attr=None,
        reverse_dependency=False,
        keep_parents=False,
        fail_on_restricted=True,
    ):
        if self.can_fast_delete(objs):
            self.fast_deletes.append(objs)
            return
        if isinstance(objs, models.QuerySet):
            yield "fetch", objs
        new_objs = self.add(
            objs, source, nullable, reverse_dependency=reverse_dependency
        )
        if not new_objs:
            return

        model = new_objs[0].__class__

        if not keep_parents:
            # Recursively collect concrete model's parent models, but not their
            # related objects. These will be found by meta.get_fields()
            concrete_model = model._meta.concrete_model
            for ptr in concrete_model._meta.parents.values():
                if ptr:
                    parent_objs = []
                    yield "parents", (new_objs, parent_objs, ptr)
                    yield "collect", (
                        parent_objs,
                        {
                            "source": model,
                            "source_attr": ptr.remote_field.related_name,
                            "collect_related": False,
                            "reverse_dependency": True,
                            "fail_on_restricted": False,
                        },
                    )
        if not collect_related:
            return

        model_fast_deletes = defaultdict(list)
        protected_objects = defaultdict(list)
        for related in get_candidate_relations_to_delete(model._meta):
            # Preserve parent reverse relationships if keep_parents=True.
            if (
                keep_parents
                and related.model._meta.concrete_model in model._meta.all_parents
            ):
                continue
            field = related.field
            on_delete = field.remote_field.on_delete
            if on_delete in SKIP_COLLECTION:
                if self.force_collection and (
                    forced_on_delete := getattr(on_delete, "forced_collector", None)
                ):
                    on_delete = forced_on_delete
                else:
                    continue
            related_model = related.related_model
            if self.can_fast_delete(related_model, from_field=field):
                model_fast_deletes[related_model].append(field)
                continue
            batches = self.get_del_batches(new_objs, [field])
            for batch in batches:
                sub_objs = self.related_objects(related_model, [field], batch)
                # Non-referenced fields can be deferred if no signal receivers
                # are connected for the related model as they'll never be
                # exposed to the user. Skip field deferring when some
                # relationships are select_related as interactions between both
                # features are hard to get right. This should only happen in
                # the rare cases where .related_objects is overridden anyway.
                if not (
                    sub_objs.query.select_related
                    or self._has_signal_listeners(related_model)
                ):
                    referenced_fields = set(
                        chain.from_iterable(
                            (rf.attname for rf in rel.field.foreign_related_fields)
                            for rel in get_candidate_relations_to_delete(
                                related_model._meta
                            )
                        )
                    )
                    referenced_fields.update(
                        ptr.attname
                        for ptr in related_model._meta.parents.values()
                        if ptr
                    )
                    sub_objs = sub_objs.only(*tuple(referenced_fields))
                lazy = getattr(on_delete, "lazy_sub_objs", False)
                if not lazy:
                    yield "fetch", sub_objs
                if lazy or sub_objs:
                    key = "'%s.%s'" % (field.model.__name__, field.name)
                    yield "on_delete", (
                        on_delete,
                        field,
                        sub_objs,
                        protected_objects,
                        key,
                    )
        if protected_objects:
            raise ProtectedError(
                "Cannot delete some instances of model %r because they are "
                "referenced through protected foreign keys: %s."
                % (
                    model.__name__,
                    ", ".join(protected_objects),
                ),
                set(chain.from_iterable(protected_objects.values())),
            )
        for related_model, related_fields in model_fast_deletes.items():
            batches = self.get_del_batches(new_objs, related_fields)
            for batch in batches:
                sub_objs = self.related_objects(related_model, related_fields, batch)
                self.fast_deletes.append(sub_objs)
        for field in model._meta.private_fields:
            if hasattr(field, "bulk_related_objects"):
                # It's something like generic foreign key.
                sub_objs = field.bulk_related_objects(new_objs, self.using)
                yield "collect", (
                    sub_objs,
                    {
                        "source": model,
                        "nullable": True,
                        "fail_on_restricted": False,
                    },
                )

        if fail_on_restricted:
            # Raise an error if collected restricted objects (RESTRICT) aren't
            # candidates for deletion also collected via CASCADE.
            for related_model, instances in self.data.items():
                self.clear_restricted_objects_from_set(related_model, instances)
            for qs in self.fast_deletes:
                yield "restricted", qs
            if self.restricted_objects.values():
                restricted_objects = defaultdict(list)
                for related_model, fields in self.restricted_objects.items():
                    for field, objs in fields.items():
                        if objs:
                            key = "'%s.%s'" % (related_model.__name__, field.name)
                            restricted_objects[key] += objs
                if restricted_objects:
                    raise RestrictedError(
                        "Cannot delete some instances of model %r because "
                        "they are referenced through restricted foreign keys: "
                        "%s."
                        % (
                            model.__name__,
                            ", ".join(restricted_objects),
                        ),
                        set(chain.from_iterable(restricted_objects.values())),
                    )

    def supports_native_delete(self, model):
        seen = set()
        pending = [model]
        while pending:
            model = pending.pop()
            if model in seen:
                continue
            seen.add(model)
            opts = model._meta
            manager = model._base_manager
            if (
                self._has_signal_listeners(model)
                or manager._queryset_class is not models.QuerySet
                or any(
                    hasattr(field, "bulk_related_objects")
                    for field in opts.private_fields
                )
                or not manager.all()._native_write_fields()
            ):
                return False
            pending.extend(opts.concrete_model._meta.parents)
            for related in get_candidate_relations_to_delete(opts):
                handler = related.field.remote_field.on_delete
                if handler in SKIP_COLLECTION:
                    continue
                if handler is SET_DEFAULT:
                    if related.field.has_default() and callable(related.field.default):
                        return False
                elif handler not in (
                    CASCADE,
                    PROTECT,
                    RESTRICT,
                    SET_NULL,
                ) and not getattr(handler, "_native_set", False):
                    return False
                pending.append(related.related_model)
        return True

    async def acollect(self, objs, **kwargs):
        for operation, args in self._collect_steps(objs, **kwargs):
            if operation == "fetch":
                await args._async_fetch_all()
            elif operation == "parents":
                objs, parent_objs, ptr = args
                for obj in objs:
                    if ptr.is_cached(obj):
                        parent = ptr.get_cached_value(obj)
                    else:
                        parent = await ptr.remote_field.model._base_manager.using(
                            self.using
                        ).aget(ptr.get_reverse_related_filter(obj))
                    parent_objs.append(parent)
            elif operation == "on_delete":
                handler, field, related, protected, key = args
                if handler is CASCADE:
                    await self.acollect(
                        related,
                        source=field.remote_field.model,
                        source_attr=field.name,
                        nullable=field.null,
                        fail_on_restricted=False,
                    )
                else:
                    try:
                        handler(self, field, related, self.using)
                    except ProtectedError as error:
                        protected[key] += error.protected_objects
            elif operation == "restricted":
                restricted = self.restricted_objects.get(args.model)
                if restricted:
                    pks = {obj.pk for objs in restricted.values() for obj in objs}
                    if pks:
                        matches = {obj async for obj in args.filter(pk__in=pks)}
                        self.clear_restricted_objects_from_set(args.model, matches)
            else:
                related, kwargs = args
                await self.acollect(related, **kwargs)

    async def adelete(self):
        if len(self.data) == 1:
            model, instances = next(iter(self.data.items()))
            if len(instances) == 1:
                instance = next(iter(instances))
                if self.can_fast_delete(instance):
                    query = sql.DeleteQuery(model)
                    query.add_filter("pk", instance.pk)
                    count = await query.get_compiler(self.using)._async_row_count() or 0
                    return count, {model._meta.label: count}
        for model, instances in self.data.items():
            self.data[model] = sorted(instances, key=attrgetter("pk"))
        self.sort()
        counts = Counter()
        for queryset in self.fast_deletes:
            count = await queryset._async_raw_delete(self.using)
            if count:
                counts[queryset.model._meta.label] += count
        for (field, value), groups in self.field_updates.items():
            querysets = []
            objs = []
            for group in groups:
                if isinstance(group, models.QuerySet) and group._result_cache is None:
                    querysets.append(group)
                else:
                    objs.extend(group)
            if querysets:
                await reduce(or_, querysets).aupdate(**{field.name: value})
            if objs:
                await type(objs[0])._base_manager.using(self.using).filter(
                    pk__in={obj.pk for obj in objs}
                ).aupdate(**{field.name: value})
        for model, instances in self.data.items():
            pks = [obj.pk for obj in reversed(instances)]
            for offset in range(0, len(pks), GET_ITERATOR_CHUNK_SIZE):
                query = sql.DeleteQuery(model)
                query.add_filter(
                    "pk__in", pks[offset : offset + GET_ITERATOR_CHUNK_SIZE]
                )
                count = await query.get_compiler(self.using)._async_row_count()
                if count:
                    counts[model._meta.label] += count
        return sum(counts.values()), dict(counts)

    def clear_deleted_pks(self):
        for model, instances in self.data.items():
            for instance in instances:
                setattr(instance, model._meta.pk.attname, None)

    def related_objects(self, related_model, related_fields, objs):
        """
        Get a QuerySet of the related model to objs via related fields.
        """
        predicate = query_utils.Q.create(
            [(f"{related_field.name}__in", objs) for related_field in related_fields],
            connector=query_utils.Q.OR,
        )
        return related_model._base_manager.using(self.using).filter(predicate)

    def instances_with_model(self):
        for model, instances in self.data.items():
            for obj in instances:
                yield model, obj

    def sort(self):
        sorted_models = []
        concrete_models = set()
        models = list(self.data)
        while len(sorted_models) < len(models):
            found = False
            for model in models:
                if model in sorted_models:
                    continue
                dependencies = self.dependencies.get(model._meta.concrete_model)
                if not (dependencies and dependencies.difference(concrete_models)):
                    sorted_models.append(model)
                    concrete_models.add(model._meta.concrete_model)
                    found = True
            if not found:
                return
        self.data = {model: self.data[model] for model in sorted_models}

    def delete(self):
        # sort instance collections
        for model, instances in self.data.items():
            self.data[model] = sorted(instances, key=attrgetter("pk"))

        # if possible, bring the models in an order suitable for databases that
        # don't support transactions or cannot defer constraint checks until
        # the end of a transaction.
        self.sort()
        # number of objects deleted for each model label
        deleted_counter = Counter()

        # Optimize for the case with a single obj and no dependencies
        if len(self.data) == 1 and len(instances) == 1:
            instance = list(instances)[0]
            if self.can_fast_delete(instance):
                with transaction.mark_for_rollback_on_error(self.using):
                    count = sql.DeleteQuery(model).delete_batch(
                        [instance.pk], self.using
                    )
                setattr(instance, model._meta.pk.attname, None)
                return count, {model._meta.label: count}

        with transaction.atomic(using=self.using, savepoint=False):
            # send pre_delete signals
            for model, obj in self.instances_with_model():
                if not model._meta.auto_created:
                    signals.pre_delete.send(
                        sender=model,
                        instance=obj,
                        using=self.using,
                        origin=self.origin,
                    )

            # fast deletes
            for qs in self.fast_deletes:
                count = qs._raw_delete(using=self.using)
                if count:
                    deleted_counter[qs.model._meta.label] += count

            # update fields
            for (field, value), instances_list in self.field_updates.items():
                updates = []
                objs = []
                for instances in instances_list:
                    if (
                        isinstance(instances, models.QuerySet)
                        and instances._result_cache is None
                    ):
                        updates.append(instances)
                    else:
                        objs.extend(instances)
                if updates:
                    combined_updates = reduce(or_, updates)
                    combined_updates.update(**{field.name: value})
                if objs:
                    model = objs[0].__class__
                    query = sql.UpdateQuery(model)
                    query.update_batch(
                        list({obj.pk for obj in objs}), {field.name: value}, self.using
                    )

            # reverse instance collections
            for instances in self.data.values():
                instances.reverse()

            # delete instances
            for model, instances in self.data.items():
                query = sql.DeleteQuery(model)
                pk_list = [obj.pk for obj in instances]
                count = query.delete_batch(pk_list, self.using)
                if count:
                    deleted_counter[model._meta.label] += count

                if not model._meta.auto_created:
                    for obj in instances:
                        signals.post_delete.send(
                            sender=model,
                            instance=obj,
                            using=self.using,
                            origin=self.origin,
                        )

        self.clear_deleted_pks()
        return sum(deleted_counter.values()), dict(deleted_counter)
