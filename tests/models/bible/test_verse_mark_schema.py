"""ORM schema tests for bible.verse_marks (ROO-258)."""

import sqlalchemy as sa

from portal.models import BibleVerseMark


def test_verse_mark_allows_one_row_per_owner_verse_and_kind():
    table = BibleVerseMark.__table__

    assert (table.schema, table.name) == ("bible", "verse_marks")
    unique = {tuple(column.name for column in constraint.columns) for constraint in table.constraints if isinstance(constraint, sa.UniqueConstraint)}
    assert unique == {("user_id", "verse_id", "kind"), ("receipt_id",)}
    assert {name for name, column in table.c.items() if column.nullable} == {"color", "removed_at", "receipt_id"}


def test_verse_mark_goes_with_its_owner_but_blocks_catalog_deletion():
    foreign_keys = {fk.parent.name: (fk.target_fullname, fk.ondelete) for fk in BibleVerseMark.__table__.foreign_keys}

    assert foreign_keys == {"user_id": ("app.user.id", "CASCADE"), "verse_id": ("bible.verses.id", "RESTRICT")}


def test_active_marks_have_a_collection_index():
    index = next(index for index in BibleVerseMark.__table__.indexes if index.name == "ix_verse_marks_active_owner_kind_added")

    assert [str(expression) for expression in index.expressions] == ["verse_marks.user_id", "verse_marks.kind", "created_at DESC", "id DESC"]
    assert str(index.dialect_options["postgresql"]["where"]) == "removed_at IS NULL"


def test_verse_mark_checks_kind_color_and_removal():
    checks = {str(constraint.sqltext) for constraint in BibleVerseMark.__table__.constraints if isinstance(constraint, sa.CheckConstraint)}

    assert checks == {
        "kind IN ('bookmark', 'highlight')",
        "color IN ('yellow', 'green', 'blue', 'purple')",
        "(kind = 'highlight') = (color IS NOT NULL)",
        "removed_at IS NULL OR receipt_id IS NOT NULL",
    }
