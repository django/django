import datetime
from unittest import mock

from playwright_tests import AdminPlaywrightTestCase

from django import forms
from django.contrib import admin
from django.contrib.admin.models import LogEntry
from django.contrib.admin.options import IncorrectLookupParameters
from django.contrib.admin.templatetags.admin_list import pagination, result_headers
from django.contrib.admin.views.main import (
    ALL_VAR,
    IS_FACETS_VAR,
    IS_POPUP_VAR,
    ORDER_VAR,
    PAGE_VAR,
    SEARCH_VAR,
    TO_FIELD_VAR,
)
from django.contrib.auth.models import User
from django.contrib.messages.storage.cookie import CookieStorage
from django.db import DatabaseError, connection
from django.db.models import F, Field, IntegerField, Prefetch
from django.db.models.functions import Upper
from django.db.models.lookups import Contains, Exact
from django.forms.models import ModelChoiceIterator
from django.template import Context, Template, TemplateSyntaxError
from django.test import TestCase, override_settings, skipUnlessDBFeature
from django.test.client import RequestFactory
from django.test.utils import CaptureQueriesContext, register_lookup
from django.urls import reverse
from django.utils import formats

from .admin import (
    BandAdmin,
    ChildAdmin,
    ChordsBandAdmin,
    ConcertAdmin,
    CustomPaginationAdmin,
    CustomPaginator,
    DynamicListDisplayChildAdmin,
    DynamicListDisplayLinksChildAdmin,
    DynamicListFilterChildAdmin,
    DynamicSearchFieldsChildAdmin,
    EmptyValueChildAdmin,
    EventAdmin,
    FilteredChildAdmin,
    GrandChildAdmin,
    GroupAdmin,
    InvitationAdmin,
    NoListDisplayLinksParentAdmin,
    ParentAdmin,
    ParentAdminTwoSearchFields,
    QuartetAdmin,
    SwallowAdmin,
)
from .admin import site as custom_site
from .models import (
    Band,
    CharPK,
    Child,
    ChordsBand,
    ChordsMusician,
    Concert,
    CustomIdUser,
    Event,
    Genre,
    GrandChild,
    Group,
    Invitation,
    Membership,
    MixedFieldsModel,
    Musician,
    OrderedObject,
    Parent,
    ProxyUser,
    Quartet,
    Swallow,
    SwallowOneToOne,
    UnorderedObject,
)


def build_tbody_html(obj, href, field_name, extra_fields):
    return (
        "<tbody><tr>"
        '<td class="action-checkbox">'
        '<input type="checkbox" name="_selected_action" value="{}" '
        'class="action-select" aria-label="Select this object for an action - {}"></td>'
        '<th class="field-name"><a href="{}">{}</a></th>'
        "{}</tr></tbody>"
    ).format(obj.pk, str(obj), href, field_name, extra_fields)


