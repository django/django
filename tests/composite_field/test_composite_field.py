from operator import itemgetter

from django.core.exceptions import FieldError
from django.db import connection, models
from django.db.models import (
    Count,
    Exists,
    F,
    Max,
    OuterRef,
    Q,
    Subquery,
)
from django.db.models.functions import Upper
from django.test import SimpleTestCase, TestCase, skipUnlessDBFeature
from django.test.utils import isolate_apps, register_lookup

from .models import (
    BugReport,
    Comment,
    Organization,
    Post,
    Project,
    Task,
    User,
    Workspace,
)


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


class CompositeSubqueryTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.acme = Organization.objects.create(name="Acme", slug="acme")
        cls.beta = Organization.objects.create(name="Beta", slug="beta")

        cls.ada = User.objects.create(
            name="Ada",
            email="ada@example.com",
            age=34,
            organization=cls.acme,
        )
        cls.bob = User.objects.create(
            name="Bob",
            email="bob@example.com",
            age=28,
            organization=cls.acme,
        )

        cls.core = Workspace.objects.create(
            organization=cls.acme, owner=cls.ada, name="Core"
        )
        cls.labs = Workspace.objects.create(
            organization=cls.beta, owner=cls.ada, name="Labs"
        )

        cls.auth = Project.objects.create(
            workspace=cls.core, owner=cls.ada, title="Authentication", code="AUTH"
        )
        cls.reports = Project.objects.create(
            workspace=cls.labs, owner=cls.ada, title="Reports", code="RPT"
        )

        cls.login = Task.objects.create(
            project=cls.auth,
            assignee=cls.bob,
            name="Login flow",
            status="open",
        )
        cls.export = Task.objects.create(
            project=cls.reports, assignee=None, name="Export CSV", status="blocked"
        )

        cls.crash_report = BugReport.objects.create(
            task=cls.login,
            reporter=cls.bob,
            description="Login crash",
            severity_level=3,
        )
        cls.missing_export_report = BugReport.objects.create(
            task=cls.export,
            reporter=None,
            description="Export missing rows",
            severity_level=2,
        )

        cls.welcome_post = Post.objects.create(
            user=cls.ada, title="Welcome", body="Hello"
        )
        cls.duplicate_welcome_post = Post.objects.create(
            user=cls.bob, title="Welcome", body="Hello"
        )
        cls.comment = Comment.objects.create(
            post=cls.welcome_post,
            user=cls.ada,
            text="First comment",
        )


