import decimal
import enum

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models.utils import get_blank_choice_label
from django.forms import Form, TypedChoiceField
from django.test import SimpleTestCase


class Suit(models.IntegerChoices):
    DIAMOND = 1, "Diamond"
    CLUB = 4, "Club"


class Color(enum.Enum):
    RED = "r"
    BLUE = "b"


class TypedChoiceFieldTest(SimpleTestCase):
    def test_typedchoicefield_1(self):
        f = TypedChoiceField(choices=[(1, "+1"), (-1, "-1")], coerce=int)
        self.assertEqual(1, f.clean("1"))
        msg = "'Select a valid choice. 2 is not one of the available choices.'"
        with self.assertRaisesMessage(ValidationError, msg):
            f.clean("2")

    def test_typedchoicefield_2(self):
        # Different coercion, same validation.
        f = TypedChoiceField(choices=[(1, "+1"), (-1, "-1")], coerce=float)
        self.assertEqual(1.0, f.clean("1"))

    def test_typedchoicefield_3(self):
        # This can also cause weirdness: be careful (bool(-1) == True,
        # remember)
        f = TypedChoiceField(choices=[(1, "+1"), (-1, "-1")], coerce=bool)
        self.assertTrue(f.clean("-1"))

    def test_typedchoicefield_4(self):
        # Even more weirdness: if you have a valid choice but your coercion
        # function can't coerce, you'll still get a validation error. Don't do
        # this!
        f = TypedChoiceField(choices=[("A", "A"), ("B", "B")], coerce=int)
        msg = "'Select a valid choice. B is not one of the available choices.'"
        with self.assertRaisesMessage(ValidationError, msg):
            f.clean("B")
        # Required fields require values
        with self.assertRaisesMessage(ValidationError, "'This field is required.'"):
            f.clean("")

    def test_typedchoicefield_5(self):
        # Non-required fields aren't required
        f = TypedChoiceField(
            choices=[(1, "+1"), (-1, "-1")], coerce=int, required=False
        )
        self.assertEqual("", f.clean(""))
        # If you want cleaning an empty value to return a different type, tell
        # the field

    def test_typedchoicefield_6(self):
        f = TypedChoiceField(
            choices=[(1, "+1"), (-1, "-1")],
            coerce=int,
            required=False,
            empty_value=None,
        )
        self.assertIsNone(f.clean(""))

    def test_typedchoicefield_has_changed(self):
        # has_changed should not trigger required validation
        f = TypedChoiceField(choices=[(1, "+1"), (-1, "-1")], coerce=int, required=True)
        self.assertFalse(f.has_changed(None, ""))
        self.assertFalse(f.has_changed(1, "1"))
        self.assertFalse(f.has_changed("1", "1"))

        f = TypedChoiceField(
            choices=[
                ("", get_blank_choice_label()),
                ("a", "a"),
                ("b", "b"),
            ],
            coerce=str,
            required=False,
            initial=None,
            empty_value=None,
        )
        self.assertFalse(f.has_changed(None, ""))
        self.assertTrue(f.has_changed("", "a"))
        self.assertFalse(f.has_changed("a", "a"))

    def test_typedchoicefield_special_coerce(self):
        """
        A coerce function which results in a value not present in choices
        should raise an appropriate error (#21397).
        """

        def coerce_func(val):
            return decimal.Decimal("1.%s" % val)

        f = TypedChoiceField(
            choices=[(1, "1"), (2, "2")], coerce=coerce_func, required=True
        )
        self.assertEqual(decimal.Decimal("1.2"), f.clean("2"))
        with self.assertRaisesMessage(ValidationError, "'This field is required.'"):
            f.clean("")
        msg = "'Select a valid choice. 3 is not one of the available choices.'"
        with self.assertRaisesMessage(ValidationError, msg):
            f.clean("3")

    def test_to_python_coerces(self):
        f = TypedChoiceField(choices=[(1, "+1"), (-1, "-1")], coerce=int)
        self.assertEqual(f.to_python("1"), 1)
        self.assertEqual(f.to_python(""), "")
        f = TypedChoiceField(choices=[(1, "+1")], coerce=int, empty_value=None)
        self.assertIsNone(f.to_python(""))
        msg = "'Select a valid choice. a is not one of the available choices.'"
        with self.assertRaisesMessage(ValidationError, msg):
            f.to_python("a")

    def test_coerce_to_enum(self):
        f = TypedChoiceField(choices=Suit, coerce=Suit)
        for value in [4, Suit.CLUB]:
            with self.subTest(value=value):
                cleaned = f.clean(value)
                self.assertIs(cleaned, Suit.CLUB)
                self.assertIs(f.to_python(value), Suit.CLUB)
        msg = "'Select a valid choice. 2 is not one of the available choices.'"
        with self.assertRaisesMessage(ValidationError, msg):
            f.clean(2)

    def test_coerce_receives_raw_value(self):
        f = TypedChoiceField(
            choices=[(decimal.Decimal("4"), "4")], coerce=decimal.Decimal
        )
        self.assertEqual(f.to_python(4.5), decimal.Decimal(4.5))
        self.assertEqual(f.clean(4), decimal.Decimal("4"))

    def test_falsy_coerced_value_is_validated(self):
        f = TypedChoiceField(choices=[(1, "+1"), (-1, "-1")], coerce=int)
        msg = "'Select a valid choice. 0 is not one of the available choices.'"
        with self.assertRaisesMessage(ValidationError, msg):
            f.clean("0")
        f = TypedChoiceField(choices=[(0, "0"), (1, "1")], coerce=int)
        self.assertEqual(f.clean("0"), 0)

    def test_required_with_custom_empty_value(self):
        f = TypedChoiceField(choices=[(1, "+1")], coerce=int, empty_value=-1)
        with self.assertRaisesMessage(ValidationError, "'This field is required.'"):
            f.clean("")
        f = TypedChoiceField(
            choices=[(1, "+1")], coerce=int, empty_value=-1, required=False
        )
        self.assertEqual(f.clean(""), -1)

    def test_empty_value_is_valid_choice(self):
        for empty_value in [0, False]:
            for required in [True, False]:
                with self.subTest(empty_value=empty_value, required=required):
                    f = TypedChoiceField(
                        choices=[(0, "Zero"), (1, "One")],
                        coerce=int,
                        empty_value=empty_value,
                        required=required,
                    )
                    self.assertEqual(f.clean("0"), 0)
                    self.assertEqual(f.clean("1"), 1)
        # An empty input is still rejected if the field is required.
        f = TypedChoiceField(choices=[(0, "Zero")], coerce=int, empty_value=0)
        for value in ["", None]:
            with self.subTest(value=value):
                with self.assertRaisesMessage(
                    ValidationError, "'This field is required.'"
                ):
                    f.clean(value)

    def test_required_with_blank_choice(self):
        f = TypedChoiceField(choices=[("", "---"), (1, "One")], coerce=int)
        for method in [f.clean, f.validate]:
            with self.subTest(method=method.__name__):
                with self.assertRaisesMessage(
                    ValidationError, "'This field is required.'"
                ):
                    method("")

    def test_input_coerced_to_empty_value_not_in_choices(self):
        msg = "'Select a valid choice. -1 is not one of the available choices.'"
        for required in [True, False]:
            with self.subTest(required=required):
                f = TypedChoiceField(
                    choices=[(1, "+1")], coerce=int, empty_value=-1, required=required
                )
                with self.assertRaisesMessage(ValidationError, msg):
                    f.clean("-1")

    def test_validators_skipped_for_empty_input(self):
        f = TypedChoiceField(
            choices=[(1, "+1"), (2, "+2")],
            coerce=int,
            empty_value=-1,
            required=False,
            validators=[MinValueValidator(2)],
        )
        self.assertEqual(f.clean(""), -1)
        self.assertEqual(f.clean("2"), 2)
        msg = "'Ensure this value is greater than or equal to 2.'"
        with self.assertRaisesMessage(ValidationError, msg):
            f.clean("1")

    def test_disabled_uses_coerced_initial(self):
        class TestForm(Form):
            field = TypedChoiceField(
                choices=[(True, "Yes"), (False, "No")],
                coerce=lambda value: value in (True, "True"),
                empty_value=None,
                disabled=True,
            )

        for initial in [True, False]:
            with self.subTest(initial=initial):
                form = TestForm({}, initial={"field": initial})
                self.assertIs(form.is_valid(), True)
                self.assertIs(form.cleaned_data["field"], initial)

    def test_has_changed_coerces_once(self):
        def coerce_func(val):
            return decimal.Decimal("1.%s" % val)

        f = TypedChoiceField(choices=[(1, "1"), (2, "2")], coerce=coerce_func)
        self.assertFalse(f.has_changed("2", "2"))
        self.assertTrue(f.has_changed("1", "2"))

    def test_has_changed_coerced_initial(self):
        choices = [(True, "Yes"), (False, "No")]
        f = TypedChoiceField(choices=choices, coerce=lambda value: value == "True")
        self.assertIs(f.has_changed(True, "True"), False)
        self.assertIs(f.has_changed(True, "False"), True)

        class TestForm(Form):
            field = TypedChoiceField(
                choices=choices,
                coerce=lambda value: value == "True",
                show_hidden_initial=True,
            )

        form = TestForm({"field": "True", "initial-field": "True"})
        self.assertEqual(form.changed_data, [])
        form = TestForm({"field": "False", "initial-field": "True"})
        self.assertEqual(form.changed_data, ["field"])

    def test_coerced_value_not_in_choices(self):
        tests = [
            ([("r", "Red"), ("b", "Blue")], Color, "r", Color.RED),
            ([("1", "Yes"), ("0", "No")], lambda value: value == "1", "1", True),
            ([("01", "January")], int, "01", 1),
            ([("a", "A")], {"a": None}.__getitem__, "a", None),
        ]
        for choices, coerce, value, expected in tests:
            with self.subTest(value=value, expected=expected):
                f = TypedChoiceField(choices=choices, coerce=coerce)
                self.assertEqual(f.clean(value), expected)

    def test_coerce_errors(self):
        tests = [
            (decimal.Decimal, "abc"),
            ({"1": 1}.__getitem__, "abc"),
            (int, "abc"),
        ]
        msg = "'Select a valid choice. abc is not one of the available choices.'"
        for coerce, value in tests:
            f = TypedChoiceField(choices=[("1", "One")], coerce=coerce)
            for method in [f.clean, f.to_python]:
                with self.subTest(coerce=coerce, method=method.__name__):
                    with self.assertRaisesMessage(ValidationError, msg):
                        method(value)
            with self.subTest(coerce=coerce, method="has_changed"):
                self.assertIs(f.has_changed("1", value), True)

    def test_validate_override_allows_other_values(self):
        class AnyChoiceField(TypedChoiceField):
            def validate(self, value):
                pass

        self.assertEqual(AnyChoiceField(coerce=int).clean("7"), 7)
