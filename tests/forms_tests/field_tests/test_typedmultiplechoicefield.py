import decimal
import enum
import json

from django.core.exceptions import ValidationError
from django.db import models
from django.forms import Form, TypedMultipleChoiceField
from django.test import SimpleTestCase
from django.utils.datastructures import MultiValueDict


class Suit(models.IntegerChoices):
    DIAMOND = 1, "Diamond"
    CLUB = 4, "Club"


class Color(enum.Enum):
    RED = "r"
    BLUE = "b"


class TypedMultipleChoiceFieldTest(SimpleTestCase):
    def test_typedmultiplechoicefield_1(self):
        f = TypedMultipleChoiceField(choices=[(1, "+1"), (-1, "-1")], coerce=int)
        self.assertEqual([1], f.clean(["1"]))
        msg = "'Select a valid choice. 2 is not one of the available choices.'"
        with self.assertRaisesMessage(ValidationError, msg):
            f.clean(["2"])

    def test_typedmultiplechoicefield_2(self):
        # Different coercion, same validation.
        f = TypedMultipleChoiceField(choices=[(1, "+1"), (-1, "-1")], coerce=float)
        self.assertEqual([1.0], f.clean(["1"]))

    def test_typedmultiplechoicefield_3(self):
        # This can also cause weirdness: be careful (bool(-1) == True,
        # remember)
        f = TypedMultipleChoiceField(choices=[(1, "+1"), (-1, "-1")], coerce=bool)
        self.assertEqual([True], f.clean(["-1"]))

    def test_typedmultiplechoicefield_4(self):
        f = TypedMultipleChoiceField(choices=[(1, "+1"), (-1, "-1")], coerce=int)
        self.assertEqual([1, -1], f.clean(["1", "-1"]))
        msg = "'Select a valid choice. 2 is not one of the available choices.'"
        with self.assertRaisesMessage(ValidationError, msg):
            f.clean(["1", "2"])

    def test_typedmultiplechoicefield_5(self):
        # Even more weirdness: if you have a valid choice but your coercion
        # function can't coerce, you'll still get a validation error. Don't do
        # this!
        f = TypedMultipleChoiceField(choices=[("A", "A"), ("B", "B")], coerce=int)
        msg = "'Select a valid choice. B is not one of the available choices.'"
        with self.assertRaisesMessage(ValidationError, msg):
            f.clean(["B"])
        # Required fields require values
        with self.assertRaisesMessage(ValidationError, "'This field is required.'"):
            f.clean([])

    def test_typedmultiplechoicefield_6(self):
        # Non-required fields aren't required
        f = TypedMultipleChoiceField(
            choices=[(1, "+1"), (-1, "-1")], coerce=int, required=False
        )
        self.assertEqual([], f.clean([]))

    def test_typedmultiplechoicefield_7(self):
        # If you want cleaning an empty value to return a different type, tell
        # the field
        f = TypedMultipleChoiceField(
            choices=[(1, "+1"), (-1, "-1")],
            coerce=int,
            required=False,
            empty_value=None,
        )
        self.assertIsNone(f.clean([]))

    def test_typedmultiplechoicefield_has_changed(self):
        # has_changed should not trigger required validation
        f = TypedMultipleChoiceField(
            choices=[(1, "+1"), (-1, "-1")], coerce=int, required=True
        )
        self.assertFalse(f.has_changed(None, ""))

    def test_typedmultiplechoicefield_special_coerce(self):
        """
        A coerce function which results in a value not present in choices
        should raise an appropriate error (#21397).
        """

        def coerce_func(val):
            return decimal.Decimal("1.%s" % val)

        f = TypedMultipleChoiceField(
            choices=[(1, "1"), (2, "2")], coerce=coerce_func, required=True
        )
        self.assertEqual([decimal.Decimal("1.2")], f.clean(["2"]))
        with self.assertRaisesMessage(ValidationError, "'This field is required.'"):
            f.clean([])
        msg = "'Select a valid choice. 3 is not one of the available choices.'"
        with self.assertRaisesMessage(ValidationError, msg):
            f.clean(["3"])

    def test_to_python_rejects_non_list(self):
        f = TypedMultipleChoiceField(choices=[(1, "+1")], coerce=int)
        with self.assertRaisesMessage(ValidationError, "'Enter a list of values.'"):
            f.to_python("1")

    def test_to_python_falsy_value(self):
        for empty_value in [[], None]:
            f = TypedMultipleChoiceField(
                choices=[(1, "+1")], coerce=int, empty_value=empty_value
            )
            for value in [0, False, None, "", (), []]:
                with self.subTest(empty_value=empty_value, value=value):
                    self.assertEqual(f.to_python(value), empty_value)
                    with self.assertRaisesMessage(
                        ValidationError, "'This field is required.'"
                    ):
                        f.clean(value)

    def test_empty_value_is_valid_choice(self):
        for required in [True, False]:
            with self.subTest(required=required):
                f = TypedMultipleChoiceField(
                    choices=[(0, "Zero"), (1, "One")],
                    coerce=int,
                    empty_value=[0],
                    required=required,
                )
                self.assertEqual(f.clean(["0"]), [0])
                self.assertEqual(f.clean(["0", "1"]), [0, 1])
        self.assertEqual(f.clean([]), [0])
        # An empty input is still rejected if the field is required.
        f.required = True
        with self.assertRaisesMessage(ValidationError, "'This field is required.'"):
            f.clean([])

    def test_input_coerced_to_empty_value_not_in_choices(self):
        msg = "'Select a valid choice. 5 is not one of the available choices.'"
        for required in [True, False]:
            with self.subTest(required=required):
                f = TypedMultipleChoiceField(
                    choices=[(1, "One")],
                    coerce=int,
                    empty_value=[5],
                    required=required,
                )
                with self.assertRaisesMessage(ValidationError, msg):
                    f.clean(["5"])
        self.assertEqual(f.clean([]), [5])

    def test_non_list_empty_value(self):
        for empty_value in [None, -1, "none", set()]:
            with self.subTest(empty_value=empty_value):
                f = TypedMultipleChoiceField(
                    choices=[(1, "One")],
                    coerce=int,
                    empty_value=empty_value,
                    required=False,
                )
                self.assertEqual(f.clean([]), empty_value)
                self.assertEqual(f.clean(["1"]), [1])

    def test_coerce_to_unhashable(self):
        f = TypedMultipleChoiceField(
            choices=[("[1]", "One"), ("[2]", "Two")], coerce=json.loads
        )
        self.assertEqual(f.clean(["[1]", "[2]"]), [[1], [2]])
        msg = "'Select a valid choice. [3] is not one of the available choices.'"
        with self.assertRaisesMessage(ValidationError, msg):
            f.clean(["[3]"])

    def test_to_python_coerces(self):
        f = TypedMultipleChoiceField(choices=[(1, "+1"), (-1, "-1")], coerce=int)
        self.assertEqual(f.to_python(["1", "-1"]), [1, -1])
        self.assertEqual(f.to_python([]), [])
        msg = "'Select a valid choice. a is not one of the available choices.'"
        with self.assertRaisesMessage(ValidationError, msg):
            f.to_python(["1", "a"])

    def test_coerce_to_enum(self):
        f = TypedMultipleChoiceField(choices=Suit, coerce=Suit)
        cleaned = f.clean([4, Suit.DIAMOND])
        self.assertEqual(cleaned, [Suit.CLUB, Suit.DIAMOND])
        self.assertIs(cleaned[0], Suit.CLUB)
        self.assertIs(cleaned[1], Suit.DIAMOND)
        msg = "'Select a valid choice. 2 is not one of the available choices.'"
        with self.assertRaisesMessage(ValidationError, msg):
            f.clean([2])

    def test_coerced_value_not_in_choices(self):
        f = TypedMultipleChoiceField(
            choices=[("r", "Red"), ("b", "Blue")], coerce=Color
        )
        self.assertEqual(f.clean(["r", "b"]), [Color.RED, Color.BLUE])

    def test_coerce_errors(self):
        msg = "'Select a valid choice. abc is not one of the available choices.'"
        for coerce in [decimal.Decimal, {"1": 1}.__getitem__]:
            f = TypedMultipleChoiceField(choices=[("1", "One")], coerce=coerce)
            for method in [f.clean, f.to_python]:
                with self.subTest(coerce=coerce, method=method.__name__):
                    with self.assertRaisesMessage(ValidationError, msg):
                        method(["1", "abc"])

    def test_validators_skipped_for_empty_input(self):
        def fail(value):
            raise ValidationError("Validator called.")

        f = TypedMultipleChoiceField(
            choices=[(1, "One")],
            coerce=int,
            empty_value=-1,
            required=False,
            validators=[fail],
        )
        self.assertEqual(f.clean([]), -1)
        with self.assertRaisesMessage(ValidationError, "Validator called."):
            f.clean(["1"])

    def test_has_changed_coerced_initial(self):
        choices = [("r", "Red"), ("b", "Blue")]
        f = TypedMultipleChoiceField(choices=choices, coerce=Color)
        self.assertIs(f.has_changed([Color.RED], ["r"]), False)
        self.assertIs(f.has_changed([Color.RED], ["b"]), True)
        self.assertIs(f.has_changed([Color.RED], []), True)

    def test_has_changed_hidden_initial(self):
        for empty_value in [[], None, -1, [Color.BLUE]]:

            class TestForm(Form):
                field = TypedMultipleChoiceField(
                    choices=[("r", "Red"), ("b", "Blue")],
                    coerce=Color,
                    empty_value=empty_value,
                    required=False,
                    show_hidden_initial=True,
                )

            for initial, data, changed_data in [
                (["r"], ["r"], []),
                (["r"], ["b"], ["field"]),
                (["r"], [], ["field"]),
                ([], ["r"], ["field"]),
                ([], [], []),
            ]:
                with self.subTest(empty_value=empty_value, initial=initial, data=data):
                    form = TestForm(
                        MultiValueDict({"field": data, "initial-field": initial})
                    )
                    self.assertEqual(form.changed_data, changed_data)
