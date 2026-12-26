import operator
from functools import cached_property

from django.db import DataError, InterfaceError
from django.db.backends.base.features import BaseDatabaseFeatures
from django.db.backends.postgresql.psycopg_any import is_psycopg3


class DatabaseFeatures(BaseDatabaseFeatures):
    minimum_database_version = (16,)
    allows_group_by_selected_pks = True
    can_return_columns_from_insert = True
    can_return_rows_from_bulk_insert = True
    can_return_rows_from_update = True
    has_real_datatype = True
    has_native_boolean_field = True
    has_native_uuid_field = True
    has_native_duration_field = True
    has_native_json_field = True
    can_defer_constraint_checks = True
    has_select_for_update = True
    has_select_for_update_nowait = True
    has_select_for_update_of = True
    has_select_for_update_skip_locked = True
    has_select_for_no_key_update = True
    can_release_savepoints = True
    supports_comments = True
    supports_independent_comment_alteration = True
    supports_tablespaces = True
    supports_transactions = True
    can_introspect_materialized_views = True
    can_distinct_on_fields = True
    can_rollback_ddl = True
    schema_editor_uses_clientside_param_binding = True
    supports_combined_alters = True
    nulls_order_largest = True
    closed_cursor_error_class = InterfaceError
    greatest_least_ignores_nulls = True
    can_clone_databases = True
    supports_temporal_subtraction = True
    supports_slicing_ordering_in_compound = True
    create_test_procedure_without_params_sql = """
        CREATE FUNCTION test_procedure () RETURNS void AS $$
        DECLARE
            V_I INTEGER;
        BEGIN
            V_I := 1;
        END;
    $$ LANGUAGE plpgsql;"""
    create_test_procedure_with_int_param_sql = """
        CREATE FUNCTION test_procedure (P_I INTEGER) RETURNS void AS $$
        DECLARE
            V_I INTEGER;
        BEGIN
            V_I := P_I;
        END;
    $$ LANGUAGE plpgsql;"""
    requires_casted_case_in_updates = True
    supports_over_clause = True
    supports_frame_exclusion = True
    only_supports_unbounded_with_preceding_and_following = True
    supports_aggregate_filter_clause = True
    supports_aggregate_order_by_clause = True
    supported_explain_formats = {"JSON", "TEXT", "XML", "YAML"}
    supports_deferrable_unique_constraints = True
    has_json_operators = True
    json_key_contains_list_matching_requires_list = True
    supports_update_conflicts = True
    supports_update_conflicts_with_target = True
    supports_covering_indexes = True
    supports_stored_generated_columns = True
    supports_nulls_distinct_unique_constraints = True
    supports_no_precision_decimalfield = True
    can_rename_index = True
    test_collations = {
        "deterministic": "C",
        "non_default": "sv-x-icu",
        "swedish_ci": "sv-x-icu",
        "virtual": "sv-x-icu",
    }
    test_now_utc_template = "STATEMENT_TIMESTAMP() AT TIME ZONE 'UTC'"
    insert_test_table_with_defaults = "INSERT INTO {} DEFAULT VALUES"
    supports_uuid4_function = True

    @cached_property
    def supports_uuid7_function(self):
        return self.is_postgresql_18

    @cached_property
    def supports_uuid7_function_shift(self):
        return self.is_postgresql_18

    @cached_property
    def django_test_skips(self):
        skips = {
            "opclasses are PostgreSQL only.": {
                "indexes.tests.SchemaIndexesNotPostgreSQLTests."
                "test_create_index_ignores_opclasses",
            },
            "PostgreSQL requires casting to text.": {
                "lookup.tests.LookupTests.test_textfield_exact_null",
            },
        }
        if self.connection.settings_dict["OPTIONS"].get("pool"):
            skips.update(
                {
                    "Pool does implicit health checks": {
                        "backends.base.test_base.ConnectionHealthChecksTests."
                        "test_health_checks_enabled",
                        "backends.base.test_base.ConnectionHealthChecksTests."
                        "test_set_autocommit_health_checks_enabled",
                    },
                }
            )
        if self.uses_server_side_binding:
            skips.update(
                {
                    "The actual query cannot be determined for server side bindings": {
                        "backends.base.test_base.ExecuteWrapperTests."
                        "test_wrapper_debug",
                    }
                },
            )
        if self.is_postgresql_19:
            skips.update(
                {
                    "PostgreSQL 19+ forces standard_conforming_strings to be enabled": {
                        "postgres_tests.test_unaccent.UnaccentTest."
                        "test_unaccent_with_conforming_strings_off",
                        "postgres_tests.test_unaccent.UnaccentTextFieldTest."
                        "test_unaccent_with_conforming_strings_off",
                    }
                },
            )
        return skips

    @cached_property
    def django_test_expected_failures(self):
        expected_failures = {
            # Pattern lookups can't handle expressions. e.g. function
            # replace(smallint, unknown, unknown) does not exist
            # LINE 1: ...on"."gt"::text) LIKE '%' ||
            # UPPER(REPLACE(REPLACE(REPLACE(("...
            "lookup.tests.TextLookupsNonStringTests.test_contains_f_expression",
            "lookup.tests.TextLookupsNonStringTests.test_endswith_f_expression",
            "lookup.tests.TextLookupsNonStringTests.test_icontains_f_expression",
            "lookup.tests.TextLookupsNonStringTests.test_iendswith_f_expression",
            "lookup.tests.TextLookupsNonStringTests.test_iendswith_f_expression",
            "lookup.tests.TextLookupsNonStringTests.test_iexact_f_expression",
            "lookup.tests.TextLookupsNonStringTests.test_iregex_f_expression",
            "lookup.tests.TextLookupsNonStringTests.test_istartswith_f_expression",
            "lookup.tests.TextLookupsNonStringTests.test_regex_f_expression",
            "lookup.tests.TextLookupsNonStringTests.test_startswith_f_expression",
        }
        if self.uses_server_side_binding:
            expected_failures.update(
                {
                    # Parameters passed to expressions in SELECT and GROUP BY
                    # clauses are not recognized as the same values when using
                    # server-side binding cursors (#34255).
                    "aggregation.tests.AggregateTestCase."
                    "test_group_by_nested_expression_with_params",
                }
            )
        if not is_psycopg3:
            expected_failures.update(
                {
                    # operator does not exist: bigint[] = integer[]
                    "postgres_tests.test_array.TestQuerying.test_gt",
                    "postgres_tests.test_array.TestQuerying.test_in",
                    "postgres_tests.test_array.TestQuerying.test_lt",
                }
            )
        return expected_failures

    @cached_property
    def uses_server_side_binding(self):
        options = self.connection.settings_dict["OPTIONS"]
        return is_psycopg3 and options.get("server_side_binding") is True

    @cached_property
    def max_query_params(self):
        if self.uses_server_side_binding:
            return 2**16 - 1
        return None

    @cached_property
    def prohibits_null_characters_in_text_exception(self):
        if is_psycopg3:
            return DataError, "PostgreSQL text fields cannot contain NUL (0x00) bytes"
        else:
            return ValueError, "A string literal cannot contain NUL (0x00) characters."

    @cached_property
    def introspected_field_types(self):
        return {
            **super().introspected_field_types,
            "PositiveBigIntegerField": "BigIntegerField",
            "PositiveIntegerField": "IntegerField",
            "PositiveSmallIntegerField": "SmallIntegerField",
        }

    @cached_property
    def is_postgresql_17(self):
        return self.connection.pg_version >= 170000

    @cached_property
    def is_postgresql_18(self):
        return self.connection.pg_version >= 180000

    @cached_property
    def is_postgresql_19(self):
        return self.connection.pg_version >= 190000

    supports_unlimited_charfield = True
    supports_any_value = True
    supports_virtual_generated_columns = property(
        operator.attrgetter("is_postgresql_18")
    )
    supports_uuid4_function_in_default = property(
        operator.attrgetter("supports_uuid4_function")
    )
