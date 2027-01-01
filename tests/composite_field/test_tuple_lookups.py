from django.db.models import Q
from django.test import skipUnlessDBFeature

from .models import BugReport, Project
from .test_subquery import CompositeSubqueryTestCase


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

    def test_component_in_with_none_when_inner_is_empty(self):
        codes = self.projects_with_priority_bug(empty=True).values_list(
            "code", flat=True
        )

        self.assertSequenceEqual(
            codes.filter(priority_bug__severity_level__in=[3, None]), ["AUTH"]
        )
        self.assertSequenceEqual(
            codes.exclude(priority_bug__severity_level__in=[3, None]), []
        )
        self.assertSequenceEqual(
            codes.exclude(priority_bug__severity_level__in=[3]), ["AUTH"]
        )
