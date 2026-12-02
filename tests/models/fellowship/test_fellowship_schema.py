"""ORM schema contracts for Fellowship tables."""

from portal.models.fellowship import FellowshipFellowship, FellowshipMembership


def test_fellowship_tables_use_fellowship_schema_and_expected_columns() -> None:
    assert FellowshipFellowship.__table__.schema == "fellowship"
    assert FellowshipFellowship.__tablename__ == "fellowship"
    assert {"name", "description", "discoverability", "is_deleted"} <= set(FellowshipFellowship.__table__.columns.keys())
    assert FellowshipFellowship.__table__.columns["description"].nullable is True

    assert FellowshipMembership.__table__.schema == "fellowship"
    assert FellowshipMembership.__tablename__ == "membership"
    assert {"fellowship_id", "user_id", "role", "covenant_accepted_at", "is_deleted"} <= set(FellowshipMembership.__table__.columns.keys())


def test_preferences_primary_fellowship_column_exists() -> None:
    from portal.models.app import AppUserPreferences

    assert "primary_fellowship_id" in AppUserPreferences.__table__.columns.keys()


def test_admission_tables_live_in_the_fellowship_schema() -> None:
    from portal.models.fellowship import FellowshipApplication, FellowshipInvitation, FellowshipReentryRestriction

    assert {(model.__table__.schema, model.__tablename__) for model in (FellowshipInvitation, FellowshipApplication, FellowshipReentryRestriction)} == {
        ("fellowship", "invitation"),
        ("fellowship", "application"),
        ("fellowship", "reentry_restriction"),
    }
    assert "name" in FellowshipInvitation.__table__.columns.keys()
    assert FellowshipInvitation.__table__.columns["name"].nullable is True
    assert FellowshipInvitation.__table__.columns["name"].type.length == 40
    assert FellowshipInvitation.__table__.columns["usage_count"].nullable is False
    assert "uq_invitation_active_permanent_policy" in {index.name for index in FellowshipInvitation.__table__.indexes}


def test_group_table_and_membership_group_affiliation() -> None:
    from portal.models.fellowship import FellowshipGroup

    assert (FellowshipGroup.__table__.schema, FellowshipGroup.__tablename__) == ("fellowship", "group")
    assert {"fellowship_id", "name", "archived_at"} <= set(FellowshipGroup.__table__.columns.keys())
    assert FellowshipMembership.__table__.columns["group_id"].nullable
    constraint_names = {constraint.name for constraint in FellowshipMembership.__table__.constraints}
    assert {"fk_membership_group_id_fellowship_id_group", "ck_membership_group_leader_has_group"} <= constraint_names


def test_publication_tables_keep_one_fellowship_and_a_fixed_audience() -> None:
    from portal.models.fellowship import FellowshipPublication, FellowshipPublicationAudienceGroup

    assert {(model.__table__.schema, model.__tablename__) for model in (FellowshipPublication, FellowshipPublicationAudienceGroup)} == {
        ("fellowship", "publication"),
        ("fellowship", "publication_audience_group"),
    }
    assert FellowshipPublication.__table__.columns["author_user_id"].nullable
    assert {
        "ck_publication_kind",
        "ck_publication_audience_scope",
        "ck_publication_status",
        "ck_publication_lesson_date_share_only",
        "ck_publication_pinned_announcement_only",
        "uq_publication_id_fellowship_id",
    } <= {constraint.name for constraint in FellowshipPublication.__table__.constraints}
    audience_fks = {tuple(element.parent.name for element in fk.elements) for fk in FellowshipPublicationAudienceGroup.__table__.foreign_key_constraints}
    assert audience_fks == {("publication_id", "fellowship_id"), ("group_id", "fellowship_id")}


def test_care_tables_key_on_membership_and_keep_request_and_tracking_apart() -> None:
    from portal.models.fellowship import FellowshipCareRequest, FellowshipCareTracking

    assert {(model.__table__.schema, model.__tablename__) for model in (FellowshipCareRequest, FellowshipCareTracking)} == {
        ("fellowship", "care_request"),
        ("fellowship", "care_tracking"),
    }
    for model in (FellowshipCareRequest, FellowshipCareTracking):
        [foreign_key] = model.__table__.columns["membership_id"].foreign_keys
        assert (foreign_key.target_fullname, foreign_key.ondelete) == ("fellowship.membership.id", "CASCADE")
    assert "uq_care_request_open_membership" in {index.name for index in FellowshipCareRequest.__table__.indexes}
    assert "uq_care_tracking_membership" in {index.name for index in FellowshipCareTracking.__table__.indexes}
    columns = set(FellowshipCareRequest.__table__.columns.keys()) | set(FellowshipCareTracking.__table__.columns.keys())
    assert not {"note", "notes", "content", "body"} & columns