@override_settings(ROOT_URLCONF="admin_changelist.urls")
class ChangeListTests(TestCase):
    factory = RequestFactory()

    @classmethod
    def setUpTestData(cls):
        cls.superuser = User.objects.create_superuser(
            username="super", email="a@b.com", password="xxx"
        )

    def _create_superuser(self, username):
        return User.objects.create_superuser(
            username=username, email="a@b.com", password="xxx"
        )

    def _mocked_authenticated_request(self, url, user):
        request = self.factory.get(url)
        request.user = user
        return request

    def test_repr(self):
        m = ChildAdmin(Child, custom_site)
        request = self.factory.get("/child/")
        request.user = self.superuser
        cl = m.get_changelist_instance(request)
        self.assertEqual(repr(cl), "<ChangeList: model=Child model_admin=ChildAdmin>")

    def test_default_str_column_is_not_sortable(self):
        GrandChild.objects.create(name="Grandchild")
        m = admin.ModelAdmin(GrandChild, custom_site)
        request = self._mocked_authenticated_request("/grandchild/", self.superuser)
        cl = m.get_changelist_instance(request)
        headers = list(result_headers(cl))
        self.assertEqual(cl.list_display[1], "__str__")
        self.assertIs(headers[1]["sortable"], False)
        response = m.changelist_view(request)
        self.assertContains(response, '<th scope="col" class="column-__str__">')
        self.assertNotContains(
            response, '<th scope="col" class="sortable column-__str__">'
        )

    def test_specified_ordering_by_f_expression(self):
        class OrderedByFBandAdmin(admin.ModelAdmin):
            list_display = ["name", "genres", "nr_of_members"]
            ordering = (
                F("nr_of_members").desc(nulls_last=True),
                Upper(F("name")).asc(),
                F("genres").asc(),
            )

        m = OrderedByFBandAdmin(Band, custom_site)
        request = self.factory.get("/band/")
        request.user = self.superuser
        cl = m.get_changelist_instance(request)
        self.assertEqual(cl.get_ordering_field_columns(), {3: "desc", 2: "asc"})

    def test_specified_ordering_by_f_expression_without_asc_desc(self):
        class OrderedByFBandAdmin(admin.ModelAdmin):
            list_display = ["name", "genres", "nr_of_members"]
            ordering = (F("nr_of_members"), Upper("name"), F("genres"))

        m = OrderedByFBandAdmin(Band, custom_site)
        request = self.factory.get("/band/")
        request.user = self.superuser
        cl = m.get_changelist_instance(request)
        self.assertEqual(cl.get_ordering_field_columns(), {3: "asc", 2: "asc"})

    def test_select_related_preserved(self):
        """
        Regression test for #10348: ChangeList.get_queryset() shouldn't
        overwrite a custom select_related provided by
        ModelAdmin.get_queryset().
        """
        m = ChildAdmin(Child, custom_site)
        request = self.factory.get("/child/")
        request.user = self.superuser
        cl = m.get_changelist_instance(request)
        self.assertEqual(cl.queryset.query.select_related, {"parent": {}})

    def test_select_related_preserved_when_multi_valued_in_search_fields(self):
        parent = Parent.objects.create(name="Mary")
        Child.objects.create(parent=parent, name="Danielle")
        Child.objects.create(parent=parent, name="Daniel")

        m = ParentAdmin(Parent, custom_site)
        request = self.factory.get("/parent/", data={SEARCH_VAR: "daniel"})
        request.user = self.superuser

        cl = m.get_changelist_instance(request)
        self.assertEqual(cl.queryset.count(), 1)
        # select_related is preserved.
        self.assertEqual(cl.queryset.query.select_related, {"child": {}})

    def test_select_related_as_tuple(self):
        ia = InvitationAdmin(Invitation, custom_site)
        request = self.factory.get("/invitation/")
        request.user = self.superuser
        cl = ia.get_changelist_instance(request)
        self.assertEqual(cl.queryset.query.select_related, {"player": {}})

    def test_select_related_as_empty_tuple(self):
        ia = InvitationAdmin(Invitation, custom_site)
        ia.list_select_related = ()
        request = self.factory.get("/invitation/")
        request.user = self.superuser
        cl = ia.get_changelist_instance(request)
        self.assertIs(cl.queryset.query.select_related, False)

    def test_get_select_related_custom_method(self):
        class GetListSelectRelatedAdmin(admin.ModelAdmin):
            list_display = ("band", "player")

            def get_list_select_related(self, request):
                return ("band", "player")

        ia = GetListSelectRelatedAdmin(Invitation, custom_site)
        request = self.factory.get("/invitation/")
        request.user = self.superuser
        cl = ia.get_changelist_instance(request)
        self.assertEqual(cl.queryset.query.select_related, {"player": {}, "band": {}})

    def test_many_search_terms(self):
        parent = Parent.objects.create(name="Mary")
        Child.objects.create(parent=parent, name="Danielle")
        Child.objects.create(parent=parent, name="Daniel")

        m = ParentAdmin(Parent, custom_site)
        request = self.factory.get("/parent/", data={SEARCH_VAR: "daniel " * 80})
        request.user = self.superuser

        cl = m.get_changelist_instance(request)
        with CaptureQueriesContext(connection) as context:
            object_count = cl.queryset.count()
        self.assertEqual(object_count, 1)
        self.assertEqual(context.captured_queries[0]["sql"].count("JOIN"), 1)

    def test_related_field_multiple_search_terms(self):
        """
        Searches over multi-valued relationships return rows from related
        models only when all searched fields match that row.
        """
        parent = Parent.objects.create(name="Mary")
        Child.objects.create(parent=parent, name="Danielle", age=18)
        Child.objects.create(parent=parent, name="Daniel", age=19)

        m = ParentAdminTwoSearchFields(Parent, custom_site)

        request = self.factory.get("/parent/", data={SEARCH_VAR: "danielle 19"})
        request.user = self.superuser
        cl = m.get_changelist_instance(request)
        self.assertEqual(cl.queryset.count(), 0)

        request = self.factory.get("/parent/", data={SEARCH_VAR: "daniel 19"})
        request.user = self.superuser
        cl = m.get_changelist_instance(request)
        self.assertEqual(cl.queryset.count(), 1)

    def test_result_list_empty_changelist_value(self):
        """
        Regression test for #14982: EMPTY_CHANGELIST_VALUE should be honored
        for relationship fields
        """
        new_child = Child.objects.create(name="name", parent=None)
        request = self.factory.get("/child/")
        request.user = self.superuser
        m = ChildAdmin(Child, custom_site)
        cl = m.get_changelist_instance(request)
        template = Template(
            "{% load admin_list %}{% spaceless %}{% result_list cl %}{% endspaceless %}"
        )
        context = Context({"cl": cl, "opts": Child._meta})
        table_output = template.render(context)
        link = reverse("admin:admin_changelist_child_change", args=(new_child.id,))
        row_html = build_tbody_html(
            new_child, link, "name", '<td class="field-parent nowrap">-</td>'
        )
        self.assertNotEqual(
            table_output.find(row_html),
            -1,
            "Failed to find expected row element: %s" % table_output,
        )

    def test_result_list_empty_changelist_value_blank_string(self):
        new_child = Child.objects.create(name="", parent=None)
        request = self.factory.get("/child/")
        request.user = self.superuser
        m = ChildAdmin(Child, custom_site)
        cl = m.get_changelist_instance(request)
        cl.formset = None
        template = Template(
            "{% load admin_list %}{% spaceless %}{% result_list cl %}{% endspaceless %}"
        )
        context = Context({"cl": cl, "opts": Child._meta})
        table_output = template.render(context)
        link = reverse("admin:admin_changelist_child_change", args=(new_child.id,))
        row_html = build_tbody_html(
            new_child, link, "-", '<td class="field-parent nowrap">-</td>'
        )
        self.assertInHTML(row_html, table_output)

    def test_result_list_set_empty_value_display_on_admin_site(self):
        """
        Empty value display can be set on AdminSite.
        """
        new_child = Child.objects.create(name="name", parent=None)
        request = self.factory.get("/child/")
        request.user = self.superuser
        # Set a new empty display value on AdminSite.
        admin.site.empty_value_display = "???"
        m = ChildAdmin(Child, admin.site)
        cl = m.get_changelist_instance(request)
        template = Template(
            "{% load admin_list %}{% spaceless %}{% result_list cl %}{% endspaceless %}"
        )
        context = Context({"cl": cl, "opts": Child._meta})
        table_output = template.render(context)
        link = reverse("admin:admin_changelist_child_change", args=(new_child.id,))
        row_html = build_tbody_html(
            new_child, link, "name", '<td class="field-parent nowrap">???</td>'
        )
        self.assertNotEqual(
            table_output.find(row_html),
            -1,
            "Failed to find expected row element: %s" % table_output,
        )

    def test_result_list_set_empty_value_display_in_model_admin(self):
        """
        Empty value display can be set in ModelAdmin or individual fields.
        """
        new_child = Child.objects.create(name="name", parent=None)
        request = self.factory.get("/child/")
        request.user = self.superuser
        m = EmptyValueChildAdmin(Child, admin.site)
        cl = m.get_changelist_instance(request)
        template = Template(
            "{% load admin_list %}{% spaceless %}{% result_list cl %}{% endspaceless %}"
        )
        context = Context({"cl": cl, "opts": Child._meta})
        table_output = template.render(context)
        link = reverse("admin:admin_changelist_child_change", args=(new_child.id,))
        row_html = build_tbody_html(
            new_child,
            link,
            "name",
            '<td class="field-age_display">&amp;dagger;</td>'
            '<td class="field-age">-empty-</td>',
        )
        self.assertNotEqual(
            table_output.find(row_html),
            -1,
            "Failed to find expected row element: %s" % table_output,
        )

    def test_result_list_html(self):
        """
        Inclusion tag result_list generates a table when with default
        ModelAdmin settings.
        """
        new_parent = Parent.objects.create(name="parent")
        new_child = Child.objects.create(name="name", parent=new_parent)
        request = self.factory.get("/child/")
        request.user = self.superuser
        m = ChildAdmin(Child, custom_site)
        cl = m.get_changelist_instance(request)
        template = Template(
            "{% load admin_list %}{% spaceless %}{% result_list cl %}{% endspaceless %}"
        )
        context = Context({"cl": cl, "opts": Child._meta})
        table_output = template.render(context)
        link = reverse("admin:admin_changelist_child_change", args=(new_child.id,))
        row_html = build_tbody_html(
            new_child,
            link,
            "name",
            '<td class="field-parent nowrap">%s</td>' % new_parent,
        )
        self.assertNotEqual(
            table_output.find(row_html),
            -1,
            "Failed to find expected row element: %s" % table_output,
        )
        self.assertInHTML(
            '<input type="checkbox" id="action-toggle" '
            'aria-label="Select all objects on this page for an action">',
            table_output,
        )

    def test_action_checkbox_for_model_with_dunder_html(self):
        grandchild = GrandChild.objects.create(name="name")
        request = self._mocked_authenticated_request("/grandchild/", self.superuser)
        m = GrandChildAdmin(GrandChild, custom_site)
        cl = m.get_changelist_instance(request)
        template = Template(
            "{% load admin_list %}{% spaceless %}{% result_list cl %}{% endspaceless %}"
        )
        context = Context({"cl": cl, "opts": GrandChild._meta})
        table_output = template.render(context)
        link = reverse(
            "admin:admin_changelist_grandchild_change", args=(grandchild.id,)
        )
        row_html = build_tbody_html(
            grandchild,
            link,
            "name",
            '<td class="field-parent__name">-</td>'
            '<td class="field-parent__parent__name">-</td>',
        )
        self.assertNotEqual(
            table_output.find(row_html),
            -1,
            "Failed to find expected row element: %s" % table_output,
        )

    def test_result_list_editable_html(self):
        """
        Regression tests for #11791: Inclusion tag result_list generates a
        table and this checks that the items are nested within the table
        element tags.
        Also a regression test for #13599, verifies that hidden fields
        when list_editable is enabled are rendered in a div outside the
        table.
        """
        new_parent = Parent.objects.create(name="parent")
        new_child = Child.objects.create(name="name", parent=new_parent)
        request = self.factory.get("/child/")
        request.user = self.superuser
        m = ChildAdmin(Child, custom_site)

        # Test with list_editable fields
        m.list_display = ["id", "name", "parent"]
        m.list_display_links = ["id"]
        m.list_editable = ["name"]
        cl = m.get_changelist_instance(request)
        FormSet = m.get_changelist_formset(request)
        cl.formset = FormSet(queryset=cl.result_list)
        template = Template(
            "{% load admin_list %}{% spaceless %}{% result_list cl %}{% endspaceless %}"
        )
        context = Context({"cl": cl, "opts": Child._meta})
        table_output = template.render(context)
        # make sure that hidden fields are in the correct place
        hiddenfields_div = (
            '<div class="hiddenfields">'
            '<input type="hidden" name="form-0-id" value="%s" id="id_form-0-id">'
            "</div>"
        ) % new_child.id
        self.assertInHTML(
            hiddenfields_div, table_output, msg_prefix="Failed to find hidden fields"
        )

        # make sure that list editable fields are rendered in divs correctly
        editable_name_field = (
            '<input name="form-0-name" value="name" class="vTextField" '
            'maxlength="30" type="text" id="id_form-0-name">'
        )
        self.assertInHTML(
            '<td class="field-name">%s</td>' % editable_name_field,
            table_output,
            msg_prefix='Failed to find "name" list_editable field',
        )

    def test_result_list_editable(self):
        """
        Regression test for #14312: list_editable with pagination
        """
        new_parent = Parent.objects.create(name="parent")
        for i in range(1, 201):
            Child.objects.create(name="name %s" % i, parent=new_parent)
        request = self.factory.get("/child/", data={"p": -1})  # Anything outside range
        request.user = self.superuser
        m = ChildAdmin(Child, custom_site)

        # Test with list_editable fields
        m.list_display = ["id", "name", "parent"]
        m.list_display_links = ["id"]
        m.list_editable = ["name"]
        with self.assertRaises(IncorrectLookupParameters):
            m.get_changelist_instance(request)

    def test_date_hierarchy_out_of_range(self):
        """
        An out-of-range year in a date_hierarchy lookup raises
        IncorrectLookupParameters rather than letting ValueError or
        OverflowError propagate (which would surface as an HTTP 500).
        """
        m = EventAdmin(Event, custom_site)
        # "9999" builds a valid from_date but to_date's year + 1 == 10000
        # raises ValueError; the huge value raises OverflowError in datetime().
        for invalid_year in ["9999", "99999999999999999999"]:
            with self.subTest(year=invalid_year):
                request = self.factory.get("/event/", data={"date__year": invalid_year})
                request.user = self.superuser
                with self.assertRaises(IncorrectLookupParameters):
                    m.get_changelist_instance(request)

    @skipUnlessDBFeature("uses_savepoints")
    def test_list_editable_atomicity(self):
        a = Swallow.objects.create(origin="Swallow A", load=4, speed=1)
        b = Swallow.objects.create(origin="Swallow B", load=2, speed=2)

        self.client.force_login(self.superuser)
        changelist_url = reverse("admin:admin_changelist_swallow_changelist")
        data = {
            "form-TOTAL_FORMS": "2",
            "form-INITIAL_FORMS": "2",
            "form-MIN_NUM_FORMS": "0",
            "form-MAX_NUM_FORMS": "1000",
            "form-0-uuid": str(a.pk),
            "form-1-uuid": str(b.pk),
            "form-0-load": "9.0",
            "form-0-speed": "3.0",
            "form-1-load": "5.0",
            "form-1-speed": "1.0",
            "_save": "Save",
        }
        with mock.patch(
            "django.contrib.admin.ModelAdmin.log_change", side_effect=DatabaseError
        ):
            with self.assertRaises(DatabaseError):
                self.client.post(changelist_url, data)
        # Original values are preserved.
        a.refresh_from_db()
        self.assertEqual(a.load, 4)
        self.assertEqual(a.speed, 1)
        b.refresh_from_db()
        self.assertEqual(b.load, 2)
        self.assertEqual(b.speed, 2)

        with mock.patch(
            "django.contrib.admin.ModelAdmin.log_change",
            side_effect=[None, DatabaseError],
        ):
            with self.assertRaises(DatabaseError):
                self.client.post(changelist_url, data)
        # Original values are preserved.
        a.refresh_from_db()
        self.assertEqual(a.load, 4)
        self.assertEqual(a.speed, 1)
        b.refresh_from_db()
        self.assertEqual(b.load, 2)
        self.assertEqual(b.speed, 2)

    def test_custom_paginator(self):
        new_parent = Parent.objects.create(name="parent")
        for i in range(1, 201):
            Child.objects.create(name="name %s" % i, parent=new_parent)

        request = self.factory.get("/child/")
        request.user = self.superuser
        m = CustomPaginationAdmin(Child, custom_site)

        cl = m.get_changelist_instance(request)
        cl.get_results(request)
        self.assertIsInstance(cl.paginator, CustomPaginator)

    def test_distinct_for_m2m_in_list_filter(self):
        """
        Regression test for #13902: When using a ManyToMany in list_filter,
        results shouldn't appear more than once. Basic ManyToMany.
        """
        blues = Genre.objects.create(name="Blues")
        band = Band.objects.create(name="B.B. King Review", nr_of_members=11)

        band.genres.add(blues)
        band.genres.add(blues)

        m = BandAdmin(Band, custom_site)
        request = self.factory.get("/band/", data={"genres": blues.pk})
        request.user = self.superuser

        cl = m.get_changelist_instance(request)
        cl.get_results(request)

        # There's only one Group instance
        self.assertEqual(cl.result_count, 1)
        # Queryset must be deletable.
        cl.queryset.delete()
        self.assertEqual(cl.queryset.count(), 0)

    def test_distinct_for_through_m2m_in_list_filter(self):
        """
        Regression test for #13902: When using a ManyToMany in list_filter,
        results shouldn't appear more than once. With an intermediate model.
        """
        lead = Musician.objects.create(name="Vox")
        band = Group.objects.create(name="The Hype")
        Membership.objects.create(group=band, music=lead, role="lead voice")
        Membership.objects.create(group=band, music=lead, role="bass player")

        m = GroupAdmin(Group, custom_site)
        request = self.factory.get("/group/", data={"members": lead.pk})
        request.user = self.superuser

        cl = m.get_changelist_instance(request)
        cl.get_results(request)

        # There's only one Group instance
        self.assertEqual(cl.result_count, 1)
        # Queryset must be deletable.
        cl.queryset.delete()
        self.assertEqual(cl.queryset.count(), 0)

    def test_distinct_for_through_m2m_at_second_level_in_list_filter(self):
        """
        When using a ManyToMany in list_filter at the second level behind a
        ForeignKey, distinct() must be called and results shouldn't appear more
        than once.
        """
        lead = Musician.objects.create(name="Vox")
        band = Group.objects.create(name="The Hype")
        Concert.objects.create(name="Woodstock", group=band)
        Membership.objects.create(group=band, music=lead, role="lead voice")
        Membership.objects.create(group=band, music=lead, role="bass player")

        m = ConcertAdmin(Concert, custom_site)
        request = self.factory.get("/concert/", data={"group__members": lead.pk})
        request.user = self.superuser

        cl = m.get_changelist_instance(request)
        cl.get_results(request)

        # There's only one Concert instance
        self.assertEqual(cl.result_count, 1)
        # Queryset must be deletable.
        cl.queryset.delete()
        self.assertEqual(cl.queryset.count(), 0)

    def test_distinct_for_inherited_m2m_in_list_filter(self):
        """
        Regression test for #13902: When using a ManyToMany in list_filter,
        results shouldn't appear more than once. Model managed in the
        admin inherits from the one that defines the relationship.
        """
        lead = Musician.objects.create(name="John")
        four = Quartet.objects.create(name="The Beatles")
        Membership.objects.create(group=four, music=lead, role="lead voice")
        Membership.objects.create(group=four, music=lead, role="guitar player")

        m = QuartetAdmin(Quartet, custom_site)
        request = self.factory.get("/quartet/", data={"members": lead.pk})
        request.user = self.superuser

        cl = m.get_changelist_instance(request)
        cl.get_results(request)

        # There's only one Quartet instance
        self.assertEqual(cl.result_count, 1)
        # Queryset must be deletable.
        cl.queryset.delete()
        self.assertEqual(cl.queryset.count(), 0)

    def test_distinct_for_m2m_to_inherited_in_list_filter(self):
        """
        Regression test for #13902: When using a ManyToMany in list_filter,
        results shouldn't appear more than once. Target of the relationship
        inherits from another.
        """
        lead = ChordsMusician.objects.create(name="Player A")
        three = ChordsBand.objects.create(name="The Chords Trio")
        Invitation.objects.create(band=three, player=lead, instrument="guitar")
        Invitation.objects.create(band=three, player=lead, instrument="bass")

        m = ChordsBandAdmin(ChordsBand, custom_site)
        request = self.factory.get("/chordsband/", data={"members": lead.pk})
        request.user = self.superuser

        cl = m.get_changelist_instance(request)
        cl.get_results(request)

        # There's only one ChordsBand instance
        self.assertEqual(cl.result_count, 1)

    def test_distinct_for_non_unique_related_object_in_list_filter(self):
        """
        Regressions tests for #15819: If a field listed in list_filters
        is a non-unique related object, distinct() must be called.
        """
        parent = Parent.objects.create(name="Mary")
        # Two children with the same name
        Child.objects.create(parent=parent, name="Daniel")
        Child.objects.create(parent=parent, name="Daniel")

        m = ParentAdmin(Parent, custom_site)
        request = self.factory.get("/parent/", data={"child__name": "Daniel"})
        request.user = self.superuser

        cl = m.get_changelist_instance(request)
        # Make sure distinct() was called
        self.assertEqual(cl.queryset.count(), 1)
        # Queryset must be deletable.
        cl.queryset.delete()
        self.assertEqual(cl.queryset.count(), 0)

    def test_changelist_search_form_validation(self):
        m = ConcertAdmin(Concert, custom_site)
        tests = [
            ({SEARCH_VAR: "\x00"}, "Null characters are not allowed."),
            ({SEARCH_VAR: "some\x00thing"}, "Null characters are not allowed."),
        ]
        for case, error in tests:
            with self.subTest(case=case):
                request = self.factory.get("/concert/", case)
                request.user = self.superuser
                request._messages = CookieStorage(request)
                m.get_changelist_instance(request)
                messages = [m.message for m in request._messages]
                self.assertEqual(1, len(messages))
                self.assertEqual(error, messages[0])

    def test_distinct_for_non_unique_related_object_in_search_fields(self):
        """
        Regressions tests for #15819: If a field listed in search_fields
        is a non-unique related object, distinct() must be called.
        """
        parent = Parent.objects.create(name="Mary")
        Child.objects.create(parent=parent, name="Danielle")
        Child.objects.create(parent=parent, name="Daniel")

        m = ParentAdmin(Parent, custom_site)
        request = self.factory.get("/parent/", data={SEARCH_VAR: "daniel"})
        request.user = self.superuser

        cl = m.get_changelist_instance(request)
        # Make sure distinct() was called
        self.assertEqual(cl.queryset.count(), 1)
        # Queryset must be deletable.
        cl.queryset.delete()
        self.assertEqual(cl.queryset.count(), 0)

    def test_distinct_for_many_to_many_at_second_level_in_search_fields(self):
        """
        When using a ManyToMany in search_fields at the second level behind a
        ForeignKey, distinct() must be called and results shouldn't appear more
        than once.
        """
        lead = Musician.objects.create(name="Vox")
        band = Group.objects.create(name="The Hype")
        Concert.objects.create(name="Woodstock", group=band)
        Membership.objects.create(group=band, music=lead, role="lead voice")
        Membership.objects.create(group=band, music=lead, role="bass player")

        m = ConcertAdmin(Concert, custom_site)
        request = self.factory.get("/concert/", data={SEARCH_VAR: "vox"})
        request.user = self.superuser

        cl = m.get_changelist_instance(request)
        # There's only one Concert instance
        self.assertEqual(cl.queryset.count(), 1)
        # Queryset must be deletable.
        cl.queryset.delete()
        self.assertEqual(cl.queryset.count(), 0)

    def test_multiple_search_fields(self):
        """
        All rows containing each of the searched words are returned, where each
        word must be in one of search_fields.
        """
        band_duo = Group.objects.create(name="Duo")
        band_hype = Group.objects.create(name="The Hype")
        mary = Musician.objects.create(name="Mary Halvorson")
        jonathan = Musician.objects.create(name="Jonathan Finlayson")
        band_duo.members.set([mary, jonathan])
        Concert.objects.create(name="Tiny desk concert", group=band_duo)
        Concert.objects.create(name="Woodstock concert", group=band_hype)
        # FK lookup.
        concert_model_admin = ConcertAdmin(Concert, custom_site)
        concert_model_admin.search_fields = ["group__name", "name"]
        # Reverse FK lookup.
        group_model_admin = GroupAdmin(Group, custom_site)
        group_model_admin.search_fields = ["name", "concert__name", "members__name"]
        for search_string, result_count in (
            ("Duo Concert", 1),
            ("Tiny Desk Concert", 1),
            ("Concert", 2),
            ("Other Concert", 0),
            ("Duo Woodstock", 0),
        ):
            with self.subTest(search_string=search_string):
                # FK lookup.
                request = self.factory.get(
                    "/concert/", data={SEARCH_VAR: search_string}
                )
                request.user = self.superuser
                concert_changelist = concert_model_admin.get_changelist_instance(
                    request
                )
                self.assertEqual(concert_changelist.queryset.count(), result_count)
                # Reverse FK lookup.
                request = self.factory.get("/group/", data={SEARCH_VAR: search_string})
                request.user = self.superuser
                group_changelist = group_model_admin.get_changelist_instance(request)
                self.assertEqual(group_changelist.queryset.count(), result_count)
        # Many-to-many lookup.
        for search_string, result_count in (
            ("Finlayson Duo Tiny", 1),
            ("Finlayson", 1),
            ("Finlayson Hype", 0),
            ("Jonathan Finlayson Duo", 1),
            ("Mary Jonathan Duo", 0),
            ("Oscar Finlayson Duo", 0),
        ):
            with self.subTest(search_string=search_string):
                request = self.factory.get("/group/", data={SEARCH_VAR: search_string})
                request.user = self.superuser
                group_changelist = group_model_admin.get_changelist_instance(request)
                self.assertEqual(group_changelist.queryset.count(), result_count)

    def test_pk_in_search_fields(self):
        band = Group.objects.create(name="The Hype")
        Concert.objects.create(name="Woodstock", group=band)

        m = ConcertAdmin(Concert, custom_site)
        m.search_fields = ["group__pk"]

        request = self.factory.get("/concert/", data={SEARCH_VAR: band.pk})
        request.user = self.superuser
        cl = m.get_changelist_instance(request)
        self.assertEqual(cl.queryset.count(), 1)

        request = self.factory.get("/concert/", data={SEARCH_VAR: band.pk + 5})
        request.user = self.superuser
        cl = m.get_changelist_instance(request)
        self.assertEqual(cl.queryset.count(), 0)

    def test_builtin_lookup_in_search_fields(self):
        band = Group.objects.create(name="The Hype")
        concert = Concert.objects.create(name="Woodstock", group=band)

        m = ConcertAdmin(Concert, custom_site)
        m.search_fields = ["name__iexact"]

        request = self.factory.get("/", data={SEARCH_VAR: "woodstock"})
        request.user = self.superuser
        cl = m.get_changelist_instance(request)
        self.assertCountEqual(cl.queryset, [concert])

        request = self.factory.get("/", data={SEARCH_VAR: "wood"})
        request.user = self.superuser
        cl = m.get_changelist_instance(request)
        self.assertCountEqual(cl.queryset, [])

    def test_custom_lookup_in_search_fields(self):
        band = Group.objects.create(name="The Hype")
        concert = Concert.objects.create(name="Woodstock", group=band)

        m = ConcertAdmin(Concert, custom_site)
        m.search_fields = ["group__name__cc"]
        with register_lookup(Field, Contains, lookup_name="cc"):
            request = self.factory.get("/", data={SEARCH_VAR: "Hype"})
            request.user = self.superuser
            cl = m.get_changelist_instance(request)
            self.assertCountEqual(cl.queryset, [concert])

            request = self.factory.get("/", data={SEARCH_VAR: "Woodstock"})
            request.user = self.superuser
            cl = m.get_changelist_instance(request)
            self.assertCountEqual(cl.queryset, [])

    def test_spanning_relations_with_custom_lookup_in_search_fields(self):
        hype = Group.objects.create(name="The Hype")
        concert = Concert.objects.create(name="Woodstock", group=hype)
        vox = Musician.objects.create(name="Vox", age=20)
        Membership.objects.create(music=vox, group=hype)
        # Register a custom lookup on IntegerField to ensure that field
        # traversing logic in ModelAdmin.get_search_results() works.
        with register_lookup(IntegerField, Exact, lookup_name="exactly"):
            m = ConcertAdmin(Concert, custom_site)
            m.search_fields = ["group__members__age__exactly"]

            request = self.factory.get("/", data={SEARCH_VAR: "20"})
            request.user = self.superuser
            cl = m.get_changelist_instance(request)
            self.assertCountEqual(cl.queryset, [concert])

            request = self.factory.get("/", data={SEARCH_VAR: "21"})
            request.user = self.superuser
            cl = m.get_changelist_instance(request)
            self.assertCountEqual(cl.queryset, [])

    def test_custom_lookup_with_pk_shortcut(self):
        self.assertEqual(CharPK._meta.pk.name, "char_pk")  # Not equal to 'pk'.
        m = admin.ModelAdmin(CustomIdUser, custom_site)

        abc = CharPK.objects.create(char_pk="abc")
        abcd = CharPK.objects.create(char_pk="abcd")
        m = admin.ModelAdmin(CharPK, custom_site)
        m.search_fields = ["pk__exact"]

        request = self.factory.get("/", data={SEARCH_VAR: "abc"})
        request.user = self.superuser
        cl = m.get_changelist_instance(request)
        self.assertCountEqual(cl.queryset, [abc])

        request = self.factory.get("/", data={SEARCH_VAR: "abcd"})
        request.user = self.superuser
        cl = m.get_changelist_instance(request)
        self.assertCountEqual(cl.queryset, [abcd])

    def test_exact_lookup_with_invalid_value(self):
        Child.objects.create(name="Test", age=10)
        m = admin.ModelAdmin(Child, custom_site)
        m.search_fields = ["pk__exact"]

        request = self.factory.get("/", data={SEARCH_VAR: "foo"})
        request.user = self.superuser

        # Invalid values are gracefully ignored.
        cl = m.get_changelist_instance(request)
        self.assertCountEqual(cl.queryset, [])

    def test_exact_lookup_mixed_terms(self):
        """
        Multi-term search validates each term independently.

        For 'foo 123' with search_fields=['name__icontains', 'age__exact']:
        - 'foo': age lookup skipped (invalid), name lookup used
        - '123': both lookups used (valid for age)
        No Cast should be used; invalid lookups are simply skipped.
        """
        child = Child.objects.create(name="foo123", age=123)
        Child.objects.create(name="other", age=456)
        m = admin.ModelAdmin(Child, custom_site)
        m.search_fields = ["name__icontains", "age__exact"]

        request = self.factory.get("/", data={SEARCH_VAR: "foo 123"})
        request.user = self.superuser

        # One result matching on foo and 123.
        cl = m.get_changelist_instance(request)
        self.assertCountEqual(cl.queryset, [child])

        # "xyz" - invalid for age (skipped), no match for name either.
        request = self.factory.get("/", data={SEARCH_VAR: "xyz"})
        request.user = self.superuser
        cl = m.get_changelist_instance(request)
        self.assertCountEqual(cl.queryset, [])

    def test_exact_boolean_lookup_is_case_insensitive(self):
        """
        Exact lookups on BooleanField use formfield().to_python() for lenient
        parsing. Using model field's to_python() would reject 'FALSE' whereas
        the admin's form field accepts it.
        """
        obj_not_nullable = UnorderedObject.objects.create(bool=False)
        UnorderedObject.objects.create(bool=True)
        m = admin.ModelAdmin(UnorderedObject, custom_site)
        m.search_fields = ["bool__exact"]

        # Nullable boolean field.
        obj_nullable = Quartet.objects.create(plays_weddings=False)
        Quartet.objects.create(plays_weddings=True)
        m_nullable = admin.ModelAdmin(Quartet, custom_site)
        m_nullable.search_fields = ["plays_weddings__exact"]

        for obj, model_admin in (obj_not_nullable, m), (obj_nullable, m_nullable):
            with self.subTest(obj=obj):
                # 'FALSE' accepted by form field but rejected by model field.
                request = self.factory.get("/", data={SEARCH_VAR: "FALSE"})
                request.user = self.superuser

                cl = model_admin.get_changelist_instance(request)
                self.assertCountEqual(cl.queryset, [obj])

    def test_exact_boolean_lookup_explicit_none(self):
        UnorderedObject.objects.create(bool=False)
        UnorderedObject.objects.create(bool=True)
        m = admin.ModelAdmin(UnorderedObject, custom_site)
        m.search_fields = ["bool__exact"]

        request = self.factory.get("/", data={SEARCH_VAR: "None"})
        request.user = self.superuser

        cl = m.get_changelist_instance(request)
        self.assertCountEqual(cl.queryset, [])

        # Nullable boolean field.
        obj = Quartet.objects.create()
        Quartet.objects.create(plays_weddings=True)
        m = admin.ModelAdmin(Quartet, custom_site)
        m.search_fields = ["plays_weddings__exact"]

        request = self.factory.get("/", data={SEARCH_VAR: "None"})
        request.user = self.superuser

        cl = m.get_changelist_instance(request)
        self.assertCountEqual(cl.queryset, [obj])

    @skipUnlessDBFeature("supports_primitives_in_json_field")
    def test_exact_lookup_validates_each_field_independently(self):
        """
        Each field validates the search term independently without leaking
        converted values between fields.

        "3." is valid for IntegerField (converts to 3) but invalid for
        JSONField. The converted value must not leak to the JSONField check.
        """
        # obj_int has int_field=3, should match "3." via IntegerField.
        obj_int = MixedFieldsModel.objects.create(
            int_field=3, json_field={"key": "value"}
        )
        # obj_json has json_field=3, should NOT match "3." because "3." is
        # invalid JSON.
        MixedFieldsModel.objects.create(int_field=99, json_field=3)
        m = admin.ModelAdmin(MixedFieldsModel, custom_site)
        m.search_fields = ["int_field__exact", "json_field__exact"]

        # "3." is valid for int (becomes 3) but invalid JSON.
        # Only obj_int should match via int_field.
        request = self.factory.get("/", data={SEARCH_VAR: "3."})
        request.user = self.superuser

        cl = m.get_changelist_instance(request)
        self.assertCountEqual(cl.queryset, [obj_int])

    def test_exact_lookup_for_choices_field(self):
        """
        Search terms that aren't valid for an exact lookup on a field with
        choices are skipped instead of crashing the changelist.
        """
        john = MixedFieldsModel.objects.create(name="john", choice_field=1)
        mary = MixedFieldsModel.objects.create(name="mary", choice_field=2)
        m = admin.ModelAdmin(MixedFieldsModel, custom_site)
        m.search_fields = ["name", "choice_field__exact"]

        for search_term, expected_result in [
            ("john", [john]),
            ("mary", [mary]),
            ("1", [john]),
            ("2", [mary]),
            ("random", []),
        ]:
            request = self.factory.get("/", data={SEARCH_VAR: search_term})
            request.user = self.superuser
            with self.subTest(search_term=search_term):
                cl = m.get_changelist_instance(request)
                self.assertCountEqual(cl.queryset, expected_result)

    def test_exact_lookup_for_choices_field_changelist_view(self):
        """
        The changelist view doesn't crash on a search term that isn't valid
        for an exact lookup on a field with choices.
        """
        self.client.force_login(self.superuser)
        john = MixedFieldsModel.objects.create(name="john", choice_field=1)
        MixedFieldsModel.objects.create(name="mary", choice_field=2)
        url = reverse("admin:admin_changelist_mixedfieldsmodel_changelist")

        response = self.client.get(url, {SEARCH_VAR: "john"})

        self.assertEqual(response.status_code, 200)
        self.assertCountEqual(response.context["cl"].queryset, [john])

    def test_exact_lookup_for_boolean_field(self):
        """
        Arbitrary search terms don't match every row with a True value for an
        exact lookup on a BooleanField, while explicit boolean terms do match.
        """
        john = OrderedObject.objects.create(name="john", bool=True)
        mary = OrderedObject.objects.create(name="mary", bool=True)
        pete = OrderedObject.objects.create(name="pete", bool=False)
        m = admin.ModelAdmin(OrderedObject, custom_site)
        m.search_fields = ["name", "bool__exact"]

        for search_term, expected_result in [
            ("john", [john]),
            ("mary", [mary]),
            ("random", []),
            ("true", [john, mary]),
            ("True", [john, mary]),
            ("1", [john, mary]),
            ("false", [pete]),
            ("False", [pete]),
            ("0", [pete]),
        ]:
            request = self.factory.get("/", data={SEARCH_VAR: search_term})
            request.user = self.superuser
            with self.subTest(search_term=search_term):
                cl = m.get_changelist_instance(request)
                self.assertCountEqual(cl.queryset, expected_result)

    def test_exact_lookup_for_null_boolean_field(self):
        """
        Arbitrary search terms don't match every row with a None value for an
        exact lookup on a nullable BooleanField, while explicit terms do match.
        """
        Quartet.objects.create(plays_weddings=None)
        model_admin = admin.ModelAdmin(Quartet, custom_site)
        model_admin.search_fields = ["plays_weddings__exact"]

        request = self.factory.get("/", data={SEARCH_VAR: "arbitrary"})
        request.user = self.superuser
        cl = model_admin.get_changelist_instance(request)
        self.assertCountEqual(cl.queryset, [])

    def test_search_with_exact_lookup_for_non_string_field(self):
        child = Child.objects.create(name="Asher", age=11)
        model_admin = ChildAdmin(Child, custom_site)

        for search_term, expected_result in [
            ("11", [child]),
            ("Asher", [child]),
            ("1", []),
            ("A", []),
            ("random", []),
        ]:
            request = self.factory.get("/", data={SEARCH_VAR: search_term})
            request.user = self.superuser
            with self.subTest(search_term=search_term):
                # 1 query for filtered result, 1 for filtered count, 1 for
                # total count.
                with self.assertNumQueries(3):
                    cl = model_admin.get_changelist_instance(request)
                self.assertCountEqual(cl.queryset, expected_result)

    def test_search_with_exact_lookup_relationship_field(self):
        child = Child.objects.create(name="I am a child", age=11)
        grandchild = GrandChild.objects.create(name="I am a grandchild", parent=child)
        model_admin = GrandChildAdmin(GrandChild, custom_site)

        request = self.factory.get("/", data={SEARCH_VAR: "'I am a child'"})
        request.user = self.superuser
        cl = model_admin.get_changelist_instance(request)
        self.assertCountEqual(cl.queryset, [grandchild])
        for search_term, expected_result in [
            ("11", [grandchild]),
            ("'I am a child'", [grandchild]),
            ("1", []),
            ("A", []),
            ("random", []),
        ]:
            request = self.factory.get("/", data={SEARCH_VAR: search_term})
            request.user = self.superuser
            with self.subTest(search_term=search_term):
                cl = model_admin.get_changelist_instance(request)
                self.assertCountEqual(cl.queryset, expected_result)

    def test_no_distinct_for_m2m_in_list_filter_without_params(self):
        """
        If a ManyToManyField is in list_filter but isn't in any lookup params,
        the changelist's query shouldn't have distinct.
        """
        m = BandAdmin(Band, custom_site)
        for lookup_params in ({}, {"name": "test"}):
            request = self.factory.get("/band/", lookup_params)
            request.user = self.superuser
            cl = m.get_changelist_instance(request)
            self.assertIs(cl.queryset.query.distinct, False)

        # A ManyToManyField in params does have distinct applied.
        request = self.factory.get("/band/", {"genres": "0"})
        request.user = self.superuser
        cl = m.get_changelist_instance(request)
        self.assertIs(cl.queryset.query.distinct, True)

    def test_pagination(self):
        """
        Regression tests for #12893: Pagination in admins changelist doesn't
        use queryset set by modeladmin.
        """
        parent = Parent.objects.create(name="anything")
        for i in range(1, 31):
            Child.objects.create(name="name %s" % i, parent=parent)
            Child.objects.create(name="filtered %s" % i, parent=parent)

        request = self.factory.get("/child/")
        request.user = self.superuser

        # Test default queryset
        m = ChildAdmin(Child, custom_site)
        cl = m.get_changelist_instance(request)
        self.assertEqual(cl.queryset.count(), 60)
        self.assertEqual(cl.paginator.count, 60)
        self.assertEqual(list(cl.paginator.page_range), [1, 2, 3, 4, 5, 6])

        # Test custom queryset
        m = FilteredChildAdmin(Child, custom_site)
        cl = m.get_changelist_instance(request)
        self.assertEqual(cl.queryset.count(), 30)
        self.assertEqual(cl.paginator.count, 30)
        self.assertEqual(list(cl.paginator.page_range), [1, 2, 3])

    def test_pagination_render(self):
        objs = [Swallow(origin=f"Swallow {i}", load=i, speed=i) for i in range(1, 5)]
        Swallow.objects.bulk_create(objs)

        request = self.factory.get("/child/")
        request.user = self.superuser

        admin = SwallowAdmin(Swallow, custom_site)
        cl = admin.get_changelist_instance(request)
        template = Template(
            "{% load admin_list %}{% spaceless %}{% pagination cl %}{% endspaceless %}"
        )
        context = Context({"cl": cl, "opts": cl.opts})
        pagination_output = template.render(context)
        self.assertTrue(
            pagination_output.startswith(
                '<nav class="paginator" aria-labelledby="pagination">'
            )
        )
        self.assertInHTML(
            '<h2 id="pagination" class="visually-hidden">Pagination swallows</h2>',
            pagination_output,
        )
        self.assertTrue(pagination_output.endswith("</nav>"))
        self.assertInHTML(
            '<li><a role="button" href="" aria-current="page">1</a></li>',
            pagination_output,
        )
        self.assertInHTML(
            '<li><a role="button" href="?p=2">2</a></li>',
            pagination_output,
        )
        self.assertEqual(pagination_output.count('aria-current="page"'), 1)
        self.assertEqual(pagination_output.count('href=""'), 1)

    def test_computed_list_display_localization(self):
        """
        Regression test for #13196: output of functions should be  localized
        in the changelist.
        """
        self.client.force_login(self.superuser)
        event = Event.objects.create(date=datetime.date.today())
        response = self.client.get(reverse("admin:admin_changelist_event_changelist"))
        self.assertContains(response, formats.localize(event.date))
        self.assertNotContains(response, str(event.date))

    def test_dynamic_list_display(self):
        """
        Regression tests for #14206: dynamic list_display support.
        """
        parent = Parent.objects.create(name="parent")
        for i in range(10):
            Child.objects.create(name="child %s" % i, parent=parent)

        user_noparents = self._create_superuser("noparents")
        user_parents = self._create_superuser("parents")

        # Test with user 'noparents'
        m = custom_site.get_model_admin(Child)
        request = self._mocked_authenticated_request("/child/", user_noparents)
        response = m.changelist_view(request)
        self.assertNotContains(response, "Parent object")

        list_display = m.get_list_display(request)
        list_display_links = m.get_list_display_links(request, list_display)
        self.assertEqual(list_display, ["name", "age"])
        self.assertEqual(list_display_links, ["name"])

        # Test with user 'parents'
        m = DynamicListDisplayChildAdmin(Child, custom_site)
        request = self._mocked_authenticated_request("/child/", user_parents)
        response = m.changelist_view(request)
        self.assertContains(response, "Parent object")

        custom_site.unregister(Child)

        list_display = m.get_list_display(request)
        list_display_links = m.get_list_display_links(request, list_display)
        self.assertEqual(list_display, ("parent", "name", "age"))
        self.assertEqual(list_display_links, ["parent"])

        # Test default implementation
        custom_site.register(Child, ChildAdmin)
        m = custom_site.get_model_admin(Child)
        request = self._mocked_authenticated_request("/child/", user_noparents)
        response = m.changelist_view(request)
        self.assertContains(response, "Parent object")

    def test_show_all(self):
        parent = Parent.objects.create(name="anything")
        for i in range(1, 31):
            Child.objects.create(name="name %s" % i, parent=parent)
            Child.objects.create(name="filtered %s" % i, parent=parent)

        # Add "show all" parameter to request
        request = self.factory.get("/child/", data={ALL_VAR: ""})
        request.user = self.superuser

        # Test valid "show all" request (number of total objects is under max)
        m = ChildAdmin(Child, custom_site)
        m.list_max_show_all = 200
        # 200 is the max we'll pass to ChangeList
        cl = m.get_changelist_instance(request)
        cl.get_results(request)
        self.assertEqual(len(cl.result_list), 60)

        # Test invalid "show all" request (number of total objects over max)
        # falls back to paginated pages
        m = ChildAdmin(Child, custom_site)
        m.list_max_show_all = 30
        # 30 is the max we'll pass to ChangeList for this test
        cl = m.get_changelist_instance(request)
        cl.get_results(request)
        self.assertEqual(len(cl.result_list), 10)

    def test_dynamic_list_display_links(self):
        """
        Regression tests for #16257: dynamic list_display_links support.
        """
        parent = Parent.objects.create(name="parent")
        children = []
        for i in range(1, 10):
            children.append(
                Child.objects.create(name="child %s" % i, parent=parent, age=i + 1)
            )

        m = DynamicListDisplayLinksChildAdmin(Child, custom_site)
        superuser = self._create_superuser("superuser")
        request = self._mocked_authenticated_request("/child/", superuser)
        response = m.changelist_view(request)
        for child in children:
            link = reverse("admin:admin_changelist_child_change", args=(child.pk,))
            # "age" is in list_display_links.
            self.assertContains(response, '<a href="%s">%s</a>' % (link, child.age))

        list_display = m.get_list_display(request)
        list_display_links = m.get_list_display_links(request, list_display)
        self.assertEqual(list_display, ("parent", "name", "age"))
        self.assertEqual(list_display_links, ["age"])

    def test_no_list_display_links(self):
        """#15185 -- Allow no links from the 'change list' view grid."""
        p = Parent.objects.create(name="parent")
        m = NoListDisplayLinksParentAdmin(Parent, custom_site)
        superuser = self._create_superuser("superuser")
        request = self._mocked_authenticated_request("/parent/", superuser)
        response = m.changelist_view(request)
        link = reverse("admin:admin_changelist_parent_change", args=(p.pk,))
        self.assertNotContains(response, '<a href="%s">' % link)

    def test_link_field_display_links(self):
        self.client.force_login(self.superuser)
        g = Genre.objects.create(
            name="Blues",
            file="documents/blues_history.txt",
            url="http://blues_history.com",
        )
        response = self.client.get(reverse("admin:admin_changelist_genre_changelist"))
        self.assertContains(
            response,
            '<a href="/admin/admin_changelist/genre/%s/change/">'
            "documents/blues_history.txt</a>" % g.pk,
        )
        self.assertContains(
            response,
            '<a href="/admin/admin_changelist/genre/%s/change/">'
            "http://blues_history.com</a>" % g.pk,
        )

    def test_clear_all_filters_link(self):
        self.client.force_login(self.superuser)
        url = reverse("admin:auth_user_changelist")
        response = self.client.get(url)
        self.assertNotContains(response, "&#10006; Clear all filters")
        link = '<a href="%s">&#10006; Clear all filters</a>'
        for data, href in (
            ({"is_staff__exact": "0"}, "?"),
            (
                {"is_staff__exact": "0", "username__startswith": "test"},
                "?username__startswith=test",
            ),
            (
                {"is_staff__exact": "0", SEARCH_VAR: "test"},
                "?%s=test" % SEARCH_VAR,
            ),
            (
                {"is_staff__exact": "0", IS_POPUP_VAR: "id"},
                "?%s=id" % IS_POPUP_VAR,
            ),
        ):
            with self.subTest(data=data):
                response = self.client.get(url, data=data)
                self.assertContains(response, link % href)

    def test_clear_all_filters_link_callable_filter(self):
        self.client.force_login(self.superuser)
        url = reverse("admin:admin_changelist_band_changelist")
        response = self.client.get(url)
        self.assertNotContains(response, "&#10006; Clear all filters")
        link = '<a href="%s">&#10006; Clear all filters</a>'
        for data, href in (
            ({"nr_of_members_partition": "5"}, "?"),
            (
                {"nr_of_members_partition": "more", "name__startswith": "test"},
                "?name__startswith=test",
            ),
            (
                {"nr_of_members_partition": "5", IS_POPUP_VAR: "id"},
                "?%s=id" % IS_POPUP_VAR,
            ),
        ):
            with self.subTest(data=data):
                response = self.client.get(url, data=data)
                self.assertContains(response, link % href)

    def test_no_clear_all_filters_link(self):
        self.client.force_login(self.superuser)
        url = reverse("admin:auth_user_changelist")
        link = ">&#10006; Clear all filters</a>"
        for data in (
            {SEARCH_VAR: "test"},
            {ORDER_VAR: "-1"},
            {TO_FIELD_VAR: "id"},
            {PAGE_VAR: "1"},
            {IS_POPUP_VAR: "1"},
            {IS_FACETS_VAR: ""},
            {"username__startswith": "test"},
        ):
            with self.subTest(data=data):
                response = self.client.get(url, data=data)
                self.assertNotContains(response, link)

    def test_tuple_list_display(self):
        swallow = Swallow.objects.create(origin="Africa", load="12.34", speed="22.2")
        swallow2 = Swallow.objects.create(origin="Africa", load="12.34", speed="22.2")
        swallow_o2o = SwallowOneToOne.objects.create(swallow=swallow2)

        model_admin = SwallowAdmin(Swallow, custom_site)
        superuser = self._create_superuser("superuser")
        request = self._mocked_authenticated_request("/swallow/", superuser)
        response = model_admin.changelist_view(request)
        # just want to ensure it doesn't blow up during rendering
        self.assertContains(response, str(swallow.origin))
        self.assertContains(response, str(swallow.load))
        self.assertContains(response, str(swallow.speed))
        # Reverse one-to-one relations should work.
        self.assertContains(response, '<td class="field-swallowonetoone">-</td>')
        self.assertContains(
            response, '<td class="field-swallowonetoone">%s</td>' % swallow_o2o
        )

    def test_multiuser_edit(self):
        """
        Simultaneous edits of list_editable fields on the changelist by
        different users must not result in one user's edits creating a new
        object instead of modifying the correct existing object (#11313).
        """
        # To replicate this issue, simulate the following steps:
        # 1. User1 opens an admin changelist with list_editable fields.
        # 2. User2 edits object "Foo" such that it moves to another page in
        #    the pagination order and saves.
        # 3. User1 edits object "Foo" and saves.
        # 4. The edit made by User1 does not get applied to object "Foo" but
        #    instead is used to create a new object (bug).

        # For this test, order the changelist by the 'speed' attribute and
        # display 3 objects per page (SwallowAdmin.list_per_page = 3).

        # Setup the test to reflect the DB state after step 2 where User2 has
        # edited the first swallow object's speed from '4' to '1'.
        a = Swallow.objects.create(origin="Swallow A", load=4, speed=1)
        b = Swallow.objects.create(origin="Swallow B", load=2, speed=2)
        c = Swallow.objects.create(origin="Swallow C", load=5, speed=5)
        d = Swallow.objects.create(origin="Swallow D", load=9, speed=9)

        superuser = self._create_superuser("superuser")
        self.client.force_login(superuser)
        changelist_url = reverse("admin:admin_changelist_swallow_changelist")

        # Send the POST from User1 for step 3. It's still using the changelist
        # ordering from before User2's edits in step 2.
        data = {
            "form-TOTAL_FORMS": "3",
            "form-INITIAL_FORMS": "3",
            "form-MIN_NUM_FORMS": "0",
            "form-MAX_NUM_FORMS": "1000",
            "form-0-uuid": str(d.pk),
            "form-1-uuid": str(c.pk),
            "form-2-uuid": str(a.pk),
            "form-0-load": "9.0",
            "form-0-speed": "9.0",
            "form-1-load": "5.0",
            "form-1-speed": "5.0",
            "form-2-load": "5.0",
            "form-2-speed": "4.0",
            "_save": "Save",
        }
        response = self.client.post(
            changelist_url, data, follow=True, extra={"o": "-2"}
        )

        # The object User1 edited in step 3 is displayed on the changelist and
        # has the correct edits applied.
        self.assertContains(response, "1 swallow was changed successfully.")
        self.assertContains(response, a.origin)
        a.refresh_from_db()
        self.assertEqual(a.load, float(data["form-2-load"]))
        self.assertEqual(a.speed, float(data["form-2-speed"]))
        b.refresh_from_db()
        self.assertEqual(b.load, 2)
        self.assertEqual(b.speed, 2)
        c.refresh_from_db()
        self.assertEqual(c.load, float(data["form-1-load"]))
        self.assertEqual(c.speed, float(data["form-1-speed"]))
        d.refresh_from_db()
        self.assertEqual(d.load, float(data["form-0-load"]))
        self.assertEqual(d.speed, float(data["form-0-speed"]))
        # No new swallows were created.
        self.assertEqual(len(Swallow.objects.all()), 4)

    def test_get_edited_object_ids(self):
        a = Swallow.objects.create(origin="Swallow A", load=4, speed=1)
        b = Swallow.objects.create(origin="Swallow B", load=2, speed=2)
        c = Swallow.objects.create(origin="Swallow C", load=5, speed=5)
        superuser = self._create_superuser("superuser")
        self.client.force_login(superuser)
        changelist_url = reverse("admin:admin_changelist_swallow_changelist")
        m = SwallowAdmin(Swallow, custom_site)
        data = {
            "form-TOTAL_FORMS": "3",
            "form-INITIAL_FORMS": "3",
            "form-MIN_NUM_FORMS": "0",
            "form-MAX_NUM_FORMS": "1000",
            "form-0-uuid": str(a.pk),
            "form-1-uuid": str(b.pk),
            "form-2-uuid": str(c.pk),
            "form-0-load": "9.0",
            "form-0-speed": "9.0",
            "form-1-load": "5.0",
            "form-1-speed": "5.0",
            "form-2-load": "5.0",
            "form-2-speed": "4.0",
            "_save": "Save",
        }
        request = self.factory.post(changelist_url, data=data)
        pks = m._get_edited_object_pks(request, prefix="form")
        self.assertEqual(sorted(pks), sorted([str(a.pk), str(b.pk), str(c.pk)]))

    def test_get_list_editable_queryset(self):
        a = Swallow.objects.create(origin="Swallow A", load=4, speed=1)
        Swallow.objects.create(origin="Swallow B", load=2, speed=2)
        data = {
            "form-TOTAL_FORMS": "2",
            "form-INITIAL_FORMS": "2",
            "form-MIN_NUM_FORMS": "0",
            "form-MAX_NUM_FORMS": "1000",
            "form-0-uuid": str(a.pk),
            "form-0-load": "10",
            "_save": "Save",
        }
        superuser = self._create_superuser("superuser")
        self.client.force_login(superuser)
        changelist_url = reverse("admin:admin_changelist_swallow_changelist")
        m = SwallowAdmin(Swallow, custom_site)
        request = self.factory.post(changelist_url, data=data)
        queryset = m._get_list_editable_queryset(request, prefix="form")
        self.assertEqual(queryset.count(), 1)
        data["form-0-uuid"] = "INVALD_PRIMARY_KEY"
        # The unfiltered queryset is returned if there's invalid data.
        request = self.factory.post(changelist_url, data=data)
        queryset = m._get_list_editable_queryset(request, prefix="form")
        self.assertEqual(queryset.count(), 2)

    def test_get_list_editable_queryset_with_regex_chars_in_prefix(self):
        a = Swallow.objects.create(origin="Swallow A", load=4, speed=1)
        Swallow.objects.create(origin="Swallow B", load=2, speed=2)
        data = {
            "form$-TOTAL_FORMS": "2",
            "form$-INITIAL_FORMS": "2",
            "form$-MIN_NUM_FORMS": "0",
            "form$-MAX_NUM_FORMS": "1000",
            "form$-0-uuid": str(a.pk),
            "form$-0-load": "10",
            "_save": "Save",
        }
        superuser = self._create_superuser("superuser")
        self.client.force_login(superuser)
        changelist_url = reverse("admin:admin_changelist_swallow_changelist")
        m = SwallowAdmin(Swallow, custom_site)
        request = self.factory.post(changelist_url, data=data)
        queryset = m._get_list_editable_queryset(request, prefix="form$")
        self.assertEqual(queryset.count(), 1)

    def test_changelist_view_list_editable_changed_objects_uses_filter(self):
        """
        list_editable edits use a filtered queryset to limit memory usage.
        """
        a = Swallow.objects.create(origin="Swallow A", load=4, speed=1)
        Swallow.objects.create(origin="Swallow B", load=2, speed=2)
        data = {
            "form-TOTAL_FORMS": "2",
            "form-INITIAL_FORMS": "2",
            "form-MIN_NUM_FORMS": "0",
            "form-MAX_NUM_FORMS": "1000",
            "form-0-uuid": str(a.pk),
            "form-0-load": "10",
            "_save": "Save",
        }
        superuser = self._create_superuser("superuser")
        self.client.force_login(superuser)
        changelist_url = reverse("admin:admin_changelist_swallow_changelist")
        with CaptureQueriesContext(connection) as context:
            response = self.client.post(changelist_url, data=data)
            self.assertEqual(response.status_code, 200)
            self.assertIn("WHERE", context.captured_queries[4]["sql"])
            self.assertIn("IN", context.captured_queries[4]["sql"])
            # Check only the first few characters since the UUID may have
            # dashes.
            self.assertIn(str(a.pk)[:8], context.captured_queries[4]["sql"])

    def test_list_editable_error_title(self):
        a = Swallow.objects.create(origin="Swallow A", load=4, speed=1)
        Swallow.objects.create(origin="Swallow B", load=2, speed=2)
        data = {
            "form-TOTAL_FORMS": "2",
            "form-INITIAL_FORMS": "2",
            "form-MIN_NUM_FORMS": "0",
            "form-MAX_NUM_FORMS": "1000",
            "form-0-uuid": str(a.pk),
            "form-0-load": "invalid",
            "_save": "Save",
        }
        superuser = self._create_superuser("superuser")
        self.client.force_login(superuser)
        changelist_url = reverse("admin:admin_changelist_swallow_changelist")
        response = self.client.post(changelist_url, data=data)
        self.assertContains(response, "Error: Select swallow to change")

    def test_deterministic_order_for_unordered_model(self):
        """
        The primary key is used in the ordering of the changelist's results to
        guarantee a deterministic order, even when the model doesn't have any
        default ordering defined (#17198).
        """
        superuser = self._create_superuser("superuser")

        for counter in range(1, 51):
            UnorderedObject.objects.create(id=counter, bool=True)

        class UnorderedObjectAdmin(admin.ModelAdmin):
            list_per_page = 10

        def check_results_order(ascending=False):
            custom_site.register(UnorderedObject, UnorderedObjectAdmin)
            model_admin = UnorderedObjectAdmin(UnorderedObject, custom_site)
            counter = 0 if ascending else 51
            for page in range(1, 6):
                request = self._mocked_authenticated_request(
                    "/unorderedobject/?p=%s" % page, superuser
                )
                response = model_admin.changelist_view(request)
                for result in response.context_data["cl"].result_list:
                    counter += 1 if ascending else -1
                    self.assertEqual(result.id, counter)
            custom_site.unregister(UnorderedObject)

        # When no order is defined at all, everything is ordered by '-pk'.
        check_results_order()

        # When an order field is defined but multiple records have the same
        # value for that field, make sure everything gets ordered by -pk as
        # well.
        UnorderedObjectAdmin.ordering = ["bool"]
        check_results_order()

        # When order fields are defined, including the pk itself, use them.
        UnorderedObjectAdmin.ordering = ["bool", "-pk"]
        check_results_order()
        UnorderedObjectAdmin.ordering = ["bool", "pk"]
        check_results_order(ascending=True)
        UnorderedObjectAdmin.ordering = ["-id", "bool"]
        check_results_order()
        UnorderedObjectAdmin.ordering = ["id", "bool"]
        check_results_order(ascending=True)

    def test_ordering_from_model_meta(self):
        Swallow.objects.create(origin="Swallow A", load=4, speed=2)
        Swallow.objects.create(origin="Swallow B", load=2, speed=1)
        Swallow.objects.create(origin="Swallow C", load=5, speed=1)
        m = SwallowAdmin(Swallow, custom_site)
        request = self._mocked_authenticated_request("/swallow/?o=", self.superuser)
        changelist = m.get_changelist_instance(request)
        queryset = changelist.get_queryset(request)
        self.assertQuerySetEqual(
            queryset,
            [(1.0, 2.0), (1.0, 5.0), (2.0, 4.0)],
            lambda s: (s.speed, s.load),
        )

    def test_deterministic_order_for_model_ordered_by_its_manager(self):
        """
        The primary key is used in the ordering of the changelist's results to
        guarantee a deterministic order, even when the model has a manager that
        defines a default ordering (#17198).
        """
        superuser = self._create_superuser("superuser")

        for counter in range(1, 51):
            OrderedObject.objects.create(id=counter, bool=True, number=counter)

        class OrderedObjectAdmin(admin.ModelAdmin):
            list_per_page = 10

        def check_results_order(ascending=False):
            custom_site.register(OrderedObject, OrderedObjectAdmin)
            model_admin = OrderedObjectAdmin(OrderedObject, custom_site)
            counter = 0 if ascending else 51
            for page in range(1, 6):
                request = self._mocked_authenticated_request(
                    "/orderedobject/?p=%s" % page, superuser
                )
                response = model_admin.changelist_view(request)
                for result in response.context_data["cl"].result_list:
                    counter += 1 if ascending else -1
                    self.assertEqual(result.id, counter)
            custom_site.unregister(OrderedObject)

        # When no order is defined at all, use the model's default ordering
        # (i.e. 'number').
        check_results_order(ascending=True)

        # When an order field is defined but multiple records have the same
        # value for that field, make sure everything gets ordered by -pk as
        # well.
        OrderedObjectAdmin.ordering = ["bool"]
        check_results_order()

        # When order fields are defined, including the pk itself, use them.
        OrderedObjectAdmin.ordering = ["bool", "-pk"]
        check_results_order()
        OrderedObjectAdmin.ordering = ["bool", "pk"]
        check_results_order(ascending=True)
        OrderedObjectAdmin.ordering = ["-id", "bool"]
        check_results_order()
        OrderedObjectAdmin.ordering = ["id", "bool"]
        check_results_order(ascending=True)

    def test_dynamic_list_filter(self):
        """
        Regression tests for ticket #17646: dynamic list_filter support.
        """
        parent = Parent.objects.create(name="parent")
        for i in range(10):
            Child.objects.create(name="child %s" % i, parent=parent)

        user_noparents = self._create_superuser("noparents")
        user_parents = self._create_superuser("parents")

        # Test with user 'noparents'
        m = DynamicListFilterChildAdmin(Child, custom_site)
        request = self._mocked_authenticated_request("/child/", user_noparents)
        response = m.changelist_view(request)
        self.assertEqual(response.context_data["cl"].list_filter, ["name", "age"])

        # Test with user 'parents'
        m = DynamicListFilterChildAdmin(Child, custom_site)
        request = self._mocked_authenticated_request("/child/", user_parents)
        response = m.changelist_view(request)
        self.assertEqual(
            response.context_data["cl"].list_filter, ("parent", "name", "age")
        )

    def test_dynamic_search_fields(self):
        child = self._create_superuser("child")
        m = DynamicSearchFieldsChildAdmin(Child, custom_site)
        request = self._mocked_authenticated_request("/child/", child)
        response = m.changelist_view(request)
        self.assertEqual(response.context_data["cl"].search_fields, ("name", "age"))

    def test_pagination_page_range(self):
        """
        Regression tests for ticket #15653: ensure the number of pages
        generated for changelist views are correct.
        """
        # instantiating and setting up ChangeList object
        m = GroupAdmin(Group, custom_site)
        request = self.factory.get("/group/")
        request.user = self.superuser
        cl = m.get_changelist_instance(request)
        cl.list_per_page = 10

        ELLIPSIS = cl.paginator.ELLIPSIS
        for number, pages, expected in [
            (1, 1, []),
            (1, 2, [1, 2]),
            (6, 11, [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]),
            (6, 12, [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]),
            (6, 13, [1, 2, 3, 4, 5, 6, 7, 8, 9, ELLIPSIS, 12, 13]),
            (7, 12, [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]),
            (7, 13, [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13]),
            (7, 14, [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, ELLIPSIS, 13, 14]),
            (8, 13, [1, 2, ELLIPSIS, 5, 6, 7, 8, 9, 10, 11, 12, 13]),
            (8, 14, [1, 2, ELLIPSIS, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14]),
            (8, 15, [1, 2, ELLIPSIS, 5, 6, 7, 8, 9, 10, 11, ELLIPSIS, 14, 15]),
        ]:
            with self.subTest(number=number, pages=pages):
                # assuming exactly `pages * cl.list_per_page` objects
                Group.objects.all().delete()
                for i in range(pages * cl.list_per_page):
                    Group.objects.create(name="test band")

                # setting page number and calculating page range
                cl.page_num = number
                cl.get_results(request)
                self.assertEqual(list(pagination(cl)["page_range"]), expected)

    def test_object_tools_displayed_no_add_permission(self):
        """
        When ModelAdmin.has_add_permission() returns False, the object-tools
        block is still shown.
        """
        superuser = self._create_superuser("superuser")
        m = EventAdmin(Event, custom_site)
        request = self._mocked_authenticated_request("/event/", superuser)
        self.assertFalse(m.has_add_permission(request))
        response = m.changelist_view(request)
        self.assertIn('<ul class="object-tools">', response.rendered_content)
        # The "Add" button inside the object-tools shouldn't appear.
        self.assertNotIn("Add event", response.rendered_content)

    def test_search_help_text(self):
        superuser = self._create_superuser("superuser")
        m = BandAdmin(Band, custom_site)
        # search_fields without search_help_text.
        m.search_fields = ["name"]
        request = self._mocked_authenticated_request("/band/", superuser)
        response = m.changelist_view(request)
        self.assertIsNone(response.context_data["cl"].search_help_text)
        self.assertNotContains(response, '<div class="help id="searchbar_helptext">')
        # search_fields with search_help_text.
        m.search_help_text = "Search help text"
        request = self._mocked_authenticated_request("/band/", superuser)
        response = m.changelist_view(request)
        self.assertEqual(
            response.context_data["cl"].search_help_text, "Search help text"
        )
        self.assertContains(
            response, '<div class="help" id="searchbar_helptext">Search help text</div>'
        )
        self.assertContains(
            response,
            '<input type="text" size="40" name="q" value="" id="searchbar" '
            'aria-describedby="searchbar_helptext">',
        )

    def test_search_role(self):
        m = BandAdmin(Band, custom_site)
        m.search_fields = ["name"]
        request = self._mocked_authenticated_request("/band/", self.superuser)
        response = m.changelist_view(request)
        self.assertContains(
            response,
            '<h2 id="changelist-search-form" class="visually-hidden">Search bands</h2>',
        )
        self.assertContains(
            response,
            '<form id="changelist-search" method="get" role="search" '
            'aria-labelledby="changelist-search-form">',
        )

    def test_search_bar_total_link_preserves_options(self):
        self.client.force_login(self.superuser)
        url = reverse("admin:auth_user_changelist")
        for data, href in (
            ({"is_staff__exact": "0"}, "?"),
            ({"is_staff__exact": "0", IS_POPUP_VAR: "1"}, f"?{IS_POPUP_VAR}=1"),
            ({"is_staff__exact": "0", IS_FACETS_VAR: ""}, f"?{IS_FACETS_VAR}"),
            (
                {"is_staff__exact": "0", IS_POPUP_VAR: "1", IS_FACETS_VAR: ""},
                f"?{IS_POPUP_VAR}=1&{IS_FACETS_VAR}",
            ),
        ):
            with self.subTest(data=data):
                response = self.client.get(url, data=data)
                self.assertContains(
                    response, f'0 results (<a href="{href}">1 total</a>)'
                )

    def test_list_display_related_field(self):
        parent = Parent.objects.create(name="I am your father")
        child = Child.objects.create(name="I am your child", parent=parent)
        GrandChild.objects.create(name="I am your grandchild", parent=child)
        request = self._mocked_authenticated_request("/grandchild/", self.superuser)

        m = GrandChildAdmin(GrandChild, custom_site)
        response = m.changelist_view(request)
        self.assertContains(response, parent.name)
        self.assertContains(response, child.name)
        self.assertContains(
            response, '<th scope="col" class="sortable column-parent__name">'
        )
        self.assertContains(
            response,
            '<th scope="col" class="sortable column-parent__parent__name">',
        )

    def test_list_display_related_field_null(self):
        GrandChild.objects.create(name="I am parentless", parent=None)
        request = self._mocked_authenticated_request("/grandchild/", self.superuser)

        m = GrandChildAdmin(GrandChild, custom_site)
        response = m.changelist_view(request)
        self.assertContains(response, '<td class="field-parent__name">-</td>')
        self.assertContains(response, '<td class="field-parent__parent__name">-</td>')

    def test_list_display_related_field_ordering(self):
        parent_a = Parent.objects.create(name="Alice")
        parent_z = Parent.objects.create(name="Zara")
        Child.objects.create(name="Alice's child", parent=parent_a)
        Child.objects.create(name="Zara's child", parent=parent_z)

        class ChildAdmin(admin.ModelAdmin):
            list_display = ["name", "parent__name"]
            list_per_page = 1

        m = ChildAdmin(Child, custom_site)

        # Order ascending.
        request = self._mocked_authenticated_request("/grandchild/?o=1", self.superuser)
        response = m.changelist_view(request)
        self.assertContains(response, parent_a.name)
        self.assertNotContains(response, parent_z.name)

        # Order descending.
        request = self._mocked_authenticated_request(
            "/grandchild/?o=-1", self.superuser
        )
        response = m.changelist_view(request)
        self.assertNotContains(response, parent_a.name)
        self.assertContains(response, parent_z.name)

    def test_list_display_related_field_ordering_fields(self):
        class ChildAdmin(admin.ModelAdmin):
            list_display = ["name", "parent__name"]
            ordering = ["parent__name"]

        m = ChildAdmin(Child, custom_site)
        request = self._mocked_authenticated_request("/", self.superuser)
        cl = m.get_changelist_instance(request)
        self.assertEqual(cl.get_ordering_field_columns(), {2: "asc"})

    def test_list_display_first_degree_relation(self):
        parent = Parent.objects.create(name="I am your parent")
        child = Child.objects.create(name="I am your child", parent=parent)
        grand = GrandChild.objects.create(name="I am your grandchild", parent=child)
        GrandChild.objects.create(name="has sibling", parent=child, sibling=grand)

        class GrandChildAdmin(admin.ModelAdmin):
            list_display = ["name", "sibling"]

        m = GrandChildAdmin(GrandChild, custom_site)
        request = self._mocked_authenticated_request("/grandchild/", self.superuser)
        response = m.changelist_view(request)
        self.assertContains(response, '<h2 class="main">I am your grandchild')

    def test_list_display_second_degree_relation(self):
        parent = Parent.objects.create(name="I am your parent")
        child = Child.objects.create(name="I am your child", parent=parent)
        GrandChild.objects.create(name="I am your grandchild", parent=child)

        class GrandChildAdmin(admin.ModelAdmin):
            list_display = ["name", "parent__parent"]

        m = GrandChildAdmin(GrandChild, custom_site)
        request = self._mocked_authenticated_request("/grandchild/", self.superuser)
        response = m.changelist_view(request)
        self.assertNotContains(response, "Child object")
        self.assertContains(response, "Parent object")

    def test_list_display_related_field_uses_display_for_field(self):
        # Related fields must be rendered with display_for_field(), not
        # display_for_value(), so field-specific formatting, such as FileField
        # links, is preserved.
        genre = Genre.objects.create(name="Rock", file="documents/test.txt")
        Musician.objects.create(name="John", genre=genre)

        class MusicianAdmin(admin.ModelAdmin):
            list_display = ["name", "genre__file"]

        m = MusicianAdmin(Musician, custom_site)
        request = self._mocked_authenticated_request("/musician/", self.superuser)
        response = m.changelist_view(request)
        self.assertContains(
            response,
            '<a href="/documents/test.txt">documents/test.txt</a>',
            html=True,
        )

    def test_list_display_related_field_boolean_display(self):
        """
        Related boolean fields (parent__is_active) display boolean icons.
        """
        parent = Parent.objects.create(name="Test Parent")
        child_active = Child.objects.create(
            name="Active Child", parent=parent, is_active=True
        )
        child_inactive = Child.objects.create(
            name="Inactive Child", parent=parent, is_active=False
        )

        class GrandChildAdmin(admin.ModelAdmin):
            list_display = ["name", "parent__is_active"]

        GrandChild.objects.create(name="GrandChild of Active", parent=child_active)
        GrandChild.objects.create(name="GrandChild of Inactive", parent=child_inactive)

        m = GrandChildAdmin(GrandChild, custom_site)
        request = self._mocked_authenticated_request("/grandchild/", self.superuser)
        response = m.changelist_view(request)

        # Boolean icons are rendered using img tags with specific alt text.
        self.assertContains(response, 'alt="True"')
        self.assertContains(response, 'alt="False"')
        # Ensure "True" and "False" text are NOT in the response.
        self.assertNotContains(response, ">True<")
        self.assertNotContains(response, ">False<")


