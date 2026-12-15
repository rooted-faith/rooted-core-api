"""ORM schema tests for journal.personal_prayers and journal.personal_prayer_events."""

from portal.models import PersonalPrayer, PersonalPrayerEvent


def _single_fk(table, column: str):
    fks = [fk for fk in table.foreign_keys if fk.parent.name == column]
    assert len(fks) == 1
    return fks[0]


def _check_texts(table) -> set[str]:
    return {str(constraint.sqltext) for constraint in table.constraints if constraint.__class__.__name__ == "CheckConstraint"}


def test_personal_prayer_is_owned_by_an_end_user_and_starts_ongoing():
    table = PersonalPrayer.__table__

    assert table.schema == "journal"
    assert table.name == "personal_prayers"
    assert {"id", "user_id", "date", "title", "body", "status", "created_at", "updated_at"} <= set(table.c.keys())
    for column in ("user_id", "date", "title", "body", "status"):
        assert table.c[column].nullable is False, column
    assert table.c.title.type.length == 200
    assert table.c.archived_at.nullable is True
    assert table.c.status.server_default.arg.text == "'ongoing'"
    assert "status IN ('ongoing', 'answered', 'released')" in _check_texts(table)

    user_fk = _single_fk(table, "user_id")
    assert user_fk.target_fullname == "app.user.id"
    assert user_fk.ondelete == "CASCADE"


def test_personal_prayer_event_belongs_to_its_prayer_and_cascades_with_it():
    table = PersonalPrayerEvent.__table__

    assert table.schema == "journal"
    assert table.name == "personal_prayer_events"
    assert {"id", "prayer_id", "kind", "date", "body", "created_at", "updated_at"} <= set(table.c.keys())
    for column in ("prayer_id", "kind", "date"):
        assert table.c[column].nullable is False, column
    for column in ("body", "from_status", "to_status"):
        assert table.c[column].nullable is True, column
    checks = _check_texts(table)
    assert "kind IN ('followup', 'status_change', 'archive', 'restore')" in checks
    assert "kind <> 'followup' OR body IS NOT NULL" in checks
    assert "from_status IN ('ongoing', 'answered', 'released')" in checks
    assert "to_status IN ('ongoing', 'answered', 'released')" in checks

    prayer_fk = _single_fk(table, "prayer_id")
    assert prayer_fk.target_fullname == "journal.personal_prayers.id"
    assert prayer_fk.ondelete == "CASCADE"

    assert "ix_personal_prayer_events_prayer_created" in {index.name for index in table.indexes}
