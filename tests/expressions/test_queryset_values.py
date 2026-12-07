from itertools import chain
from unittest import mock

from django.db import connection
from django.db.models import CharField, F, Sum, Transform
from django.db.models.functions import Left
from django.test import TestCase, skipUnlessDBFeature
from django.test.utils import register_lookup
from django.utils.deprecation import RemovedInDjango2028Warning

from .models import Company, Employee, JSONFieldModel


class ValuesExpressionsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        Company.objects.create(
            name="Example Inc.",
            num_employees=2300,
            num_chairs=5,
            ceo=Employee.objects.create(firstname="Joe", lastname="Smith", salary=10),
        )
        Company.objects.create(
            name="Foobar Ltd.",
            num_employees=3,
            num_chairs=4,
            ceo=Employee.objects.create(firstname="Frank", lastname="Meyer", salary=20),
        )
        Company.objects.create(
            name="Test GmbH",
            num_employees=32,
            num_chairs=1,
            ceo=Employee.objects.create(
                firstname="Max", lastname="Mustermann", salary=30
            ),
        )

    def test_values_expression(self):
        self.assertSequenceEqual(
            Company.objects.values(salary=F("ceo__salary")).order_by("salary"),
            [{"salary": 10}, {"salary": 20}, {"salary": 30}],
        )

    def test_values_expression_containing_percent_sign_deprecation_warns_once(self):
        msg = "Using percent signs in a column alias is deprecated."
        with self.assertWarnsMessage(RemovedInDjango2028Warning, msg) as cm:
            Company.objects.values(**{"alias%": F("id")})
        self.assertEqual(len(cm.warnings), 1)

    @skipUnlessDBFeature("supports_json_field")
    def test_values_json_key_transform_with_percent_sign_deprecation(self):
        msg = "Using percent signs in a column alias is deprecated."
        with self.assertWarnsMessage(RemovedInDjango2028Warning, msg):
            JSONFieldModel.objects.values("data__x%sy")

    def test_values_expression_alias_sql_injection(self):
        msg = (
            "Column aliases cannot contain whitespace characters, hashes, "
            "control characters, quotation marks, semicolons, or SQL comments."
        )
        for crafted_alias in [
            """injected_name" from "expressions_company"; --""",
            # Control characters.
            *(f"name{chr(c)}" for c in chain(range(32), range(0x7F, 0xA0))),
        ]:
            with self.subTest(crafted_alias):
                with self.assertRaisesMessage(ValueError, msg):
                    Company.objects.values(**{crafted_alias: F("ceo__salary")})

    @skipUnlessDBFeature("supports_json_field")
    def test_values_expression_alias_sql_injection_json_field(self):
        msg = (
            "Column aliases cannot contain whitespace characters, hashes, "
            "control characters, quotation marks, semicolons, or SQL comments."
        )
        for crafted_alias in [
            """injected_name" from "expressions_company"; --""",
            # Control characters.
            *(chr(c) for c in chain(range(32), range(0x7F, 0xA0))),
            # RemovedInDjango2028Warning: uncomment the next line.
            # "x%sy",
        ]:
            with self.subTest(crafted_alias):
                with self.assertRaisesMessage(ValueError, msg):
                    JSONFieldModel.objects.values(f"data__{crafted_alias}")

                with self.assertRaisesMessage(ValueError, msg):
                    JSONFieldModel.objects.values_list(f"data__{crafted_alias}")

    @skipUnlessDBFeature("supports_json_field")
    def test_values_expression_alias_bilateral_transform_variadic_params(self):
        """
        A bilateral transform can return more than a single parameter, which
        the `Lookup.batch_process_rhs` machinery is not designed to adequately
        handle and can result in unbalanced placeholders and parameters that
        could lead to SQL injection vulnerabilities.
        """

        class BilateralFirstChar(Transform, Left):
            bilateral = True
            arity = 2

            def __init__(self, expression, length=1, **kwargs):
                super().__init__(expression, length, **kwargs)

        JSONFieldModel.objects.create(data={}, name="this")
        JSONFieldModel.objects.create(data={}, name="that")
        with (
            register_lookup(CharField, BilateralFirstChar, lookup_name="firstchar"),
            mock.patch.object(connection.ops, "max_in_list_size", return_value=2),
        ):
            user_query_field = "data__missing"
            qs = JSONFieldModel.objects.filter(
                name__firstchar__in=["this", "that"]
            ).values(user_query_field, "name")
            # This query should work, but currently it trips on a ValueError
            # via zip(..., strict=True) to prevent a parameter deficit.
            with self.assertRaises(ValueError):
                self.assertCountEqual(
                    qs,
                    [
                        {user_query_field: None, "name": "this"},
                        {user_query_field: None, "name": "that"},
                    ],
                )

    def test_values_expression_group_by(self):
        # values() applies annotate() first, so values selected are grouped by
        # id, not firstname.
        Employee.objects.create(firstname="Joe", lastname="Jones", salary=2)
        joes = Employee.objects.filter(firstname="Joe")
        self.assertSequenceEqual(
            joes.values("firstname", sum_salary=Sum("salary")).order_by("sum_salary"),
            [
                {"firstname": "Joe", "sum_salary": 2},
                {"firstname": "Joe", "sum_salary": 10},
            ],
        )
        self.assertSequenceEqual(
            joes.values("firstname").annotate(sum_salary=Sum("salary")),
            [{"firstname": "Joe", "sum_salary": 12}],
        )

    def test_chained_values_with_expression(self):
        Employee.objects.create(firstname="Joe", lastname="Jones", salary=2)
        joes = Employee.objects.filter(firstname="Joe").values("firstname")
        self.assertSequenceEqual(
            joes.values("firstname", sum_salary=Sum("salary")),
            [{"firstname": "Joe", "sum_salary": 12}],
        )
        self.assertSequenceEqual(
            joes.values(sum_salary=Sum("salary")), [{"sum_salary": 12}]
        )

    def test_values_list_expression(self):
        companies = Company.objects.values_list("name", F("ceo__salary"))
        self.assertCountEqual(
            companies, [("Example Inc.", 10), ("Foobar Ltd.", 20), ("Test GmbH", 30)]
        )

    def test_values_list_expression_flat(self):
        companies = Company.objects.values_list(F("ceo__salary"), flat=True)
        self.assertCountEqual(companies, (10, 20, 30))