class CompositeFieldTests(CompositeSubqueryTestCase):

    def test_aggregate_composite_subquery_column(self):
        info = User.objects.values("email", "age")
        result = (
            Project.objects.filter(pk=self.auth.pk)
            .alias(info=info)
            .aggregate(max_age=Max("info__age"))
        )

        self.assertEqual(result, {"max_age": self.ada.age})

    def test_composite_subquery_alias_requires_explicit_fields(self):
        post_info = Post.objects.values()
        msg = (
            "Multi-column subqueries assigned with alias() must use values() with "
            "explicit field names."
        )
        with self.assertRaisesMessage(ValueError, msg):
            User.objects.alias(post_info=post_info)

    def test_composite_subquery_alias_annotation_db_column(self):
        comment_info = (
            Comment.objects.filter(pk=self.comment.pk)
            .annotate(content=F("text"), score=models.Value(1))
            .values("content", "score")[:1]
        )
        comments = (
            User.objects.filter(pk=self.ada.pk)
            .alias(comment_info=comment_info)
            .values_list("comment_info__content", "comment_info__score")
        )

        self.assertSequenceEqual(comments, [(self.comment.text, 1)])

    def test_composite_subquery_alias_union_db_column(self):
        comment_info = (
            Comment.objects.filter(pk=self.comment.pk)
            .values("post", "user", "text")
            .union(Comment.objects.filter(pk=-1).values("post", "user", "text"))[:1]
        )
        comments = (
            User.objects.filter(pk=self.ada.pk)
            .alias(comment_info=comment_info)
            .values_list("comment_info__text", flat=True)
        )

        self.assertSequenceEqual(comments, [self.comment.text])

    def test_composite_subquery_alias_or_preserves_outer_rows(self):
        missing_project = Project.objects.filter(pk=-1).values("pk", "code")
        projects = (
            Project.objects.alias(project_info=missing_project)
            .filter(Q(pk=F("project_info__pk"), title="Authentication") | Q(code="RPT"))
            .values_list("code", flat=True)
        )

        self.assertSequenceEqual(projects, ["RPT"])

    def test_composite_subquery_alias_filter_uses_cross_join(self):
        project_info = Project.objects.values("code", "title")[:1]
        projects = Project.objects.alias(project_info=project_info).filter(
            project_info__code="AUTH"
        )

        self.assertIn("CROSS JOIN", str(projects.query))

    def test_exclude_outer_field_comparison_with_empty_composite_subquery(self):
        missing_project = Project.objects.filter(pk=-1).values("pk", "code")
        projects = (
            Project.objects.alias(project_info=missing_project)
            .exclude(pk=F("project_info__pk"), title="Authentication")
            .order_by("pk")
            .values_list("code", flat=True)
        )

        self.assertSequenceEqual(projects, ["AUTH", "RPT"])

    def test_exclude_wrapped_field_from_empty_composite_subquery(self):
        missing_user = User.objects.filter(pk=-1).values("age", "email")
        users = (
            User.objects.alias(user_info=missing_user)
            .exclude(age=F("user_info__age") + 1)
            .order_by("pk")
            .values_list("name", flat=True)
        )

        self.assertSequenceEqual(users, ["Ada", "Bob"])

    def test_exclude_outer_field_comparison_with_composite_subquery(self):
        project_info = Project.objects.filter(pk=self.auth.pk).values("pk", "code")
        projects = (
            Project.objects.alias(project_info=project_info)
            .exclude(pk=F("project_info__pk"))
            .order_by("pk")
            .values_list("code", flat=True)
        )

        self.assertSequenceEqual(projects, ["RPT"])

    def test_single_column_subquery_keeps_scalar_behavior(self):
        first_title = (
            Post.objects.filter(user=self.ada).order_by("pk").values("title")[:1]
        )
        profile = (
            User.objects.filter(pk=self.ada.pk)
            .annotate(first_title=first_title)
            .values("name", "first_title")
        )

        self.assertSequenceEqual(
            profile,
            [{"name": "Ada", "first_title": "Welcome"}],
        )
        self.assertNotIn("JOIN (", str(profile.query))

    def test_single_column_subquery_alias_allows_lookup_separator(self):
        first_title = (
            Post.objects.filter(user=self.ada).order_by("pk").values("title")[:1]
        )
        profile = (
            User.objects.filter(pk=self.ada.pk)
            .alias(first__title=first_title)
            .annotate(first_title=F("first__title"))
            .values("name", "first_title")
        )

        self.assertSequenceEqual(
            profile,
            [{"name": "Ada", "first_title": "Welcome"}],
        )

    def test_composite_subquery_annotation_not_supported(self):
        first_post = (
            Post.objects.filter(user=self.ada)
            .order_by("pk")
            .values("title", "body")[:1]
        )
        profile = User.objects.filter(pk=self.ada.pk).annotate(info=first_post)

        msg = "Selecting a multi-column subquery as an annotation is not supported."
        with self.assertRaisesMessage(NotImplementedError, msg):
            list(profile)

    def test_composite_subquery_alias_whole_annotation_not_supported(self):
        first_post = (
            Post.objects.filter(user=self.ada)
            .order_by("pk")
            .values("title", "body")[:1]
        )
        profile = (
            User.objects.filter(pk=self.ada.pk)
            .alias(info=first_post)
            .annotate(info=F("info"))
        )

        msg = "Selecting a multi-column subquery as an annotation is not supported."
        with self.assertRaisesMessage(NotImplementedError, msg):
            list(profile)

    def test_composite_subquery_alias_whole_expression_not_supported(self):
        first_post = (
            Post.objects.filter(user=self.ada)
            .order_by("pk")
            .values("title", "body")[:1]
        )

        msg = "Upper expression does not support composite expressions."
        with self.assertRaisesMessage(ValueError, msg):
            User.objects.alias(info=first_post).annotate(value=Upper(F("info")))

    def test_composite_subquery_alias_rejects_lookup_separator(self):
        first_post = (
            Post.objects.filter(user=self.ada)
            .order_by("pk")
            .values("title", "body")[:1]
        )

        msg = (
            "Multi-column subquery alias 'first__post' cannot contain the lookup "
            "separator '__'."
        )
        with self.assertRaisesMessage(ValueError, msg):
            User.objects.alias(first__post=first_post)

    def test_composite_subquery_scalar_output_field(self):
        first_post = Post.objects.filter(pk=self.welcome_post.pk).values(
            "title", "body"
        )
        msg = "A multi-column Subquery cannot use a scalar output_field."
        with self.assertRaisesMessage(ValueError, msg):
            User.objects.alias(
                first_post=Subquery(first_post, output_field=models.CharField())
            )

    def test_exists_alias_allows_lookup_separator(self):
        first_post = Post.objects.filter(user=self.ada, title="Welcome")
        profile = (
            User.objects.filter(pk=self.ada.pk)
            .alias(has__post=Exists(first_post))
            .annotate(has_post=F("has__post"))
            .values("name", "has_post")
        )

        self.assertSequenceEqual(
            profile,
            [{"name": "Ada", "has_post": True}],
        )

    def test_custom_subquery_template_allows_lookup_separator(self):
        posts = Post.objects.filter(user=self.ada).values("title", "body")
        users = (
            User.objects.filter(pk=self.ada.pk)
            .alias(
                has__post=Subquery(
                    posts,
                    template="CASE WHEN EXISTS(%(subquery)s) THEN 1 ELSE 0 END",
                    output_field=models.IntegerField(),
                )
            )
            .filter(has__post=1)
            .values_list("name", flat=True)
        )

        self.assertSequenceEqual(users, ["Ada"])

    def test_composite_subquery_alias_direct_fields(self):
        first_post = (
            Post.objects.filter(user=self.ada)
            .order_by("pk")
            .values("title", "body")[:1]
        )

        profile = (
            User.objects.filter(pk=self.ada.pk)
            .alias(first_post=first_post)
            .values("name", "first_post__title", "first_post__body")
        )

        self.assertSequenceEqual(
            profile,
            [
                {
                    "name": "Ada",
                    "first_post__title": "Welcome",
                    "first_post__body": "Hello",
                }
            ],
        )

    def test_composite_subquery_alias_filter(self):
        project = self.auth
        highest_priority_bug = (
            BugReport.objects.filter(task__project=project)
            .order_by("-severity_level", "pk")
            .values("description", "severity_level")[:1]
        )

        projects = (
            Project.objects.filter(pk=project.pk)
            .alias(priority_bug=highest_priority_bug)
            .filter(priority_bug__severity_level__gte=3)
            .values(
                "code",
                "priority_bug__description",
                "priority_bug__severity_level",
            )
        )

        self.assertSequenceEqual(
            projects,
            [
                {
                    "code": "AUTH",
                    "priority_bug__description": "Login crash",
                    "priority_bug__severity_level": 3,
                }
            ],
        )

    def test_composite_subquery_alias_outer_field_comparison(self):
        ranked_posts = Post.objects.annotate(
            rank=models.Case(
                models.When(user=self.ada, then=2),
                default=1,
                output_field=models.IntegerField(),
            )
        ).values("pk", "rank")
        posts = (
            Post.objects.alias(ranked=ranked_posts)
            .filter(pk__in=F("ranked__pk"))
            .annotate(rank=F("ranked__rank"))
            .order_by("-ranked__rank", "pk")
            .values_list("pk", "rank")
        )

        self.assertQuerySetEqual(
            posts,
            [
                (self.welcome_post.pk, 2),
                (self.duplicate_welcome_post.pk, 1),
            ],
        )

    def test_composite_subquery_alias_preserves_outer_row_when_inner_is_empty(self):
        project = self.auth
        critical_bug = (
            BugReport.objects.filter(
                task__project=project,
                severity_level__gte=4,
            )
            .order_by("-severity_level", "pk")
            .values("description", "severity_level")[:1]
        )

        projects = (
            Project.objects.filter(pk=project.pk)
            .alias(critical_bug=critical_bug)
            .values(
                "code",
                "critical_bug__description",
                "critical_bug__severity_level",
            )
        )
        self.assertSequenceEqual(
            projects,
            [
                {
                    "code": "AUTH",
                    "critical_bug__description": (
                        ""
                        if connection.features.interprets_empty_strings_as_nulls
                        else None
                    ),
                    "critical_bug__severity_level": None,
                }
            ],
        )

    def test_composite_subquery_alias_implicit_exact_filter(self):
        first_post = (
            Post.objects.filter(user=self.ada)
            .order_by("pk")
            .values("title", "body")[:1]
        )
        profile = User.objects.filter(pk=self.ada.pk).alias(first_post=first_post)

        self.assertSequenceEqual(
            profile.filter(first_post__title="Welcome").values(
                "name", "first_post__title"
            ),
            [{"name": "Ada", "first_post__title": "Welcome"}],
        )
        self.assertSequenceEqual(
            profile.filter(first_post__title="Missing post"),
            [],
        )

    def test_composite_subquery_alias_reuses_join(self):
        project = self.auth
        highest_priority_bug = (
            BugReport.objects.filter(task__project=project)
            .order_by("-severity_level", "pk")
            .values("description", "severity_level")[:1]
        )
        projects = (
            Project.objects.filter(pk=project.pk)
            .alias(priority_bug=highest_priority_bug)
            .filter(priority_bug__severity_level__gte=3)
            .values(
                "priority_bug__description",
                "priority_bug__severity_level",
            )
        )

        sql = str(projects.query)
        self.assertEqual(
            sql.lower().count(BugReport._meta.db_table.lower()),
            1,
        )

    def test_composite_subquery_alias_inner_ordering(self):
        project = self.auth
        BugReport.objects.create(
            task=self.login,
            reporter=self.bob,
            description="Account takeover",
            severity_level=5,
        )
        highest_priority_bug = (
            BugReport.objects.filter(task__project=project)
            .order_by("-severity_level", "pk")
            .values("description", "severity_level")[:1]
        )
        projects = (
            Project.objects.filter(pk=project.pk)
            .alias(priority_bug=highest_priority_bug)
            .values(
                "code",
                "priority_bug__description",
                "priority_bug__severity_level",
            )
        )

        self.assertQuerySetEqual(
            projects,
            [5],
            transform=itemgetter("priority_bug__severity_level"),
        )

    def test_composite_subquery_alias_outer_ordering(self):
        project = self.auth
        BugReport.objects.create(
            task=self.login,
            reporter=self.bob,
            description="Minor alignment issue",
            severity_level=1,
        )
        project_bugs = BugReport.objects.filter(task__project=project).values(
            "description", "severity_level"
        )
        projects_with_ordering_column = (
            Project.objects.filter(pk=project.pk)
            .alias(project_bug=project_bugs)
            .order_by("-project_bug__severity_level")
            .values(
                "code",
                "project_bug__description",
                "project_bug__severity_level",
            )
        )

        self.assertQuerySetEqual(
            projects_with_ordering_column,
            [3, 1],
            transform=itemgetter("project_bug__severity_level"),
        )

        projects_without_ordering_column = (
            Project.objects.filter(pk=project.pk)
            .alias(project_bug=project_bugs)
            .order_by("-project_bug__severity_level")
            .values(
                "code",
                "project_bug__description",
            )
        )

        self.assertQuerySetEqual(
            projects_without_ordering_column,
            ["Login crash", "Minor alignment issue"],
            transform=itemgetter("project_bug__description"),
        )

        # Keep the derived-table join used for ordering even when none of its
        # columns are selected.
        projects_without_derived_columns = (
            Project.objects.filter(pk=project.pk)
            .alias(project_bug=project_bugs)
            .order_by("-project_bug__severity_level")
            .values("code")
        )
        self.assertQuerySetEqual(
            projects_without_derived_columns,
            ["AUTH", "AUTH"],
            transform=itemgetter("code"),
        )

    def test_composite_subquery_alias_outer_ordering_column_transform(self):
        BugReport.objects.bulk_create(
            [
                BugReport(
                    task=self.login,
                    reporter=self.bob,
                    description="Alpha",
                ),
                BugReport(
                    task=self.login,
                    reporter=self.bob,
                    description="beta",
                ),
            ]
        )
        project_bugs = BugReport.objects.filter(task__project=self.auth).values(
            "description", "severity_level"
        )
        projects = Project.objects.filter(pk=self.auth.pk).alias(
            project_bug=project_bugs
        )

        with register_lookup(models.CharField, Upper):
            descriptions = projects.order_by(
                "project_bug__description__upper"
            ).values_list("project_bug__description", flat=True)
            self.assertSequenceEqual(descriptions, ["Alpha", "beta", "Login crash"])

    def test_composite_subquery_alias_outer_ordering_expression(self):
        BugReport.objects.create(
            task=self.login,
            reporter=self.bob,
            description="Minor alignment issue",
            severity_level=1,
        )
        project_bugs = BugReport.objects.filter(task__project=self.auth).values(
            "description", "severity_level"
        )
        descriptions = (
            Project.objects.filter(pk=self.auth.pk)
            .alias(project_bug=project_bugs)
            .order_by(F("project_bug__severity_level").desc())
            .values_list("project_bug__description", flat=True)
        )

        self.assertSequenceEqual(
            descriptions,
            ["Login crash", "Minor alignment issue"],
        )

    def test_composite_subquery_alias_outer_ordering_lifecycle(self):
        BugReport.objects.create(
            task=self.login,
            reporter=self.bob,
            description="Minor alignment issue",
            severity_level=1,
        )
        project_bugs = BugReport.objects.filter(task__project=self.auth).values(
            "description", "severity_level"
        )
        projects = (
            Project.objects.filter(pk=self.auth.pk)
            .alias(project_bug=project_bugs)
            .values_list("code", flat=True)
            .order_by("-project_bug__severity_level")
        )

        # Recompiling must reuse the table-source join added while resolving
        # ordering.
        sql = str(projects.query)
        self.assertEqual(str(projects.query), sql)
        self.assertEqual(sql.lower().count(BugReport._meta.db_table.lower()), 1)
        self.assertSequenceEqual(projects, ["AUTH", "AUTH"])
        self.assertSequenceEqual(projects.order_by(), ["AUTH"])

    def test_composite_subquery_alias_outer_ordering_tuple_transform(self):
        project_bugs = BugReport.objects.filter(task__project=self.auth).values(
            "description", "severity_level"
        )
        projects = Project.objects.filter(pk=self.auth.pk).alias(
            project_bug=project_bugs
        )

        msg = "Unsupported lookup 'upper' for CompositeField"
        with (
            register_lookup(models.CharField, Upper),
            self.assertRaisesMessage(FieldError, msg),
        ):
            str(projects.order_by("project_bug__upper").query)

    def test_composite_subquery_alias_outer_ordering_invalid_field(self):
        project_bugs = BugReport.objects.filter(task__project=self.auth).values(
            "description", "severity_level"
        )
        projects = Project.objects.filter(pk=self.auth.pk).alias(
            project_bug=project_bugs
        )

        msg = "Unsupported lookup 'does_not_exist' for CompositeField"
        with self.assertRaisesMessage(FieldError, msg):
            str(projects.order_by("project_bug__does_not_exist").query)

    def test_composite_subquery_alias_union_outer_ordering(self):
        auth_bugs = BugReport.objects.filter(task__project=self.auth).values(
            "description", "severity_level"
        )
        report_bugs = BugReport.objects.filter(task__project=self.reports).values(
            "description", "severity_level"
        )
        auth = Project.objects.filter(pk=self.auth.pk).alias(project_bug=auth_bugs)
        reports = Project.objects.filter(pk=self.reports.pk).alias(
            project_bug=report_bugs
        )
        projects = auth.union(reports).values_list(
            "code", "project_bug__severity_level"
        )
        expected = [("RPT", 2), ("AUTH", 3)]

        for ordering in (
            "project_bug__severity_level",
            F("project_bug__severity_level"),
        ):
            with self.subTest(ordering=ordering):
                self.assertSequenceEqual(projects.order_by(ordering), expected)

    def test_composite_subquery_alias_union_outer_ordering_unselected_column(self):
        auth_bugs = BugReport.objects.filter(task__project=self.auth).values(
            "description", "severity_level"
        )
        report_bugs = BugReport.objects.filter(task__project=self.reports).values(
            "description", "severity_level"
        )
        auth = Project.objects.filter(pk=self.auth.pk).alias(project_bug=auth_bugs)
        reports = Project.objects.filter(pk=self.reports.pk).alias(
            project_bug=report_bugs
        )
        projects = auth.union(reports)

        for ordering in (
            "project_bug__severity_level",
            F("project_bug__severity_level"),
        ):
            with self.subTest(ordering=ordering):
                codes = projects.order_by(ordering).values_list("code", flat=True)
                self.assertSequenceEqual(codes, ["RPT", "AUTH"])

    def test_composite_subquery_alias_tuple_ordering(self):
        BugReport.objects.bulk_create(
            [
                BugReport(
                    task=self.login,
                    reporter=self.bob,
                    description="Account takeover",
                    severity_level=3,
                ),
                BugReport(
                    task=self.login,
                    reporter=self.bob,
                    description="Minor alignment issue",
                    severity_level=1,
                ),
            ]
        )
        project_bugs = BugReport.objects.filter(task__project=self.auth).values(
            "severity_level", "description"
        )
        projects = Project.objects.filter(pk=self.auth.pk).alias(
            project_bug=project_bugs
        )
        expected = [
            (1, "Minor alignment issue"),
            (3, "Account takeover"),
            (3, "Login crash"),
        ]

        for ordering in ("project_bug", F("project_bug")):
            with self.subTest(ordering=ordering):
                self.assertSequenceEqual(
                    projects.order_by(ordering).values_list(
                        "project_bug__severity_level",
                        "project_bug__description",
                    ),
                    expected,
                )

    def test_composite_subquery_alias_preserves_distinct_select_list(self):
        organization = self.acme
        Post.objects.create(
            user=self.bob,
            title="Welcome",
            body="Updated hello",
        )
        post_templates = (
            Post.objects.filter(user__organization=organization)
            .values("title", "body")
            .distinct()
        )
        organizations = (
            Organization.objects.filter(pk=organization.pk)
            .alias(post_template=post_templates)
            .values("slug", "post_template__title")
        )

        self.assertQuerySetEqual(
            organizations,
            ["Welcome", "Welcome"],
            transform=itemgetter("post_template__title"),
            ordered=False,
        )

    def test_composite_subquery_alias_relabels_when_nested(self):
        project = self.auth
        priority_bug = (
            BugReport.objects.filter(task__project=project)
            .order_by("-severity_level", "pk")
            .values("description", "severity_level")[:1]
        )
        matching_projects = (
            Project.objects.filter(pk=project.pk)
            .alias(priority_bug=priority_bug)
            .filter(priority_bug__severity_level__gte=3)
            .values("pk")
        )
        projects = Project.objects.filter(pk__in=matching_projects).values_list(
            "code", flat=True
        )

        self.assertSequenceEqual(projects, ["AUTH"])

    def test_composite_subquery_alias_supports_multiple_aliases(self):
        project = self.auth
        priority_bug = (
            BugReport.objects.filter(task__project=project)
            .order_by("-severity_level", "pk")
            .values("description", "severity_level")[:1]
        )
        owner_info = User.objects.filter(pk=project.owner_id).values("name", "email")[
            :1
        ]
        projects = (
            Project.objects.filter(pk=project.pk)
            .alias(priority_bug=priority_bug, owner_info=owner_info)
            .values(
                "code",
                "priority_bug__description",
                "owner_info__name",
                "owner_info__email",
            )
        )

        self.assertSequenceEqual(
            projects,
            [
                {
                    "code": "AUTH",
                    "priority_bug__description": "Login crash",
                    "owner_info__name": "Ada",
                    "owner_info__email": "ada@example.com",
                }
            ],
        )

    def test_composite_subquery_alias_reuses_join_after_alias_collision(self):
        first_post = (
            Post.objects.filter(user=self.ada)
            .order_by("pk")
            .values("title", "body")[:1]
        )
        alias = User._meta.db_table
        profile = (
            User.objects.filter(pk=self.ada.pk)
            .alias(**{alias: first_post})
            .values(f"{alias}__title", f"{alias}__body")
        )

        sql = str(profile.query)
        self.assertEqual(
            sql.lower().count(Post._meta.db_table.lower()),
            1,
        )

    def test_composite_subquery_alias_does_not_replace_generated_alias(self):
        self.ada.manager = self.bob
        self.ada.save(update_fields=["manager"])
        self.bob.manager = self.ada
        self.bob.save(update_fields=["manager"])
        first_post = (
            Post.objects.filter(user=self.ada)
            .order_by("pk")
            .values("title", "body")[:1]
        )
        users = (
            User.objects.filter(manager__manager__name="Ada")
            .alias(T2=first_post)
            .filter(T2__title="Welcome")
            .values_list("name", flat=True)
        )

        self.assertSequenceEqual(users, ["Ada"])

    def test_composite_subquery_alias_collision_with_later_join(self):
        self.ada.manager = self.bob
        self.ada.save(update_fields=["manager"])
        first_post = (
            Post.objects.filter(user=self.ada)
            .order_by("pk")
            .values("title", "body")[:1]
        )
        users = (
            User.objects.alias(T3=first_post)
            .filter(T3__title="Welcome")
            .filter(manager__name="Bob")
            .values_list("name", flat=True)
        )

        self.assertSequenceEqual(
            users.query.table_map[User._meta.db_table],
            [
                alias
                for alias, join in users.query.alias_map.items()
                if join.table_name == User._meta.db_table
            ],
        )
        self.assertSequenceEqual(users, ["Ada"])

    def test_composite_subquery_alias_rejects_invalid_field(self):
        first_post = Post.objects.filter(user=self.ada).values("title", "body")[:1]

        msg = (
            "Unsupported lookup 'does_not_exist' for CompositeField or join on the "
            "field not permitted."
        )
        with self.assertRaisesMessage(FieldError, msg):
            User.objects.filter(pk=self.ada.pk).alias(first_post=first_post).values(
                "first_post__does_not_exist"
            )

    def test_composite_subquery_alias_preserves_ordering_validation(self):
        msg = (
            "Unsupported lookup 'missing' for CharField or join on the field not "
            "permitted."
        )
        qs = User.objects.alias(user_name=F("name")).order_by("user_name__missing")
        with self.assertRaisesMessage(FieldError, msg):
            qs.first()  # raising error at compile time.

    def test_composite_subquery_alias_preserves_normal_field_resolution(self):
        first_post = Post.objects.filter(user=self.ada).values("title", "body")[:1]
        profile = (
            User.objects.filter(pk=self.ada.pk)
            .alias(first_post=first_post)
            .annotate(organization_slug=F("organization__slug"))
            .values("name", "organization_slug")
        )

        self.assertSequenceEqual(
            profile,
            [{"name": "Ada", "organization_slug": "acme"}],
        )

    def test_composite_subquery_alias_preserves_grouped_select_list(self):
        organization = self.acme
        Task.objects.create(
            project=self.auth,
            assignee=self.bob,
            name="Password reset",
            status="open",
        )
        Task.objects.create(
            project=self.auth,
            assignee=None,
            name="Two-factor rollout",
            status="blocked",
        )
        task_summary = (
            Task.objects.filter(project__workspace__organization=organization)
            .values("status")
            .annotate(total=Count("pk"))
        )
        organizations = (
            Organization.objects.filter(pk=organization.pk)
            .alias(task_summary=task_summary)
            .order_by("task_summary__status")
            .values(
                "slug",
                "task_summary__status",
                "task_summary__total",
            )
        )

        self.assertQuerySetEqual(
            organizations,
            [
                ("blocked", 1),
                ("open", 2),
            ],
            transform=itemgetter(
                "task_summary__status",
                "task_summary__total",
            ),
        )

    def test_composite_subquery_alias_direct_nested_projected_field(self):
        post_info = Post.objects.filter(pk=self.welcome_post.pk).values(
            "user__email", "title"
        )[:1]
        profile = (
            User.objects.filter(pk=self.ada.pk)
            .alias(post_info=post_info)
            .values("name", "post_info__user__email")
        )

        self.assertSequenceEqual(
            profile,
            [{"name": "Ada", "post_info__user__email": "ada@example.com"}],
        )

    def test_composite_subquery_alias_direct_and_nested_projected_fields(self):
        post_info = Post.objects.filter(pk=self.welcome_post.pk).values(
            "user", "user__email", "title"
        )[:1]
        profile = (
            User.objects.filter(pk=self.ada.pk)
            .alias(post_info=post_info)
            .values("post_info__user", "post_info__user__email")
        )

        self.assertSequenceEqual(
            profile,
            [
                {
                    "post_info__user": self.ada.pk,
                    "post_info__user__email": "ada@example.com",
                }
            ],
        )

    def test_composite_subquery_alias_model_and_annotation_fields(self):
        user_info = (
            User.objects.filter(pk=self.ada.pk)
            .annotate(post_count=Count("posts"))
            .values("name", "post_count")
        )
        organization = (
            Organization.objects.filter(pk=self.acme.pk)
            .alias(user_info=user_info)
            .values("user_info__name", "user_info__post_count")
        )

        self.assertSequenceEqual(
            organization,
            [
                {
                    "user_info__name": "Ada",
                    "user_info__post_count": 1,
                }
            ],
        )

    def test_composite_subquery_alias_nested_derived_columns(self):
        post_info = Post.objects.filter(pk=self.welcome_post.pk).values(
            "title", "body"
        )[:1]
        user_info = (
            User.objects.filter(pk=self.ada.pk)
            .alias(post_info=post_info)
            .values("post_info__title", "post_info__body")
        )
        organization = (
            Organization.objects.filter(pk=self.acme.pk)
            .alias(user_info=user_info)
            .values(
                "user_info__post_info__title",
                "user_info__post_info__body",
            )
        )

        self.assertSequenceEqual(
            organization,
            [
                {
                    "user_info__post_info__title": "Welcome",
                    "user_info__post_info__body": "Hello",
                }
            ],
        )

    def test_composite_subquery_alias_rejects_unprojected_relation_traversal(self):
        post_info = Post.objects.filter(pk=self.welcome_post.pk).values(
            "user", "title"
        )[:1]

        msg = (
            "Unsupported lookup 'email' for BigAutoField or join on the field not "
            "permitted."
        )
        with self.assertRaisesMessage(FieldError, msg):
            User.objects.filter(pk=self.ada.pk).alias(post_info=post_info).values(
                "post_info__user__email"
            )

    def test_composite_subquery_alias_rejects_correlated_inner_query(self):
        priority_bug = BugReport.objects.filter(task__project=OuterRef("pk")).values(
            "description", "severity_level"
        )[:1]
        with self.assertRaisesMessage(
            NotImplementedError,
            "Correlated multi-column subquery aliases are not supported.",
        ):
            Project.objects.alias(priority_bug=priority_bug).values(
                "code", "priority_bug__description"
            )

    def test_composite_subquery_alias_update_rejects_reference(self):
        project_info = Project.objects.filter(pk=self.auth.pk).values(
            "code",
            "title",
        )
        msg = "Joined field references are not permitted in this query"

        for reference in ("project_info", "project_info__code"):
            with self.subTest(reference=reference):
                with self.assertRaisesMessage(FieldError, msg):
                    Project.objects.alias(project_info=project_info).update(
                        code=F(reference)
                    )

    def test_composite_subquery_alias_column_transform(self):
        post_info = Post.objects.filter(pk=self.welcome_post.pk).values(
            "title",
            "body",
        )

        with register_lookup(models.CharField, Upper):
            titles = (
                User.objects.filter(pk=self.ada.pk)
                .alias(post_info=post_info)
                .annotate(upper_title=F("post_info__title__upper"))
                .values_list("upper_title", flat=True)
            )

        self.assertSequenceEqual(titles, ["WELCOME"])


