"""Publications (Posts, Shares, Announcements, Prayer requests, Gatherings), their audiences, and responses under the fellowship schema."""

import sqlalchemy as sa
from sqlalchemy import Column
from sqlalchemy.dialects.postgresql import UUID

from portal.libs.database.orm import ModelBase
from portal.models.app.user import AppUser
from portal.models.fellowship.fellowship import FellowshipFellowship, FellowshipGroup, FellowshipMembership
from portal.models.mixins import AuditMixin, DeletedMixin


class FellowshipPublication(ModelBase, AuditMixin, DeletedMixin):
    """One publication with a fixed audience and visibility. A Gathering adds its arrangement in publication_gathering."""

    __extra_table_args__ = (
        sa.CheckConstraint("kind IN ('post', 'share', 'announcement', 'prayer', 'gathering')", name="kind"),
        sa.CheckConstraint("audience_scope IN ('fellowship', 'groups')", name="audience_scope"),
        sa.CheckConstraint("status IN ('active', 'hidden', 'withdrawn')", name="status"),
        sa.CheckConstraint("visibility IN ('internal', 'public')", name="visibility"),
        # Only Fellowship-wide Posts, Announcements, and Gatherings may be public (ROO-139); Prayer requests and Shares never.
        sa.CheckConstraint(
            "visibility = 'internal' OR (audience_scope = 'fellowship' AND kind IN ('post', 'announcement', 'gathering'))", name="public_eligible"
        ),
        sa.CheckConstraint("kind = 'share' OR lesson_date IS NULL", name="lesson_date_share_only"),
        sa.CheckConstraint("kind = 'announcement' OR pinned_at IS NULL", name="pinned_announcement_only"),
        sa.CheckConstraint("(kind = 'prayer') = (prayer_outcome IS NOT NULL)", name="prayer_outcome_prayer_only"),
        sa.CheckConstraint("prayer_outcome IS NULL OR prayer_outcome IN ('ongoing', 'answered')", name="prayer_outcome"),
        sa.CheckConstraint("(prayer_outcome IS NOT DISTINCT FROM 'answered') = (answered_at IS NOT NULL)", name="answered_at_matches_outcome"),
        sa.CheckConstraint("answer_note IS NULL OR prayer_outcome = 'answered'", name="answer_note_answered_only"),
        sa.UniqueConstraint("id", "fellowship_id"),
        sa.Index("ix_publication_fellowship_id_kind_created_at", "fellowship_id", "kind", "created_at"),
        sa.Index(
            "ix_publication_public_fellowship_id_created_at",
            "fellowship_id",
            "created_at",
            postgresql_where=sa.text("visibility = 'public' AND status = 'active' AND is_deleted = false"),
        ),
        {"comment": "Fellowship Post, Share, Announcement, Prayer request, or Gathering; audience and visibility are fixed at publication (ADR 0017)"},
    )

    fellowship_id = Column(UUID, sa.ForeignKey(FellowshipFellowship.id, ondelete="CASCADE"), nullable=False, comment="FK to fellowship.fellowship")
    kind = Column(sa.String(32), nullable=False, comment="post|share|announcement|prayer|gathering")
    author_user_id = Column(
        UUID, sa.ForeignKey(AppUser.id, ondelete="SET NULL"), nullable=True, index=True, comment="Author End user (app.user.id); null after account deletion"
    )
    author_membership_id = Column(
        UUID,
        sa.ForeignKey(FellowshipMembership.id, ondelete="SET NULL"),
        nullable=True,
        comment="Membership the author wrote under; own-content rights end with it (leaving and rejoining does not restore them)",
    )
    title = Column(sa.String(120), nullable=True, comment="Optional title")
    body = Column(sa.Text, nullable=False, comment="Author's text; moderators never rewrite it")
    lesson_date = Column(sa.Date, nullable=True, comment="Shares only: Daily lesson calendar date this Share responds to")
    audience_scope = Column(sa.String(16), nullable=False, comment="fellowship|groups; groups are in publication_audience_group")
    visibility = Column(
        sa.String(16),
        nullable=False,
        server_default="internal",
        comment="internal|public; fixed at publication; public allows anonymous reduced reads (ROO-139)",
    )
    status = Column(sa.String(16), nullable=False, server_default="active", comment="active|hidden|withdrawn")
    edited_at = Column(sa.DateTime(timezone=True), nullable=True, comment="Last author edit")
    pinned_at = Column(sa.DateTime(timezone=True), nullable=True, comment="Announcements only: when pinned; null when not pinned")
    pinned_by_user_id = Column(UUID, sa.ForeignKey(AppUser.id, ondelete="SET NULL"), nullable=True, comment="End user who pinned it")
    status_changed_at = Column(sa.DateTime(timezone=True), nullable=True, comment="When withdrawn or hidden")
    status_changed_by_user_id = Column(
        UUID,
        sa.ForeignKey(AppUser.id, ondelete="SET NULL"),
        nullable=True,
        comment="Author who withdrew or Fellowship manager who hid; null when a platform Admin User hid it (the report records who)",
    )
    prayer_outcome = Column(sa.String(16), nullable=True, comment="Prayer requests only: ongoing|answered; withdrawal is status, never an outcome")
    answered_at = Column(sa.DateTime(timezone=True), nullable=True, comment="When the author marked the Prayer request answered")
    answer_note = Column(sa.Text, nullable=True, comment="Optional author note on how the prayer was answered")


