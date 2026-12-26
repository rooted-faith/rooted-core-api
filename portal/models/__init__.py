"""
Top-level package for models.
"""

from .app import AppFeedback, AppUser, AppUserPreferences
from .audit import AuditLog
from .auth import (
    AuthDevice,
    AuthIdentityLink,
    AuthIdentityProvider,
    AuthPermission,
    AuthPermissionTranslation,
    AuthRefreshToken,
    AuthResource,
    AuthResourceTranslation,
    AuthRole,
    AuthRolePermission,
    AuthRoleTranslation,
    AuthUser,
    AuthUserProfile,
    AuthUserRole,
    AuthVerb,
    AuthVerbTranslation,
)
from .bible import BibleBook, BibleVerse, BibleVerseMark, BibleVersion
from .content import ContentFile, ContentFileAssociation, ContentLegalDocument, ContentLegalDocumentTranslation
from .devotion import (
    Devotion,
    DevotionDailyLessonSchedule,
    DevotionTranslation,
    EncounterDay,
    EncounterStreak,
    LessonNote,
    ReflectionAnswer,
    ReflectionQuestion,
    ReflectionQuestionTranslation,
)
from .fellowship import (
    FellowshipApplication,
    FellowshipCareRequest,
    FellowshipCareTracking,
    FellowshipFellowship,
    FellowshipGatheringOccurrenceException,
    FellowshipGatheringRsvp,
    FellowshipGatheringRuleVersion,
    FellowshipGroup,
    FellowshipInvitation,
    FellowshipMembership,
    FellowshipNotificationPreference,
    FellowshipPublication,
    FellowshipPublicationAudienceGroup,
    FellowshipPublicationComment,
    FellowshipPublicationGathering,
    FellowshipPublicationPrayer,
    FellowshipReentryRestriction,
    FellowshipReport,
)
from .journal import Diary, PersonalPrayer, PersonalPrayerEvent
from .push import PushDevice, PushNotification, PushNotificationDelivery
from .system_locale import SystemLocale
from .system_setting import SystemSetting

__all__ = [
    # audit
    "AuditLog",
    # user
    "AuthUser",
    "AuthUserProfile",
    "AuthIdentityProvider",
    "AuthIdentityLink",
    # app end user (product FKs target AppUser.id, not AuthUser.id)
    "AppUser",
    "AppUserPreferences",
    # app feedback (snapshots, no identity FKs)
    "AppFeedback",
    # fellowship
    "FellowshipApplication",
    "FellowshipCareRequest",
    "FellowshipCareTracking",
    "FellowshipNotificationPreference",
    "FellowshipFellowship",
    "FellowshipGatheringOccurrenceException",
    "FellowshipGatheringRsvp",
    "FellowshipGatheringRuleVersion",
    "FellowshipGroup",
    "FellowshipInvitation",
    "FellowshipMembership",
    "FellowshipPublication",
    "FellowshipPublicationAudienceGroup",
    "FellowshipPublicationComment",
    "FellowshipPublicationGathering",
    "FellowshipPublicationPrayer",
    "FellowshipReentryRestriction",
    "FellowshipReport",
    # rbac
    "AuthRole",
    "AuthRoleTranslation",
    "AuthResource",
    "AuthResourceTranslation",
    "AuthVerb",
    "AuthVerbTranslation",
    "AuthPermission",
    "AuthPermissionTranslation",
    "AuthUserRole",
    "AuthRolePermission",
    # locale
    "SystemLocale",
    # system setting
    "SystemSetting",
    # auth
    "AuthDevice",
    "AuthRefreshToken",
    # content
    "ContentFile",
    "ContentFileAssociation",
    "ContentLegalDocument",
    "ContentLegalDocumentTranslation",
    # bible
    "BibleBook",
    "BibleVerse",
    "BibleVerseMark",
    "BibleVersion",
    # devotion
    "Devotion",
    "DevotionTranslation",
    "DevotionDailyLessonSchedule",
    "EncounterDay",
    "EncounterStreak",
    "LessonNote",
    "ReflectionQuestion",
    "ReflectionQuestionTranslation",
    "ReflectionAnswer",
    # journal
    "Diary",
    "PersonalPrayer",
    "PersonalPrayerEvent",
    # push
    "PushDevice",
    "PushNotification",
    "PushNotificationDelivery",
]
