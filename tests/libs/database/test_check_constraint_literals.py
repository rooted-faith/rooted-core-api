"""Comparing a model CHECK with PostgreSQL's rewritten copy by the quoted values they allow (alembic/env.py)."""

import pytest

from portal.libs.database.check_constraint_literals import changed_check_literals

KIND_IN_MODEL = "kind IN ('post', 'share', 'announcement', 'prayer')"
KIND_IN_DB = "((kind)::text = ANY ((ARRAY['post'::character varying, 'share'::character varying, 'announcement'::character varying])::text[]))"


def test_a_value_added_to_an_in_list_is_reported() -> None:
    assert changed_check_literals(KIND_IN_MODEL, KIND_IN_DB) == "allowed values added: 'prayer'"


def test_a_value_removed_is_reported() -> None:
    assert changed_check_literals(
        "status IN ('active')", "((status)::text = ANY ((ARRAY['active'::character varying, 'hidden'::character varying])::text[]))"
    ) == ("allowed values removed: 'hidden'")


@pytest.mark.parametrize(
    ("model", "database"),
    [
        (
            "kind IN ('post', 'share', 'announcement')",
            "((kind)::text = ANY ((ARRAY['post'::character varying, 'share'::character varying, 'announcement'::character varying])::text[]))",
        ),
        ("(status = 'cancelled') = (cancelled_at IS NOT NULL)", "((((status)::text = 'cancelled'::text)) = (cancelled_at IS NOT NULL))"),
        (
            "(prayer_outcome IS NOT DISTINCT FROM 'answered') = (answered_at IS NOT NULL)",
            "((NOT ((prayer_outcome)::text IS DISTINCT FROM 'answered'::text)) = (answered_at IS NOT NULL))",
        ),
        ("kind = 'share' OR lesson_date IS NULL", "(((kind)::text = 'share'::text) OR (lesson_date IS NULL))"),
        ("group_id IS NOT NULL OR role <> 'group_leader'", "((group_id IS NOT NULL) OR ((role)::text <> 'group_leader'::text))"),
        ("length(name) > 0", "(length((name)::text) > 0)"),
    ],
)
def test_rewritten_but_equal_checks_are_not_reported(model, database) -> None:
    assert changed_check_literals(model, database) is None


def test_quoted_quotes_and_order_do_not_matter() -> None:
    assert changed_check_literals("name IN ('it''s', 'b')", "((name)::text = ANY ((ARRAY['b'::text, 'it''s'::text])::text[]))") is None