class FellowshipPublicationAudienceGroup(ModelBase, AuditMixin):
    """One Group a publication is addressed to. Composite FKs keep publication and Group in the same Fellowship."""

    __extra_table_args__ = (
        # Explicit name: the naming convention would produce 70 characters, over PostgreSQL's 63-character limit.
        sa.ForeignKeyConstraint(
            ["publication_id", "fellowship_id"],
            [FellowshipPublication.id, FellowshipPublication.fellowship_id],
            ondelete="CASCADE",
            name="fk_publication_audience_group_publication_id_fellowship_id",
        ),
        # Groups are archived, never deleted alone; CASCADE only lets a purged Fellowship take its rows with it.
        sa.ForeignKeyConstraint(["group_id", "fellowship_id"], [FellowshipGroup.id, FellowshipGroup.fellowship_id], ondelete="CASCADE"),
        sa.UniqueConstraint("publication_id", "group_id"),
        {"comment": "Audience Groups of a Group-scoped publication; never rewritten after publication"},
    )

    publication_id = Column(UUID, nullable=False, comment="FK to fellowship.publication (same Fellowship)")
    fellowship_id = Column(UUID, nullable=False, comment="Fellowship of both the publication and the Group")
    group_id = Column(UUID, nullable=False, index=True, comment="FK to fellowship.group (same Fellowship)")


