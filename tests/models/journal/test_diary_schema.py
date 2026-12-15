"""ORM schema tests for journal.diaries."""

from portal.models import Diary


def test_diary_maps_to_journal_schema_with_required_columns_and_cascade_fk():
    table = Diary.__table__

    assert table.schema == "journal"
    assert table.name == "diaries"
    assert {"id", "user_id", "date", "title", "body", "created_at", "updated_at"} <= set(table.c.keys())
    assert table.c.user_id.nullable is False
    assert table.c.date.nullable is False
    assert table.c.title.nullable is False
    assert table.c.body.nullable is False
    assert table.c.title.type.length == 200

    user_fks = [fk for fk in table.foreign_keys if fk.parent.name == "user_id"]
    assert len(user_fks) == 1
    assert user_fks[0].target_fullname == "app.user.id"
    assert user_fks[0].ondelete == "CASCADE"

    index_names = {index.name for index in table.indexes}
    assert "ix_diaries_user_date_created" in index_names