class CompositeSubqueryTupleLookupTests(CompositeSubqueryTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.higher_priority_bug = BugReport.objects.create(
            task=cls.login,
            reporter=cls.bob,
            description="Account takeover",
            severity_level=4,
        )

    def bug_tuple_subquery(self, bug_report):
        return BugReport.objects.filter(pk=bug_report.pk).values(
            "severity_level", "description"
        )[:1]

    def projects_with_priority_bug(self, *, empty=False):
        bug_reports = BugReport.objects.filter(pk=self.crash_report.pk)
        if empty:
            bug_reports = bug_reports.filter(description="Does not exist")
        priority_bug = bug_reports.values("severity_level", "description")[:1]
        return Project.objects.filter(pk=self.auth.pk).alias(priority_bug=priority_bug)

    def test_exact(self):
        projects = self.projects_with_priority_bug()

        self.assertSequenceEqual(
            projects.filter(priority_bug=(3, "Login crash")).values_list(
                "code", flat=True
            ),
            ["AUTH"],
        )
        self.assertSequenceEqual(
            projects.filter(priority_bug=(3, "Export missing rows")).values_list(
                "code", flat=True
            ),
            [],
        )

    def test_exact_subquery(self):
        projects = self.projects_with_priority_bug()
        matching_bug = self.bug_tuple_subquery(self.crash_report)
        nonmatching_bug = self.bug_tuple_subquery(self.missing_export_report)

        self.assertSequenceEqual(
            projects.filter(priority_bug=matching_bug).values_list("code", flat=True),
            ["AUTH"],
        )
        self.assertSequenceEqual(
            projects.filter(priority_bug=nonmatching_bug).values_list(
                "code", flat=True
            ),
            [],
        )

    def test_in(self):
        projects = self.projects_with_priority_bug()

        self.assertSequenceEqual(
            projects.filter(
                priority_bug__in=[
                    (2, "Export missing rows"),
                    (3, "Login crash"),
                ]
            ).values_list("code", flat=True),
            ["AUTH"],
        )
        self.assertSequenceEqual(
            projects.filter(
                priority_bug__in=[
                    (2, "Login crash"),
                    (3, "Export missing rows"),
                ]
            ).values_list("code", flat=True),
            [],
        )

    def test_isnull(self):
        projects = self.projects_with_priority_bug()
        projects_without_bug = self.projects_with_priority_bug(empty=True)

        self.assertSequenceEqual(
            projects.filter(priority_bug__isnull=False).values_list("code", flat=True),
            ["AUTH"],
        )
        self.assertSequenceEqual(
            projects.filter(priority_bug__isnull=True).values_list("code", flat=True),
            [],
        )
        self.assertSequenceEqual(
            projects_without_bug.filter(priority_bug__isnull=True).values_list(
                "code", flat=True
            ),
            ["AUTH"],
        )
        self.assertSequenceEqual(
            projects_without_bug.filter(priority_bug__isnull=False).values_list(
                "code", flat=True
            ),
            [],
        )

    def test_greater_than(self):
        projects = self.projects_with_priority_bug()

        self.assertSequenceEqual(
            projects.filter(priority_bug__gt=(2, "Anything")).values_list(
                "code", flat=True
            ),
            ["AUTH"],
        )
        self.assertSequenceEqual(
            projects.filter(priority_bug__gt=(4, "Anything")).values_list(
                "code", flat=True
            ),
            [],
        )

    def test_greater_than_or_equal(self):
        projects = self.projects_with_priority_bug()

        self.assertSequenceEqual(
            projects.filter(priority_bug__gte=(3, "Login crash")).values_list(
                "code", flat=True
            ),
            ["AUTH"],
        )
        self.assertSequenceEqual(
            projects.filter(priority_bug__gte=(4, "Anything")).values_list(
                "code", flat=True
            ),
            [],
        )

    def test_less_than(self):
        projects = self.projects_with_priority_bug()

        self.assertSequenceEqual(
            projects.filter(priority_bug__lt=(4, "Anything")).values_list(
                "code", flat=True
            ),
            ["AUTH"],
        )
        self.assertSequenceEqual(
            projects.filter(priority_bug__lt=(2, "Anything")).values_list(
                "code", flat=True
            ),
            [],
        )

    def test_less_than_or_equal(self):
        projects = self.projects_with_priority_bug()

        self.assertSequenceEqual(
            projects.filter(priority_bug__lte=(3, "Login crash")).values_list(
                "code", flat=True
            ),
            ["AUTH"],
        )
        self.assertSequenceEqual(
            projects.filter(priority_bug__lte=(2, "Anything")).values_list(
                "code", flat=True
            ),
            [],
        )

    @skipUnlessDBFeature("supports_tuple_comparison_against_subquery")
    def test_comparison_subqueries(self):
        lower_bug = self.missing_export_report
        equal_bug = self.crash_report
        higher_bug = self.higher_priority_bug
        test_cases = (
            ("gt", lower_bug, equal_bug),
            ("gte", equal_bug, higher_bug),
            ("lt", higher_bug, equal_bug),
            ("lte", equal_bug, lower_bug),
        )

        for lookup, matching_bug, nonmatching_bug in test_cases:
            with self.subTest(lookup=lookup):
                projects = self.projects_with_priority_bug()
                self.assertSequenceEqual(
                    projects.filter(
                        **{
                            f"priority_bug__{lookup}": self.bug_tuple_subquery(
                                matching_bug
                            )
                        }
                    ).values_list("code", flat=True),
                    ["AUTH"],
                )
                self.assertSequenceEqual(
                    projects.filter(
                        **{
                            f"priority_bug__{lookup}": self.bug_tuple_subquery(
                                nonmatching_bug
                            )
                        }
                    ).values_list("code", flat=True),
                    [],
                )

    def test_in_empty_list(self):
        projects = self.projects_with_priority_bug()

        self.assertSequenceEqual(
            projects.filter(priority_bug__in=[]).values_list("code", flat=True),
            [],
        )

    def test_exact_rejects_incorrect_number_of_values(self):
        projects = self.projects_with_priority_bug()

        with self.assertRaisesMessage(
            ValueError,
            "'exact' lookup of ('severity_level', 'description') must have "
            "2 elements",
        ):
            projects.filter(priority_bug=(3,))

    def test_in_rejects_incorrect_number_of_values(self):
        projects = self.projects_with_priority_bug()

        with self.assertRaisesMessage(
            ValueError,
            "'in' lookup of ('severity_level', 'description') must have "
            "2 elements each",
        ):
            projects.filter(priority_bug__in=[(3,)])

    def test_in_subquery(self):
        projects = self.projects_with_priority_bug()
        matching_bugs = BugReport.objects.filter(pk=self.crash_report.pk).values(
            "severity_level", "description"
        )
        nonmatching_bugs = BugReport.objects.filter(
            pk=self.missing_export_report.pk
        ).values("severity_level", "description")

        self.assertSequenceEqual(
            projects.filter(priority_bug__in=matching_bugs).values_list(
                "code", flat=True
            ),
            ["AUTH"],
        )
        self.assertSequenceEqual(
            projects.filter(priority_bug__in=nonmatching_bugs).values_list(
                "code", flat=True
            ),
            [],
        )

    def test_exclude_exact(self):
        projects = self.projects_with_priority_bug()

        self.assertSequenceEqual(
            projects.exclude(priority_bug=(3, "Login crash")).values_list(
                "code", flat=True
            ),
            [],
        )
        self.assertSequenceEqual(
            projects.exclude(priority_bug=(3, "Export missing rows")).values_list(
                "code", flat=True
            ),
            ["AUTH"],
        )

    def test_exclude_in(self):
        projects = self.projects_with_priority_bug()

        self.assertSequenceEqual(
            projects.exclude(
                priority_bug__in=[
                    (2, "Export missing rows"),
                    (3, "Login crash"),
                ]
            ).values_list("code", flat=True),
            [],
        )
        self.assertSequenceEqual(
            projects.exclude(
                priority_bug__in=[
                    (2, "Login crash"),
                    (3, "Export missing rows"),
                ]
            ).values_list("code", flat=True),
            ["AUTH"],
        )

    def test_or_condition(self):
        projects = self.projects_with_priority_bug()

        self.assertSequenceEqual(
            projects.filter(
                Q(priority_bug=(3, "Export missing rows"))
                | Q(priority_bug=(3, "Login crash"))
            ).values_list("code", flat=True),
            ["AUTH"],
        )
        self.assertSequenceEqual(
            projects.filter(
                Q(priority_bug=(2, "Login crash"))
                | Q(priority_bug=(3, "Export missing rows"))
            ).values_list("code", flat=True),
            [],
        )

    def test_or_combined_querysets_reuses_join(self):
        projects = self.projects_with_priority_bug()
        results = (
            projects.filter(priority_bug=(3, "Login crash"))
            | projects.filter(priority_bug=(2, "Export missing rows"))
        ).values_list("code", flat=True)
        sql, _ = results.query.sql_with_params()

        self.assertEqual(sql.count("JOIN (SELECT"), 1)
        self.assertSequenceEqual(results, ["AUTH"])

    def test_or_combined_querysets_keeps_different_joins(self):
        login_bug = self.bug_tuple_subquery(self.crash_report)
        export_bug = self.bug_tuple_subquery(self.missing_export_report)
        login_projects = (
            Project.objects.filter(pk=self.auth.pk)
            .alias(priority_bug=login_bug)
            .filter(priority_bug=(3, "Login crash"))
        )
        export_projects = (
            Project.objects.filter(pk=self.auth.pk)
            .alias(priority_bug=export_bug)
            .filter(priority_bug=(2, "Export missing rows"))
        )

        results = (login_projects | export_projects).values_list("code", flat=True)
        sql, _ = results.query.sql_with_params()

        self.assertEqual(sql.count("JOIN (SELECT"), 2)
        self.assertSequenceEqual(results, ["AUTH"])

    def test_and_condition(self):
        projects = self.projects_with_priority_bug()

        self.assertSequenceEqual(
            projects.filter(
                Q(priority_bug=(3, "Login crash"))
                & Q(
                    priority_bug__in=[
                        (2, "Export missing rows"),
                        (3, "Login crash"),
                    ]
                )
            ).values_list("code", flat=True),
            ["AUTH"],
        )
        self.assertSequenceEqual(
            projects.filter(
                Q(priority_bug=(3, "Login crash"))
                & Q(priority_bug__in=[(2, "Export missing rows")])
            ).values_list("code", flat=True),
            [],
        )

    def test_exclude_component_when_inner_is_empty(self):
        projects = self.projects_with_priority_bug(empty=True)

        self.assertSequenceEqual(
            projects.exclude(priority_bug__severity_level=3).values_list(
                "code", flat=True
            ),
            ["AUTH"],
        )

    def test_exclude_exact_when_inner_is_empty(self):
        projects = self.projects_with_priority_bug(empty=True)

        self.assertSequenceEqual(
            projects.exclude(priority_bug=(3, "Login crash")).values_list(
                "code", flat=True
            ),
            ["AUTH"],
        )

    def test_exclude_in_when_inner_is_empty(self):
        projects = self.projects_with_priority_bug(empty=True)

        self.assertSequenceEqual(
            projects.exclude(priority_bug__in=[(3, "Login crash")]).values_list(
                "code", flat=True
            ),
            ["AUTH"],
        )