class FellowshipPublicationComment(ModelBase, AuditMixin):
    """A comment (an Encouragement on a Prayer request) on one publication. It stays with that publication; audiences never widen."""

    __extra_table_args__ = (
        sa.ForeignKeyConstraint(["publication_id", "fellowship_id"], [FellowshipPublication.id, FellowshipPublication.fellowship_id], ondelete="CASCADE"),
        sa.CheckConstraint("status IN ('active', 'withdrawn')", name="status"),
        sa.CheckConstraint("(status = 'withdrawn') = (withdrawn_at IS NOT NULL)", name="withdrawn_at_matches_status"),
        sa.Index("ix_publication_comment_publication_id_created_at", "publication_id", "created_at"),
        {"comment": "Comments and Encouragements on Fellowship publications (ROO-133); readable only through the publication's audience"},
    )

    publication_id = Column(UUID, nullable=False, comment="FK to fellowship.publication (same Fellowship)")
    fellowship_id = Column(UUID, nullable=False, comment="Fellowship of the publication")
    author_user_id = Column(
        UUID,
        sa.ForeignKey(AppUser.id, ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="Comment author (app.user.id); account deletion deletes the comment",
    )
    author_membership_id = Column(
        UUID,
        sa.ForeignKey(FellowshipMembership.id, ondelete="SET NULL"),
        nullable=True,
        comment="Membership the author wrote under; withdrawal rights end with it",
    )
    body = Column(sa.Text, nullable=False, comment="Comment text; never rewritten by moderators")
    status = Column(sa.String(16), nullable=False, server_default="active", comment="active|withdrawn")
    withdrawn_at = Column(sa.DateTime(timezone=True), nullable=True, comment="When the author withdrew it")


class FellowshipPublicationPrayer(ModelBase, AuditMixin):
    """One End user's "prayed" (代禱) on one Prayer request. The unique pair keeps repeated taps and retries from inflating the count."""

    __extra_table_args__ = (
        sa.UniqueConstraint("publication_id", "user_id"),
        {"comment": "Prayer acknowledgements on Prayer requests (ROO-133), unique per End user and request"},
    )

    publication_id = Column(
        UUID, sa.ForeignKey(FellowshipPublication.id, ondelete="CASCADE"), nullable=False, comment="FK to fellowship.publication (a Prayer request)"
    )
    user_id = Column(
        UUID, sa.ForeignKey(AppUser.id, ondelete="CASCADE"), nullable=False, index=True, comment="End user who prayed; account deletion deletes the row"
    )


class FellowshipPublicationGathering(ModelBase, AuditMixin):
    """A Gathering's arrangement: a weekly rule or one dated start, in its own IANA time zone, and where people meet.

    Wall-clock values are stored, never a UTC hour, so daylight saving keeps the local time. A physical destination
    is in address mode (`destination_address`) or link mode (`destination_map_url` with `destination_name`), never
    both (ROO-236). Deprecated coordinates are only those an older client supplied for an address; never guessed.
    """

    __extra_table_args__ = (
        # Explicit name: the naming convention would produce 65 characters, over PostgreSQL's 63-character limit.
        sa.ForeignKeyConstraint(
            ["publication_id", "fellowship_id"],
            [FellowshipPublication.id, FellowshipPublication.fellowship_id],
            ondelete="CASCADE",
            name="fk_publication_gathering_publication_id_fellowship_id",
        ),
        sa.UniqueConstraint("publication_id"),
        sa.CheckConstraint("schedule IN ('regular', 'one_time')", name="schedule"),
        sa.CheckConstraint("weekday IS NULL OR weekday IN ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')", name="weekday"),
        sa.CheckConstraint("(schedule = 'regular') = (weekday IS NOT NULL)", name="weekday_regular_only"),
        sa.CheckConstraint("(schedule = 'one_time') = (start_date IS NOT NULL)", name="start_date_one_time_only"),
        sa.CheckConstraint("format IN ('in_person', 'online', 'hybrid')", name="format"),
        # ROO-236: a physical destination is an address or a map link, so names and format follow either one.
        sa.CheckConstraint(
            "(format IN ('in_person', 'hybrid')) = (destination_address IS NOT NULL OR destination_map_url IS NOT NULL)",
            name="physical_destination_matches_format",
        ),
        sa.CheckConstraint("(format IN ('online', 'hybrid')) = (online_url IS NOT NULL)", name="online_url_matches_format"),
        sa.CheckConstraint("destination_address IS NULL OR destination_map_url IS NULL", name="destination_single_mode"),
        sa.CheckConstraint("destination_map_url IS NULL OR destination_name IS NOT NULL", name="map_link_needs_name"),
        sa.CheckConstraint(
            "destination_name IS NULL OR destination_address IS NOT NULL OR destination_map_url IS NOT NULL", name="destination_name_needs_place"
        ),
        sa.CheckConstraint("(latitude IS NULL) = (longitude IS NULL)", name="coordinates_paired"),
        sa.CheckConstraint("latitude IS NULL OR destination_address IS NOT NULL", name="coordinates_need_address"),
        # abs() keeps negative literals out: PostgreSQL stores them quoted ('-90'), which the env.py CHECK hook reads as a changed value.
        sa.CheckConstraint("latitude IS NULL OR abs(latitude) <= 90", name="latitude_range"),
        sa.CheckConstraint("longitude IS NULL OR abs(longitude) <= 180", name="longitude_range"),
        {
            "comment": "Gathering arrangement (ROO-135), one per Gathering publication; "
            "for Regular gatherings this is the series-starting arrangement (dated versions and exceptions: ROO-137)"
        },
    )

    publication_id = Column(UUID, nullable=False, comment="FK to fellowship.publication (same Fellowship, kind gathering)")
    fellowship_id = Column(UUID, nullable=False, comment="Fellowship of the publication")
    schedule = Column(sa.String(16), nullable=False, comment="regular (weekly, never RSVP) | one_time (dated, takes RSVPs)")
    time_zone = Column(sa.String(64), nullable=False, comment="IANA time zone the weekday, date, and time are in")
    weekday = Column(sa.String(9), nullable=True, comment="Regular only: monday..sunday in time_zone")
    start_date = Column(sa.Date, nullable=True, comment="One-time only: local date in time_zone")
    start_time = Column(sa.Time, nullable=False, comment="Local wall-clock start time in time_zone (whole minutes)")
    format = Column(sa.String(16), nullable=False, comment="in_person|online|hybrid")
    destination_name = Column(sa.String(120), nullable=True, comment="Venue name; in_person and hybrid only")
    destination_address = Column(sa.String(300), nullable=True, comment="Address mode: readable address; null in link mode")
    destination_map_url = Column(sa.Text, nullable=True, comment="Link mode (ROO-236): official Google/Apple Maps https share link as pasted; never fetched")
    latitude = Column(sa.Float, nullable=True, comment="Supplied coordinates only; null means unresolved (never fabricated)")
    longitude = Column(sa.Float, nullable=True, comment="Supplied coordinates only; null means unresolved (never fabricated)")
    online_url = Column(sa.Text, nullable=True, comment="http(s) join link; set exactly for online and hybrid")


class FellowshipGatheringRuleVersion(ModelBase, AuditMixin):
    """A Regular gathering's arrangement from an inclusive local effective date (ROO-137).

    `publication_gathering` remains the series-starting arrangement. Versions never rewrite weekday/time in place.
    """

    __extra_table_args__ = (
        sa.ForeignKeyConstraint(
            ["publication_id", "fellowship_id"],
            [FellowshipPublication.id, FellowshipPublication.fellowship_id],
            ondelete="CASCADE",
            name="fk_gathering_rule_version_publication_id_fellowship_id",
        ),
        sa.UniqueConstraint("publication_id", "effective_from"),
        sa.CheckConstraint("weekday IN ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')", name="weekday"),
        sa.CheckConstraint("format IN ('in_person', 'online', 'hybrid')", name="format"),
        # ROO-236: a physical destination is an address or a map link, so names and format follow either one.
        sa.CheckConstraint(
            "(format IN ('in_person', 'hybrid')) = (destination_address IS NOT NULL OR destination_map_url IS NOT NULL)",
            name="physical_destination_matches_format",
        ),
        sa.CheckConstraint("(format IN ('online', 'hybrid')) = (online_url IS NOT NULL)", name="online_url_matches_format"),
        sa.CheckConstraint("destination_address IS NULL OR destination_map_url IS NULL", name="destination_single_mode"),
        sa.CheckConstraint("destination_map_url IS NULL OR destination_name IS NOT NULL", name="map_link_needs_name"),
        sa.CheckConstraint(
            "destination_name IS NULL OR destination_address IS NOT NULL OR destination_map_url IS NOT NULL", name="destination_name_needs_place"
        ),
        sa.CheckConstraint("(latitude IS NULL) = (longitude IS NULL)", name="coordinates_paired"),
        sa.CheckConstraint("latitude IS NULL OR destination_address IS NOT NULL", name="coordinates_need_address"),
        sa.CheckConstraint("latitude IS NULL OR abs(latitude) <= 90", name="latitude_range"),
        sa.CheckConstraint("longitude IS NULL OR abs(longitude) <= 180", name="longitude_range"),
        sa.Index("ix_gathering_rule_version_publication_id_effective_from", "publication_id", "effective_from"),
        {"comment": "Dated Regular gathering rule versions (ROO-137); earlier dates keep earlier arrangements"},
    )

    publication_id = Column(UUID, nullable=False, comment="FK to fellowship.publication (Regular gathering)")
    fellowship_id = Column(UUID, nullable=False, comment="Fellowship of the publication")
    effective_from = Column(sa.Date, nullable=False, comment="Inclusive local calendar date in the gathering's time zone")
    time_zone = Column(sa.String(64), nullable=False, comment="IANA time zone for this version's wall-clock fields")
    weekday = Column(sa.String(9), nullable=False, comment="monday..sunday in time_zone")
    start_time = Column(sa.Time, nullable=False, comment="Local wall-clock start time in time_zone (whole minutes)")
    format = Column(sa.String(16), nullable=False, comment="in_person|online|hybrid")
    destination_name = Column(sa.String(120), nullable=True, comment="Venue name; in_person and hybrid only")
    destination_address = Column(sa.String(300), nullable=True, comment="Address mode: readable address; null in link mode")
    destination_map_url = Column(sa.Text, nullable=True, comment="Link mode (ROO-236): official Google/Apple Maps https share link as pasted; never fetched")
    latitude = Column(sa.Float, nullable=True, comment="Supplied coordinates only; null means unresolved")
    longitude = Column(sa.Float, nullable=True, comment="Supplied coordinates only; null means unresolved")
    online_url = Column(sa.Text, nullable=True, comment="http(s) join link; set exactly for online and hybrid")


class FellowshipGatheringOccurrenceException(ModelBase, AuditMixin):
    """One Regular gathering occurrence exception keyed by the original local date (stable identity, ROO-137)."""

    __extra_table_args__ = (
        sa.ForeignKeyConstraint(
            ["publication_id", "fellowship_id"],
            [FellowshipPublication.id, FellowshipPublication.fellowship_id],
            ondelete="CASCADE",
            name="fk_gathering_occurrence_exception_publication_id_fellowship_id",
        ),
        sa.UniqueConstraint("publication_id", "original_date"),
        sa.CheckConstraint("kind IN ('cancelled', 'override')", name="kind"),
        sa.CheckConstraint("format IS NULL OR format IN ('in_person', 'online', 'hybrid')", name="format"),
        # Short names: ck_{table}_{name} must stay ≤ 63 chars (PostgreSQL).
        sa.CheckConstraint(
            "(kind = 'cancelled') = (start_date IS NULL AND start_time IS NULL AND format IS NULL AND destination_address IS NULL"
            " AND destination_map_url IS NULL AND online_url IS NULL)",
            name="cancelled_has_no_overrides",
        ),
        sa.CheckConstraint("destination_address IS NULL OR destination_map_url IS NULL", name="dest_single_mode"),
        sa.CheckConstraint("destination_map_url IS NULL OR destination_name IS NOT NULL", name="map_link_needs_name"),
        sa.CheckConstraint("destination_name IS NULL OR destination_address IS NOT NULL OR destination_map_url IS NOT NULL", name="dest_name_needs_place"),
        sa.CheckConstraint("(latitude IS NULL) = (longitude IS NULL)", name="coordinates_paired"),
        sa.CheckConstraint("latitude IS NULL OR destination_address IS NOT NULL", name="coordinates_need_address"),
        sa.CheckConstraint("latitude IS NULL OR abs(latitude) <= 90", name="latitude_range"),
        sa.CheckConstraint("longitude IS NULL OR abs(longitude) <= 180", name="longitude_range"),
        sa.Index("ix_gathering_occurrence_exception_publication_id_original_date", "publication_id", "original_date"),
        {"comment": "Explicit Regular gathering occurrence exceptions (ROO-137); restore deletes the row"},
    )

    publication_id = Column(UUID, nullable=False, comment="FK to fellowship.publication (Regular gathering)")
    fellowship_id = Column(UUID, nullable=False, comment="Fellowship of the publication")
    original_date = Column(sa.Date, nullable=False, comment="Stable identity: original local occurrence date")
    kind = Column(sa.String(16), nullable=False, comment="cancelled | override")
    start_date = Column(sa.Date, nullable=True, comment="override: moved local date; null means original_date")
    start_time = Column(sa.Time, nullable=True, comment="override: local wall-clock time; null means keep the rule's time")
    format = Column(sa.String(16), nullable=True, comment="override: in_person|online|hybrid when format changes")
    destination_name = Column(sa.String(120), nullable=True, comment="override venue name")
    destination_address = Column(sa.String(300), nullable=True, comment="override readable address (address mode)")
    destination_map_url = Column(sa.Text, nullable=True, comment="override map-share link (link mode, ROO-236)")
    latitude = Column(sa.Float, nullable=True, comment="override coordinates only when supplied")
    longitude = Column(sa.Float, nullable=True, comment="override coordinates only when supplied")
    online_url = Column(sa.Text, nullable=True, comment="override http(s) join link")


class FellowshipGatheringRsvp(ModelBase, AuditMixin):
    """One End user's current answer to a One-time gathering. The unique pair makes a new answer replace the old one.

    Counts and the caller's own answer follow `membership_id`: after leaving and rejoining, an old answer no longer counts.
    """

    __extra_table_args__ = (
        sa.UniqueConstraint("publication_id", "user_id"),
        sa.CheckConstraint("answer IN ('attending', 'uncertain', 'unavailable')", name="answer"),
        {"comment": "RSVPs to One-time gatherings (ROO-135), one current answer per End user; Regular gatherings never have rows"},
    )

    publication_id = Column(
        UUID, sa.ForeignKey(FellowshipPublication.id, ondelete="CASCADE"), nullable=False, comment="FK to fellowship.publication (a One-time gathering)"
    )
    user_id = Column(
        UUID, sa.ForeignKey(AppUser.id, ondelete="CASCADE"), nullable=False, index=True, comment="End user who answered; account deletion deletes the row"
    )
    membership_id = Column(
        UUID,
        sa.ForeignKey(FellowshipMembership.id, ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="Membership the answer was given under; it counts only while that membership is active",
    )
    answer = Column(sa.String(16), nullable=False, comment="attending|uncertain|unavailable")
    answered_at = Column(sa.DateTime(timezone=True), nullable=False, comment="When the current answer was given")