@override_settings(ROOT_URLCONF="admin_changelist.urls")
class ListEditableRelatedChoicesTests(TestCase):
    databases = {"default", "other"}

    @classmethod
    def setUpTestData(cls):
        cls.superuser = User.objects.create_superuser(username="super", password="xxx")
        cls.groups = [Group.objects.create(name=f"Group {i}") for i in range(3)]
        cls.concerts = [
            Concert.objects.create(name=f"Concert {i}", group=group)
            for i, group in enumerate(cls.groups)
        ]

    def get_model_admin(self, customize_field=None, **attrs):
        """
        Return a ModelAdmin with an editable group. customize_field is called
        with the group form field and the index of each row.
        """
        concerts = self.concerts

        class ConcertForm(forms.ModelForm):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                if customize_field:
                    index = concerts.index(self.instance)
                    customize_field(self.fields["group"], index)

        class ListEditableConcertAdmin(admin.ModelAdmin):
            list_display = ["name", "group"]
            list_editable = ["group"]
            ordering = ["pk"]

            def get_changelist_form(self, request, **kwargs):
                return ConcertForm

        return type("ConcertAdmin", (ListEditableConcertAdmin,), attrs)(
            Concert, custom_site
        )

    def render_changelist(self, model_admin, data=None):
        """
        Return the rendered formset and the number of queries that fetched
        groups.
        """
        path = "/admin/admin_changelist/concert/"
        factory = RequestFactory()
        request = factory.get(path) if data is None else factory.post(path, data)
        request.user = self.superuser
        request._dont_enforce_csrf_checks = True
        with CaptureQueriesContext(connection) as context:
            response = model_admin.changelist_view(request)
            response.render()
        table = connection.ops.quote_name(Group._meta.db_table)
        group_queries = [query for query in context if f"FROM {table}" in query["sql"]]
        return response, len(group_queries)

    def get_labels(self, response):
        """Return the sorted non-empty labels offered by each row."""
        labels = []
        for form in response.context_data["cl"].formset.forms:
            choices = form.fields["group"].widget.choices
            labels.append(sorted(label for value, label in choices if value != ""))
        return labels

    def assertGroupSelected(self, response, index, group):
        self.assertContains(
            response,
            f'<option value="{group.pk}" selected>{group}</option>',
            count=1,
            html=True,
        )
        form = response.context_data["cl"].formset.forms[index]
        self.assertEqual(str(form["group"].value()), str(group.pk))

    def test_choices_fetched_once(self):
        """Rows offering the same related objects share a query (#13871)."""
        response, group_queries = self.render_changelist(self.get_model_admin())
        self.assertEqual(group_queries, 1)
        self.assertEqual(
            self.get_labels(response), [["Group 0", "Group 1", "Group 2"]] * 3
        )
        for i, group in enumerate(self.groups):
            self.assertGroupSelected(response, i, group)

    def test_choices_fetched_once_radio_fields(self):
        model_admin = self.get_model_admin(
            get_changelist_form=admin.ModelAdmin.get_changelist_form,
            radio_fields={"group": admin.VERTICAL},
        )
        response, group_queries = self.render_changelist(model_admin)
        self.assertEqual(group_queries, 1)
        self.assertContains(response, 'type="radio"', count=9)

    def test_choices_fetched_once_limit_choices_to(self):
        limit_choices_to = mock.Mock(return_value={"name__in": ["Group 0", "Group 2"]})
        remote_field = Concert._meta.get_field("group").remote_field
        with mock.patch.object(remote_field, "limit_choices_to", limit_choices_to):
            response, group_queries = self.render_changelist(self.get_model_admin())
        self.assertEqual(group_queries, 1)
        self.assertEqual(limit_choices_to.call_count, 3)
        self.assertEqual(self.get_labels(response), [["Group 0", "Group 2"]] * 3)

    def test_choices_fetched_once_with_errors(self):
        """Redisplaying invalid forms doesn't fetch the choices per row."""
        data = {
            "form-TOTAL_FORMS": "3",
            "form-INITIAL_FORMS": "3",
            "_save": "Save",
        }
        for i, concert in enumerate(self.concerts):
            data[f"form-{i}-id"] = str(concert.pk)
            data[f"form-{i}-group"] = str(self.groups[2 - i].pk)
        data["form-1-group"] = "-1"
        response, group_queries = self.render_changelist(self.get_model_admin(), data)
        # Validation fetches the group of each row and, when it's valid, checks
        # that it exists.
        self.assertEqual(group_queries, 3 + 2 + 1)
        self.assertContains(response, "Select a valid choice.")
        self.assertGroupSelected(response, 0, self.groups[2])
        self.assertGroupSelected(response, 2, self.groups[0])

    def test_no_fields_for_unchangeable_rows(self):
        def has_change_permission(self, request, obj=None):
            return obj is None or obj.name != "Concert 1"

        response, group_queries = self.render_changelist(
            self.get_model_admin(has_change_permission=has_change_permission)
        )
        self.assertEqual(group_queries, 1)
        self.assertContains(response, '<select name="form-', count=2)

    def test_choices_customized_per_row(self):
        """Rows keep their own queryset and labels."""

        def customize_field(field, index):
            field.queryset = Group.objects.exclude(name=f"Group {index // 2}")
            field.label_from_instance = lambda obj: f"{obj} for {index}"

        response, group_queries = self.render_changelist(
            self.get_model_admin(customize_field)
        )
        self.assertEqual(group_queries, 2)
        self.assertEqual(
            self.get_labels(response),
            [
                ["Group 1 for 0", "Group 2 for 0"],
                ["Group 1 for 1", "Group 2 for 1"],
                ["Group 0 for 2", "Group 2 for 2"],
            ],
        )

    def test_choices_customized_per_row_same_sql(self):
        """
        Querysets that execute the same SQL but return different objects aren't
        shared.
        """
        Group.objects.using("other").create(name="Other group")
        musicians = [Musician.objects.create(name=f"Musician {i}") for i in range(3)]
        for musician in musicians:
            Membership.objects.create(group=self.groups[0], music=musician)

        def model(field, index):
            field.queryset = [User, ProxyUser, User][index].objects.all()
            field.label_from_instance = lambda obj: type(obj).__name__

        def database(field, index):
            field.queryset = Group.objects.using(["default", "other", "default"][index])

        def prefetch(field, index):
            field.queryset = Group.objects.filter(name="Group 0").prefetch_related(
                Prefetch("members", Musician.objects.filter(pk=musicians[index].pk))
            )
            field.label_from_instance = lambda obj: str(obj.members.all()[0])

        all_groups = ["Group 0", "Group 1", "Group 2"]
        tests = [
            (model, [["User"], ["ProxyUser"], ["User"]]),
            (database, [all_groups, ["Other group"], all_groups]),
            (prefetch, [["Musician 0"], ["Musician 1"], ["Musician 2"]]),
        ]
        for customize_field, expected in tests:
            with self.subTest(customize_field.__name__):
                response, _ = self.render_changelist(
                    self.get_model_admin(customize_field)
                )
                self.assertEqual(self.get_labels(response), expected)

    def test_choices_not_shared(self):
        """Choices that can't be shared are rendered as usual."""

        class UnhashableStr(str):
            __hash__ = None

        class UppercaseIterator(ModelChoiceIterator):
            def __iter__(self):
                return ((value, label.upper()) for value, label in super().__iter__())

        def custom_iterator(field, index):
            field.iterator = UppercaseIterator
            field.queryset = Group.objects.all()

        def static_choices(field, index):
            field.choices = [(1, "Static")]

        def empty_queryset(field, index):
            field.queryset = Group.objects.none()

        def unhashable_params(field, index):
            field.queryset = Group.objects.filter(name=UnhashableStr("Group 1"))

        tests = [
            (custom_iterator, ["GROUP 0", "GROUP 1", "GROUP 2"], 3),
            (static_choices, ["Static"], 0),
            (empty_queryset, [], 0),
            (unhashable_params, ["Group 1"], 3),
        ]
        for customize_field, labels, expected_queries in tests:
            with self.subTest(customize_field.__name__):
                response, group_queries = self.render_changelist(
                    self.get_model_admin(customize_field)
                )
                self.assertEqual(group_queries, expected_queries)
                self.assertEqual(self.get_labels(response), [labels] * 3)