def test_notification_preferences_key_on_membership_and_default_every_switch_on() -> None:
    from portal.domain.fellowship.notifications import NotificationCategory
    from portal.models.fellowship import FellowshipNotificationPreference

    table = FellowshipNotificationPreference.__table__
    assert (table.schema, FellowshipNotificationPreference.__tablename__) == ("fellowship", "notification_preference")
    [foreign_key] = table.columns["membership_id"].foreign_keys
    assert (foreign_key.target_fullname, foreign_key.ondelete) == ("fellowship.membership.id", "CASCADE")
    assert "uq_notification_preference_membership" in {index.name for index in table.indexes}
    assert table.columns["paused"].server_default.arg.text == "false"
    for category in NotificationCategory:
        column = table.columns[category.value]
        assert (column.nullable, column.server_default.arg.text) == (False, "true")
    assert not {"read_at", "is_read", "token", "reminder_enabled"} & set(table.columns.keys())


def test_prayer_and_comment_tables_hang_off_one_publication() -> None:
    from portal.models.fellowship import FellowshipPublication, FellowshipPublicationComment, FellowshipPublicationPrayer

    assert {(model.__table__.schema, model.__tablename__) for model in (FellowshipPublicationComment, FellowshipPublicationPrayer)} == {
        ("fellowship", "publication_comment"),
        ("fellowship", "publication_prayer"),
    }
    assert {
        "ck_publication_prayer_outcome_prayer_only",
        "ck_publication_prayer_outcome",
        "ck_publication_answered_at_matches_outcome",
        "ck_publication_answer_note_answered_only",
    } <= {constraint.name for constraint in FellowshipPublication.__table__.constraints}
    assert "uq_publication_prayer_publication_id_user_id" in {constraint.name for constraint in FellowshipPublicationPrayer.__table__.constraints}
    comment_fks = {tuple(element.parent.name for element in fk.elements): fk.ondelete for fk in FellowshipPublicationComment.__table__.foreign_key_constraints}
    assert comment_fks == {("publication_id", "fellowship_id"): "CASCADE", ("author_user_id",): "CASCADE", ("author_membership_id",): "SET NULL"}
    [prayer_user_fk] = FellowshipPublicationPrayer.__table__.columns["user_id"].foreign_keys
    assert prayer_user_fk.ondelete == "CASCADE"


def test_report_table_keeps_its_target_in_one_fellowship_and_one_open_report_per_reporter() -> None:
    from portal.domain.fellowship.constants import ReportReason, ReportStatus
    from portal.models.fellowship import FellowshipReport

    table = FellowshipReport.__table__
    assert (table.schema, FellowshipReport.__tablename__) == ("fellowship", "report")
    target_fks = {tuple(element.parent.name for element in fk.elements): fk for fk in table.foreign_key_constraints}
    assert target_fks[("publication_id", "fellowship_id")].ondelete == "CASCADE"
    [reviewer] = table.columns["reviewed_by_admin_user_id"].foreign_keys
    assert (reviewer.target_fullname, reviewer.ondelete) == ("auth.user.id", "SET NULL")
    [reporter] = table.columns["reporter_user_id"].foreign_keys
    assert (reporter.target_fullname, reporter.ondelete) == ("app.user.id", "SET NULL")
    checks = {constraint.name: str(constraint.sqltext) for constraint in table.constraints if constraint.name and constraint.name.startswith("ck_")}
    assert [reason.value for reason in ReportReason] == ["spam", "harassment", "hate", "sexual_content", "violence_or_harm", "privacy_disclosure", "other"]
    assert all(f"'{reason.value}'" in checks["ck_report_reason"] for reason in ReportReason)
    assert "privacy_disclosure" in (table.columns["reason"].comment or "")
    assert all(f"'{status.value}'" in checks["ck_report_status"] for status in ReportStatus)
    assert "ck_report_reviewed_at_matches_status" in checks
    [open_pair] = [index for index in table.indexes if index.name == "uq_report_open_publication_reporter"]
    assert open_pair.unique and [column.name for column in open_pair.columns] == ["publication_id", "reporter_user_id"]
    # The report points at the publication; it never copies the author's text.
    assert not {"body", "title", "author_user_id"} & set(table.columns.keys())
