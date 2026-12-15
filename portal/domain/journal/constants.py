"""Domain constants and error codes for Private Journal."""

from enum import StrEnum

DIARY_TITLE_MAX_LENGTH = 200
DIARY_BODY_MAX_LENGTH = 20_000
DIARY_PAGE_SIZE_DEFAULT = 20
DIARY_PAGE_SIZE_MAX = 100
TIMELINE_PAGE_SIZE_DEFAULT = 20
TIMELINE_PAGE_SIZE_MAX = 100
TIMELINE_QUERY_MAX_LENGTH = 200
TIMELINE_DATES_MAX_DAYS = 366
PRAYER_TITLE_MAX_LENGTH = 200
PRAYER_BODY_MAX_LENGTH = 20_000
PRAYER_FOLLOWUP_BODY_MAX_LENGTH = 20_000
PRAYER_STATUS_EXPLANATION_MAX_LENGTH = 20_000
PRAYER_PAGE_SIZE_DEFAULT = 20
PRAYER_PAGE_SIZE_MAX = 100


class JournalSource(StrEnum):
    DIARY = "diary"
    DEVOTION = "devotion"


class PersonalPrayerStatus(StrEnum):
    ONGOING = "ongoing"
    ANSWERED = "answered"
    RELEASED = "released"


class PersonalPrayerFilter(StrEnum):
    """List views; every view except ARCHIVED leaves archived prayers out, and ALL means every unarchived status."""

    ONGOING = "ongoing"
    ANSWERED = "answered"
    RELEASED = "released"
    ALL = "all"
    ARCHIVED = "archived"


class PrayerEventKind(StrEnum):
    FOLLOWUP = "followup"
    STATUS_CHANGE = "status_change"
    ARCHIVE = "archive"
    RESTORE = "restore"


class ReviewPeriod(StrEnum):
    WEEK = "week"
    MONTH = "month"


class PrayerProgressKind(StrEnum):
    """Journey review prayer progress; archive and restore are administration, not progress."""

    CREATED = "created"
    FOLLOWUP = PrayerEventKind.FOLLOWUP.value
    STATUS_CHANGE = PrayerEventKind.STATUS_CHANGE.value


class JournalErrorCode(StrEnum):
    INVALID_TIME_ZONE = "INVALID_TIME_ZONE"
    DIARY_TITLE_REQUIRED = "DIARY_TITLE_REQUIRED"
    DIARY_BODY_REQUIRED = "DIARY_BODY_REQUIRED"
    DIARY_DATE_REQUIRED = "DIARY_DATE_REQUIRED"
    DIARY_DATE_IN_FUTURE = "DIARY_DATE_IN_FUTURE"
    DIARY_UPDATE_EMPTY = "DIARY_UPDATE_EMPTY"
    DIARY_NOT_FOUND = "DIARY_NOT_FOUND"
    TIMELINE_RECORD_NOT_FOUND = "TIMELINE_RECORD_NOT_FOUND"
    TIMELINE_DATE_RANGE_INVALID = "TIMELINE_DATE_RANGE_INVALID"
    PRAYER_TITLE_REQUIRED = "PRAYER_TITLE_REQUIRED"
    PRAYER_BODY_REQUIRED = "PRAYER_BODY_REQUIRED"
    PRAYER_FOLLOWUP_BODY_REQUIRED = "PRAYER_FOLLOWUP_BODY_REQUIRED"
    PRAYER_NOT_FOUND = "PRAYER_NOT_FOUND"
    PRAYER_FOLLOWUP_NOT_FOUND = "PRAYER_FOLLOWUP_NOT_FOUND"
    PRAYER_ARCHIVED = "PRAYER_ARCHIVED"