class GetAdminLogTests(TestCase):
    def test_custom_user_pk_not_named_id(self):
        """
        {% get_admin_log %} works if the user model's primary key isn't named
        'id'.
        """
        context = Context(
            {
                "user": CustomIdUser(),
                "log_entries": LogEntry.objects.all(),
            }
        )
        template = Template(
            "{% load log %}{% get_admin_log 10 as admin_log for_user user %}"
        )
        # This template tag just logs.
        self.assertEqual(template.render(context), "")

    def test_no_user(self):
        """{% get_admin_log %} works without specifying a user."""
        user = User(username="jondoe", password="secret", email="super@example.com")
        user.save()
        LogEntry.objects.log_actions(user.pk, [user], 1)
        context = Context({"log_entries": LogEntry.objects.all()})
        t = Template(
            "{% load log %}"
            "{% get_admin_log 100 as admin_log %}"
            "{% for entry in admin_log %}"
            "{{ entry|safe }}"
            "{% endfor %}"
        )
        self.assertEqual(t.render(context), "Added “jondoe”.")

    def test_missing_args(self):
        msg = "'get_admin_log' statements require two arguments"
        with self.assertRaisesMessage(TemplateSyntaxError, msg):
            Template("{% load log %}{% get_admin_log 10 as %}")

    def test_non_integer_limit(self):
        msg = "First argument to 'get_admin_log' must be an integer"
        with self.assertRaisesMessage(TemplateSyntaxError, msg):
            Template(
                '{% load log %}{% get_admin_log "10" as admin_log for_user user %}'
            )

    def test_without_as(self):
        msg = "Second argument to 'get_admin_log' must be 'as'"
        with self.assertRaisesMessage(TemplateSyntaxError, msg):
            Template("{% load log %}{% get_admin_log 10 ad admin_log for_user user %}")

    def test_without_for_user(self):
        msg = "Fourth argument to 'get_admin_log' must be 'for_user'"
        with self.assertRaisesMessage(TemplateSyntaxError, msg):
            Template("{% load log %}{% get_admin_log 10 as admin_log foruser user %}")


