from functools import cached_property

from django.db import DatabaseError, InterfaceError
from django.db.backends.base.features import BaseDatabaseFeatures


class DatabaseFeatures(BaseDatabaseFeatures):
    minimum_database_version = (19,)
    # Oracle crashes with "ORA-00932: inconsistent datatypes: expected - got
    # BLOB" when grouping by LOBs (#24096).
    allows_group_by_lob = False
    # Although GROUP BY select index is supported by Oracle 23c+, it requires
    # GROUP_BY_POSITION_ENABLED to be enabled to avoid backward compatibility
    # issues. Introspection of this settings is not straightforward.
    allows_group_by_select_index = False
    interprets_empty_strings_as_nulls = True
    has_select_for_update = True
    has_select_for_update_nowait = True
    has_select_for_update_skip_locked = True
    has_select_for_update_of = True
    select_for_update_of_column = True
    can_return_columns_from_insert = True
    can_return_rows_from_update = True
    supports_subqueries_in_group_by = False
    ignores_unnecessary_order_by_in_subqueries = False
    supports_tuple_comparison_against_subquery = False
    supports_transactions = True
    supports_timezones = False
    has_native_duration_field = True
    can_defer_constraint_checks = True
    supports_partially_nullable_unique_constraints = False
    supports_deferrable_unique_constraints = True
    truncates_names = True
    supports_comments = True
    supports_independent_comment_alteration = True
    supports_tablespaces = True
    supports_sequence_reset = False
    can_introspect_materialized_views = True
    atomic_transactions = False
    nulls_order_largest = True
    requires_literal_defaults = True
    supports_default_keyword_in_bulk_insert = False
    closed_cursor_error_class = InterfaceError
    # Select for update with limit can be achieved on Oracle, but not with the
    # current backend.
    supports_select_for_update_with_limit = False
    supports_temporal_subtraction = True
    # Oracle doesn't ignore quoted identifiers case but the current backend
    # does by uppercasing all identifiers.
    ignores_table_name_case = True
    supports_index_on_text_field = False
    supports_aggregate_order_by_clause = True
    create_test_procedure_without_params_sql = """
        CREATE PROCEDURE "TEST_PROCEDURE" AS
            V_I INTEGER;
        BEGIN
            V_I := 1;
        END;
    """
    create_test_procedure_with_int_param_sql = """
        CREATE PROCEDURE "TEST_PROCEDURE" (P_I INTEGER) AS
            V_I INTEGER;
        BEGIN
            V_I := P_I;
        END;
    """
    supports_callproc_kwargs = True
    supports_any_value = True
    supports_over_clause = True
    supports_frame_range_fixed_distance = True
    supports_ignore_conflicts = False
    max_query_params = 2**16 - 1
    supports_partial_indexes = False
    supports_virtual_generated_columns = True
    supports_alter_generated_column_data_type = False
    can_rename_index = True
    supports_slicing_ordering_in_compound = True
    requires_compound_order_by_subquery = True
    allows_multiple_constraints_on_same_fields = False
    supports_json_field_contains = False
    supports_collation_on_textfield = False
    supports_on_delete_db_default = False
    supports_no_precision_decimalfield = True
    supports_default_in_bit_aggregations = False
    test_now_utc_template = "CURRENT_TIMESTAMP AT TIME ZONE 'UTC'"

    # For Oracle, `n` is used instead of `s` for newline-sensitive matching.
    regexp_functions_flags_mapping = {"s": "n"}

    django_test_expected_failures = {
        # A bug in Django/oracledb with respect to string handling (#23843).
        "annotations.tests.NonAggregateAnnotationTestCase.test_custom_functions",
        "annotations.tests.NonAggregateAnnotationTestCase."
        "test_custom_functions_can_ref_other_functions",
    }
    insert_test_table_with_defaults = (
        "INSERT INTO {} VALUES (DEFAULT, DEFAULT, DEFAULT)"
    )

    @cached_property
    def supports_json_negative_indexing(self):
        return self.connection.oracle_version >= (21,)

    @cached_property
    def django_test_skips(self):
        skips = {
            "Oracle doesn't support SHA224.": {
                "db_functions.text.test_sha224.SHA224Tests.test_basic",
                "db_functions.text.test_sha224.SHA224Tests.test_transform",
            },
            "Oracle doesn't correctly calculate ISO 8601 week numbering before "
            "1583 (the Gregorian calendar was introduced in 1582).": {
                "db_functions.datetime.test_extract_trunc.DateFunctionTests."
                "test_trunc_week_before_1000",
                "db_functions.datetime.test_extract_trunc."
                "DateFunctionWithTimeZoneTests.test_trunc_week_before_1000",
            },
            "Oracle doesn't support bitwise XOR.": {
                "expressions.tests.ExpressionOperatorTests.test_lefthand_bitwise_xor",
                "expressions.tests.ExpressionOperatorTests."
                "test_lefthand_bitwise_xor_null",
                "expressions.tests.ExpressionOperatorTests."
                "test_lefthand_bitwise_xor_right_null",
            },
            "Oracle requires ORDER BY in row_number, ANSI:SQL doesn't.": {
                "expressions_window.tests.WindowFunctionTests."
                "test_row_number_no_ordering",
                "prefetch_related.tests.PrefetchLimitTests.test_empty_order",
            },
            "Oracle doesn't support changing collations on indexed columns (#33671).": {
                "migrations.test_operations.OperationTests."
                "test_alter_field_pk_fk_db_collation",
            },
            "Oracle doesn't support comparing NCLOB to NUMBER.": {
                "generic_relations_regress.tests.GenericRelationTests."
                "test_textlink_filter",
            },
            "Oracle doesn't support casting filters to NUMBER.": {
                "lookup.tests.LookupQueryingTests.test_aggregate_combined_lookup",
            },
            "Oracle doesn't support some data types (e.g. BOOLEAN, BLOB) in "
            "GeneratedField expressions (ORA-54003).": {
                "schema.tests.SchemaTests.test_add_generated_field_contains",
                "schema.tests.SchemaTests.test_add_generated_field_with_kt_model",
            },
            "Oracle doesn't support lookahead/lookbehind assertions.": {
                "db_functions.text.test_regexpcount.RegexpCountTests.test_lookahead",
                "db_functions.text.test_regexpcount.RegexpCountTests.test_lookbehind",
                "db_functions.text.test_regexplike.RegexpLikeTests.test_lookahead",
                "db_functions.text.test_regexplike.RegexpLikeTests.test_lookbehind",
                "db_functions.text.test_regexpreplace.RegexpReplaceTests."
                "test_lookahead",
                "db_functions.text.test_regexpreplace.RegexpReplaceTests."
                "test_lookbehind",
                "db_functions.text.test_regexpstrindex.RegexpStrIndexTests."
                "test_lookahead",
                "db_functions.text.test_regexpstrindex.RegexpStrIndexTests."
                "test_lookbehind",
                "db_functions.text.test_regexpsubstr.RegexpSubstrTests.test_lookahead",
                "db_functions.text.test_regexpsubstr.RegexpSubstrTests.test_lookbehind",
            },
            "Oracle doesn't support comments in extended regular expressions.": {
                "db_functions.text.test_regexpcount.RegexpCountFlagTests."
                "test_extended_flag_with_comments",
                "db_functions.text.test_regexplike.RegexpLikeFlagTests."
                "test_extended_flag_with_comments",
                "db_functions.text.test_regexpreplace.RegexpReplaceFlagTests."
                "test_extended_flag_with_comments",
                "db_functions.text.test_regexpstrindex.RegexpStrIndexFlagTests."
                "test_extended_flag_with_comments",
                "db_functions.text.test_regexpsubstr.RegexpSubstrFlagTests."
                "test_extended_flag_with_comments",
            },
        }
        if self.connection.oracle_version < (23,):
            skips.update(
                {
                    "Raises ORA-00600 on Oracle < 23c: internal error code.": {
                        "model_fields.test_jsonfield.TestQuerying."
                        "test_usage_in_subquery",
                    },
                }
            )
        if (21,) <= self.connection.oracle_version < (23,):
            skips.update(
                {
                    "Raises ORA-24826 on Oracle 21c: value LOB no longer available": {
                        "db_functions.json.test_json_object.JSONObjectTests."
                        "test_order_by_key",
                        "db_functions.json.test_json_object.JSONObjectTests."
                        "test_order_by_nested_key",
                    },
                },
            )
        if self.connection.is_pool:
            skips.update(
                {
                    "Pooling does not support persistent connections": {
                        "backends.base.test_base.ConnectionHealthChecksTests."
                        "test_health_checks_enabled",
                        "backends.base.test_base.ConnectionHealthChecksTests."
                        "test_health_checks_enabled_errors_occurred",
                        "backends.base.test_base.ConnectionHealthChecksTests."
                        "test_health_checks_disabled",
                        "backends.base.test_base.ConnectionHealthChecksTests."
                        "test_set_autocommit_health_checks_enabled",
                        "servers.tests.LiveServerTestCloseConnectionTest."
                        "test_closes_connections",
                        "backends.oracle.tests.TransactionalTests."
                        "test_password_with_at_sign",
                    },
                }
            )
        if self.connection.is_cluster:
            skips.update(
                {
                    # If not flaky, these tests could be xfailed instead.
                    "Django's sequence reset SQL does not work on RAC": {
                        "servers.tests.LiveServerDatabase.test_database_writes",
                        "servers.tests.LiveServerThreadedTests."
                        "test_check_model_instance_from_subview",
                    },
                }
            )
        return skips

    @cached_property
    def introspected_field_types(self):
        return {
            **super().introspected_field_types,
            "GenericIPAddressField": "CharField",
            "PositiveBigIntegerField": "BigIntegerField",
            "PositiveIntegerField": "IntegerField",
            "PositiveSmallIntegerField": "IntegerField",
            "SmallIntegerField": "IntegerField",
            "TimeField": "DateTimeField",
        }

    @cached_property
    def test_collations(self):
        return {
            "ci": "BINARY_CI",
            "cs": "BINARY",
            "non_default": "SWEDISH_CI",
            "swedish_ci": "SWEDISH_CI",
            "virtual": "SWEDISH_CI" if self.supports_collation_on_charfield else None,
        }

    @cached_property
    def supports_collation_on_charfield(self):
        sql = "SELECT CAST('a' AS VARCHAR2(4001))" + self.bare_select_suffix
        with self.connection.cursor() as cursor:
            try:
                cursor.execute(sql)
            except DatabaseError as e:
                if e.args[0].code == 910:
                    return False
                raise
            return True

    @cached_property
    def supports_primitives_in_json_field(self):
        return self.connection.oracle_version >= (21,)

    @cached_property
    def supports_frame_exclusion(self):
        return self.connection.oracle_version >= (21,)

    @cached_property
    def supports_boolean_expr_in_select_clause(self):
        return self.connection.oracle_version >= (23,)

    @cached_property
    def supports_comparing_boolean_expr(self):
        return self.connection.oracle_version >= (23,)

    @cached_property
    def supports_aggregation_over_interval_types(self):
        return self.connection.oracle_version >= (23,)

    @cached_property
    def bare_select_suffix(self):
        return "" if self.connection.oracle_version >= (23,) else " FROM DUAL"

    @cached_property
    def supports_tuple_lookups(self):
        # Support is known to be missing on 23.2 but available on 23.4.
        return self.connection.oracle_version >= (23, 4)

    @cached_property
    def supports_uuid4_function(self):
        return self.connection.oracle_version >= (23, 9)

    @cached_property
    def supports_uuid4_function_in_default(self):
        return self.connection.oracle_version >= (23, 26, 2)

    @cached_property
    def supports_stored_generated_columns(self):
        return self.connection.oracle_version >= (23, 7)

    @cached_property
    def supports_bit_aggregations(self):
        return self.connection.oracle_version >= (21,)
