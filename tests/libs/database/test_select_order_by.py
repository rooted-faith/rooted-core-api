"""_Select.order_by must keep every plain sort column and still support the conditional form."""

from portal.libs.database.aio_orm import _Select
from portal.models.fellowship.fellowship import FellowshipGroup as G


def test_order_by_two_plain_columns_keeps_both() -> None:
    query = _Select([G.id], None, None).order_by(G.created_at, G.id)

    sql = str(query)

    assert "ORDER BY fellowship.\"group\".created_at, fellowship.\"group\".id" in sql


def test_order_by_three_plain_columns_keeps_all() -> None:
    query = _Select([G.id], None, None).order_by(G.created_at, G.id, G.name)

    sql = str(query)

    assert "ORDER BY fellowship.\"group\".created_at, fellowship.\"group\".id, fellowship.\"group\".name" in sql


def test_order_by_list_form_still_works() -> None:
    query = _Select([G.id], None, None).order_by([G.created_at, G.id])

    sql = str(query)

    assert "ORDER BY fellowship.\"group\".created_at, fellowship.\"group\".id" in sql


def test_order_by_conditional_form_applies_when_true() -> None:
    query = _Select([G.id], None, None).order_by(True, lambda: G.created_at)

    sql = str(query)

    assert "ORDER BY fellowship.\"group\".created_at" in sql


def test_order_by_conditional_form_skips_when_false() -> None:
    query = _Select([G.id], None, None).order_by(False, lambda: G.created_at)

    sql = str(query)

    assert "ORDER BY" not in sql