@override_settings(ROOT_URLCONF="admin_changelist.urls")
class PlaywrightTests(AdminPlaywrightTestCase):
    available_apps = ["admin_changelist"] + AdminPlaywrightTestCase.available_apps

    def setUp(self):
        User.objects.create_superuser(username="super", password="secret", email=None)

    def collapse_filter(self, detail):
        """Collapse a filter and wait for its state to be stored."""
        title = detail.get_attribute("data-filter-title")
        detail.locator("summary").click()
        self.expect(detail).not_to_have_attribute("open")
        self.page.wait_for_function(
            "title => JSON.parse(sessionStorage.getItem("
            "'django.admin.filtersState'))?.[title] === false",
            arg=title,
        )

    def test_add_row_selection(self):
        """
        The status line for selected rows gets updated correctly (#22038).
        """
        self.admin_login(username="super", password="secret")
        self.page.goto(self.live_server_url + reverse("admin:auth_user_changelist"))

        form_id = "#changelist-form"

        # Test amount of rows in the Changelist
        rows = self.page.locator("%s #result_list tbody tr" % form_id)
        self.expect(rows).to_have_count(1)
        row = rows.first

        selection_indicator = self.page.locator("%s .action-counter" % form_id)
        all_selector = self.page.locator("#action-toggle")
        row_selector = self.page.locator(
            "%s #result_list tbody tr:first-child .action-select" % form_id
        )

        # Test current selection
        self.expect(selection_indicator).to_have_text("0 of 1 selected")
        self.expect(all_selector).not_to_be_checked()
        self.expect(row).not_to_have_class("selected")

        # Select a row and check again
        row_selector.click()
        self.expect(selection_indicator).to_have_text("1 of 1 selected")
        self.expect(all_selector).to_be_checked()
        self.expect(row).to_have_class("selected")

        # Deselect a row and check again
        row_selector.click()
        self.expect(selection_indicator).to_have_text("0 of 1 selected")
        self.expect(all_selector).not_to_be_checked()
        self.expect(row).to_have_attribute("class", "")

    def test_modifier_allows_multiple_section(self):
        """
        Selecting a row and then selecting another row whilst holding shift
        should select all rows in-between.
        """
        Parent.objects.bulk_create([Parent(name="parent%d" % i) for i in range(5)])
        self.admin_login(username="super", password="secret")
        self.page.goto(
            self.live_server_url + reverse("admin:admin_changelist_parent_changelist")
        )
        checkboxes = self.page.locator("tr input.action-select")
        self.expect(checkboxes).to_have_count(5)
        all_checkboxes = checkboxes.all()
        for c in all_checkboxes:
            self.expect(c).not_to_be_checked()
        # Check first row. Hold-shift and check next-to-last row.
        all_checkboxes[0].click()
        all_checkboxes[-2].click(modifiers=["Shift"])
        for c in all_checkboxes[:-2]:
            self.expect(c).to_be_checked()
        self.expect(all_checkboxes[-1]).not_to_be_checked()

    def test_selection_counter_is_synced_when_page_is_shown(self):
        self.admin_login(username="super", password="secret")
        self.page.goto(self.live_server_url + reverse("admin:auth_user_changelist"))

        form_id = "#changelist-form"
        first_row_checkbox_selector = (
            f"{form_id} #result_list tbody tr:first-child .action-select"
        )
        selection_indicator_selector = f"{form_id} .action-counter"

        selection_indicator = self.page.locator(selection_indicator_selector)
        row_checkbox = self.page.locator(first_row_checkbox_selector)

        # Select a row.
        row_checkbox.click()
        self.expect(selection_indicator).to_have_text("1 of 1 selected")
        # Go to another page and get back.
        self.page.goto(
            self.live_server_url + reverse("admin:admin_changelist_parent_changelist")
        )
        self.page.go_back()
        # The selection indicator is synced with the selected checkboxes.
        selection_indicator = self.page.locator(selection_indicator_selector)
        row_checkbox = self.page.locator(first_row_checkbox_selector)
        selected_rows = 1 if row_checkbox.is_checked() else 0
        self.expect(selection_indicator).to_have_text(f"{selected_rows} of 1 selected")

    def test_select_all_across_pages(self):
        Parent.objects.bulk_create([Parent(name="parent%d" % i) for i in range(101)])
        self.admin_login(username="super", password="secret")
        self.page.goto(
            self.live_server_url + reverse("admin:admin_changelist_parent_changelist")
        )

        selection_indicator = self.page.locator(".action-counter").first
        select_all_indicator = self.page.locator(".actions .all").first
        question = self.page.locator(".actions > .question").first
        clear = self.page.locator(".actions > .clear").first
        select_all = self.page.locator("#action-toggle")
        select_across = self.page.locator("[name='select_across']").all()

        self.expect(question).to_be_hidden()
        self.expect(clear).to_be_hidden()
        self.expect(select_all).not_to_be_checked()
        for hidden_input in select_across:
            self.expect(hidden_input).to_have_value("0")
        self.expect(selection_indicator).to_be_visible()
        self.expect(selection_indicator).to_have_text("0 of 100 selected")
        self.expect(select_all_indicator).to_be_hidden()

        select_all.click()
        self.expect(question).to_be_visible()
        self.expect(clear).to_be_hidden()
        self.expect(select_all).to_be_checked()
        for hidden_input in select_across:
            self.expect(hidden_input).to_have_value("0")
        self.expect(selection_indicator).to_be_visible()
        self.expect(selection_indicator).to_have_text("100 of 100 selected")
        self.expect(select_all_indicator).to_be_hidden()

        question.click()
        self.expect(question).to_be_hidden()
        self.expect(clear).to_be_visible()
        self.expect(select_all).to_be_checked()
        for hidden_input in select_across:
            self.expect(hidden_input).to_have_value("1")
        self.expect(selection_indicator).to_be_hidden()
        self.expect(select_all_indicator).to_be_visible()

        clear.click()
        self.expect(question).to_be_hidden()
        self.expect(clear).to_be_hidden()
        self.expect(select_all).not_to_be_checked()
        for hidden_input in select_across:
            self.expect(hidden_input).to_have_attribute("value", "0")
        self.expect(selection_indicator).to_be_visible()
        self.expect(selection_indicator).to_have_text("0 of 100 selected")
        self.expect(select_all_indicator).to_be_hidden()

    def test_actions_warn_on_pending_edits(self):
        Parent.objects.create(name="foo")
        self.admin_login(username="super", password="secret")
        self.page.goto(
            self.live_server_url + reverse("admin:admin_changelist_parent_changelist")
        )

        self.page.locator("#id_form-0-name").fill("bar")
        self.page.locator("#action-toggle").click()

        self.page.once("dialog", lambda dialog: dialog.dismiss())
        with self.page.expect_event("dialog") as dialog_info:
            self.page.locator('[name="index"]').first.click()
        self.assertEqual(
            dialog_info.value.message,
            "You have unsaved changes on individual editable fields. If you "
            "run an action, your unsaved changes will be lost.",
        )

    def test_save_with_changes_warns_on_pending_action(self):
        Parent.objects.create(name="parent")
        self.admin_login(username="super", password="secret")
        self.page.goto(
            self.live_server_url + reverse("admin:admin_changelist_parent_changelist")
        )

        self.page.locator("#id_form-0-name").fill("other name")
        self.page.locator('[name="action"]').first.select_option("delete_selected")

        self.page.once("dialog", lambda dialog: dialog.dismiss())
        with self.page.expect_event("dialog") as dialog_info:
            self.page.locator('[name="_save"]').first.click()
        self.assertEqual(
            dialog_info.value.message,
            "You have selected an action, but you haven’t saved your "
            "changes to individual fields yet. Please click OK to save. "
            "You’ll need to re-run the action.",
        )

    def test_save_without_changes_warns_on_pending_action(self):
        Parent.objects.create(name="parent")
        self.admin_login(username="super", password="secret")
        self.page.goto(
            self.live_server_url + reverse("admin:admin_changelist_parent_changelist")
        )

        self.page.locator('[name="action"]').first.select_option("delete_selected")

        self.page.once("dialog", lambda dialog: dialog.dismiss())
        with self.page.expect_event("dialog") as dialog_info:
            self.page.locator('[name="_save"]').first.click()
        self.assertEqual(
            dialog_info.value.message,
            "You have selected an action, and you haven’t made any "
            "changes on individual fields. You’re probably looking for "
            "the Run button rather than the Save button.",
        )

    def test_collapse_filters(self):
        self.admin_login(username="super", password="secret")
        self.page.goto(self.live_server_url + reverse("admin:auth_user_changelist"))

        # The UserAdmin has 3 field filters by default: "staff status",
        # "superuser status", and "active".
        details = self.page.locator("details").all()
        # All filters are opened at first.
        for detail in details:
            self.expect(detail).to_have_attribute("open")
        # Collapse "staff' and "superuser" filters.
        for detail in details[:2]:
            self.collapse_filter(detail)
        # Filters are in the same state after refresh.
        self.page.reload()
        self.expect(
            self.page.locator("[data-filter-title='staff status']")
        ).not_to_have_attribute("open")
        self.expect(
            self.page.locator("[data-filter-title='superuser status']")
        ).not_to_have_attribute("open")
        self.expect(
            self.page.locator("[data-filter-title='active']")
        ).to_have_attribute("open")
        # Collapse a filter on another view (Bands).
        self.page.goto(
            self.live_server_url + reverse("admin:admin_changelist_band_changelist")
        )
        detail = self.page.locator("[data-filter-title='number of members']")
        self.collapse_filter(detail)
        # Go to Users view and then, back again to Bands view.
        self.page.goto(self.live_server_url + reverse("admin:auth_user_changelist"))
        self.page.goto(
            self.live_server_url + reverse("admin:admin_changelist_band_changelist")
        )
        # The filter remains in the same state.
        self.expect(
            self.page.locator("[data-filter-title='number of members']")
        ).not_to_have_attribute("open")

    def test_collapse_filter_with_unescaped_title(self):
        self.admin_login(username="super", password="secret")
        changelist_url = reverse("admin:admin_changelist_proxyuser_changelist")
        self.page.goto(self.live_server_url + changelist_url)
        # Title is escaped.
        filter_title = self.page.locator("[data-filter-title='It\\'s OK']")
        self.collapse_filter(filter_title)
        # Filter is in the same state after refresh.
        self.page.reload()
        self.expect(
            self.page.locator("[data-filter-title='It\\'s OK']")
        ).not_to_have_attribute("open")

    def test_list_display_ordering(self):
        parent_a = Parent.objects.create(name="Parent A")
        child_l = Child.objects.create(name="Child L", parent=None)
        child_m = Child.objects.create(name="Child M", parent=parent_a)
        GrandChild.objects.create(name="Grandchild X", parent=child_m)
        GrandChild.objects.create(name="Grandchild Y", parent=child_l)
        GrandChild.objects.create(name="Grandchild Z", parent=None)

        self.admin_login(username="super", password="secret")
        changelist_url = reverse("admin:admin_changelist_grandchild_changelist")
        self.page.goto(self.live_server_url + changelist_url)

        def find_result_row_texts():
            table = self.page.locator("#result_list")
            # Drop header from the result list
            return [
                row.inner_text().replace("\t", " ").strip()
                for row in table.locator("tr").all()[1:]
            ]

        def expected_from_queryset(qs):
            return [
                " ".join("-" if i is None else i for i in item)
                for item in qs.values_list(
                    "name", "parent__name", "parent__parent__name"
                )
            ]

        cases = [
            # Order ascending by `name`.
            ("th.sortable.column-name", ("name",)),
            # Order descending by `name`.
            ("th.sortable.column-name", ("-name",)),
            # Order ascending by `parent__name`.
            ("th.sortable.column-parent__name", ("parent__name", "-name")),
            # Order descending by `parent__name`.
            ("th.sortable.column-parent__name", ("-parent__name", "-name")),
            # Order ascending by `parent__parent__name`.
            (
                "th.sortable.column-parent__parent__name",
                ("parent__parent__name", "-parent__name", "-name"),
            ),
            # Order descending by `parent__parent__name`.
            (
                "th.sortable.column-parent__parent__name",
                ("-parent__parent__name", "-parent__name", "-name"),
            ),
        ]
        for css_selector, ordering in cases:
            with self.subTest(ordering=ordering):
                self.page.locator(css_selector).click()
                self.page.wait_for_load_state("load")
                expected = expected_from_queryset(
                    GrandChild.objects.all().order_by(*ordering)
                )
                self.assertEqual(find_result_row_texts(), expected)
