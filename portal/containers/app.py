"""
Member app application services.
"""

from dependency_injector import containers, providers

from portal.application.app.account_deletion_service import AccountDeletionService
from portal.application.app.end_user_provisioning_service import EndUserProvisioningService
from portal.application.app.preferences_service import PreferencesService
from portal.application.app_support.app_support_service import AppSupportService
from portal.application.auth.app_apple_auth_service import AppAppleAuthService
from portal.application.auth.app_auth_service import AppAuthService
from portal.application.auth.app_google_auth_service import AppGoogleAuthService
from portal.application.auth.member_login_service import MemberLoginService
from portal.application.auth.otp_test_passcode_service import OtpTestPasscodeService
from portal.application.auth.review_passcode_service import ReviewPasscodeService
from portal.application.bible.bible_service import BibleService
from portal.application.bible.chapter_fill_gate import ChapterFillGate
from portal.application.bible.verse_mark_service import VerseMarkService
from portal.application.devotion.daily_devotion_completion_service import DailyDevotionCompletionService
from portal.application.devotion.daily_lesson_start_service import DailyLessonStartService
from portal.application.devotion.devotion_service import DevotionService
from portal.application.feedback.feedback_service import FeedbackService
from portal.application.fellowship.fellowship_admission_service import FellowshipAdmissionService
from portal.application.fellowship.fellowship_care_service import FellowshipCareService
from portal.application.fellowship.fellowship_departure_service import FellowshipDepartureService
from portal.application.fellowship.fellowship_group_service import FellowshipGroupService
from portal.application.fellowship.fellowship_notification_dispatcher import FellowshipNotificationDispatcher
from portal.application.fellowship.fellowship_notification_preference_service import FellowshipNotificationPreferenceService
from portal.application.fellowship.fellowship_publication_service import FellowshipPublicationService
from portal.application.fellowship.fellowship_report_service import FellowshipReportService
from portal.application.fellowship.fellowship_service import FellowshipService
from portal.application.journal.diary_service import DiaryService
from portal.application.journal.personal_prayer_service import PersonalPrayerService
from portal.application.journal.review_service import JourneyReviewService
from portal.application.journal.timeline_service import JournalTimelineService
from portal.application.push.push_service import PushService
from portal.config import settings as app_settings
from portal.domain.auth.member_web_app import MemberWebAppRegistry, parse_member_web_apps
from portal.infrastructure.app_support.setting_policy_source import SessionSettingLoader, SettingAppSupportPolicySource
from portal.infrastructure.cache.otp_token_cache import OtpTokenCache
from portal.infrastructure.cache.setting_cache import SettingCache
from portal.infrastructure.cache.start_evidence_cache import StartEvidenceCache
from portal.infrastructure.events.post_commit_notification_publisher import PostCommitFellowshipNotificationPublisher
from portal.infrastructure.fellowship.capacity_settings import FellowshipCapacitySettings
from portal.infrastructure.fellowship.primary_fellowship_store import PrimaryFellowshipStore
from portal.infrastructure.mail.otp_mailer import OtpMailer
from portal.infrastructure.persistence.repositories.app.account_deletion_repository import AccountDeletionRepository
from portal.infrastructure.persistence.repositories.app.end_user_repository import EndUserRepository, PreferencesRepository
from portal.infrastructure.persistence.repositories.bible.bible_repository import BibleRepository
from portal.infrastructure.persistence.repositories.bible.verse_mark_repository import VerseMarkRepository
from portal.infrastructure.persistence.repositories.devotion.devotion_repository import DevotionRepository
from portal.infrastructure.persistence.repositories.feedback.feedback_repository import FeedbackRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_admission_repository import FellowshipAdmissionRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_care_repository import FellowshipCareRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_group_repository import FellowshipGroupRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_notification_preference_repository import FellowshipNotificationPreferenceRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_publication_repository import FellowshipPublicationRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_report_repository import FellowshipReportRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_repository import FellowshipRepository
from portal.infrastructure.persistence.repositories.journal.diary_repository import DiaryRepository
from portal.infrastructure.persistence.repositories.journal.personal_prayer_repository import PersonalPrayerRepository
from portal.infrastructure.persistence.repositories.journal.timeline_repository import JournalTimelineRepository
from portal.infrastructure.persistence.repositories.push.device_repository import DeviceRepository
from portal.infrastructure.persistence.repositories.push.notification_repository import NotificationRepository
from portal.infrastructure.persistence.repositories.system.setting_repository import SettingRepository
from portal.infrastructure.persistence.repositories.user_repository import UserRepository
from portal.infrastructure.youversion.youversion_http_client import YouVersionHttpClient


class AppContainer(containers.DeclarativeContainer):
    """Member-facing API services."""

    core = providers.DependenciesContainer()
    file_service = providers.Dependency()

    # Singleton: the source keeps this process's last-known-good policy and mode for Redis/database outages.
    app_support_policy_source = providers.Singleton(
        SettingAppSupportPolicySource,
        environment=app_settings.ENV,
        setting_cache=providers.Singleton(SettingCache, redis_client=core.redis_client),
        load_setting=providers.Singleton(SessionSettingLoader, session_factory=core.db_session.provider),
    )
    app_support_service = providers.Singleton(AppSupportService, policy_source=app_support_policy_source)

    bible_repository = providers.Factory(BibleRepository, session=core.request_session)
    youversion_client = providers.Factory(YouVersionHttpClient, app_key=app_settings.YVP_APP_KEY)
    chapter_fill_gate = providers.Singleton(ChapterFillGate)
    bible_service = providers.Factory(BibleService, bible_repository=bible_repository, youversion=youversion_client, chapter_fill_gate=chapter_fill_gate)
    devotion_repository = providers.Factory(DevotionRepository, session=core.request_session)

    user_repository = providers.Factory(UserRepository, session=core.request_session)
    end_user_repository = providers.Factory(EndUserRepository, session=core.request_session)
    preferences_repository = providers.Factory(PreferencesRepository, session=core.request_session)
    verse_mark_repository = providers.Factory(VerseMarkRepository, session=core.request_session)
    verse_mark_service = providers.Factory(
        VerseMarkService, mark_repository=verse_mark_repository, bible_repository=bible_repository, end_user_repository=end_user_repository
    )
    devotion_service = providers.Factory(
        DevotionService, devotion_repository=devotion_repository, end_user_repository=end_user_repository, bible_service=bible_service
    )
    start_evidence_store = providers.Factory(StartEvidenceCache, redis_client=core.redis_client)
    daily_lesson_start_service = providers.Factory(DailyLessonStartService, start_evidence_store=start_evidence_store, end_user_repository=end_user_repository)
    daily_devotion_completion_service = providers.Factory(
        DailyDevotionCompletionService,
        devotion_repository=devotion_repository,
        end_user_repository=end_user_repository,
        daily_lesson_start_service=daily_lesson_start_service,
    )
    diary_repository = providers.Factory(DiaryRepository, session=core.request_session)
    diary_service = providers.Factory(DiaryService, diary_repository=diary_repository, end_user_repository=end_user_repository)
    personal_prayer_repository = providers.Factory(PersonalPrayerRepository, session=core.request_session)
    personal_prayer_service = providers.Factory(PersonalPrayerService, prayer_repository=personal_prayer_repository, end_user_repository=end_user_repository)
    journal_timeline_repository = providers.Factory(JournalTimelineRepository, session=core.request_session)
    journal_timeline_service = providers.Factory(
        JournalTimelineService, timeline_repository=journal_timeline_repository, end_user_repository=end_user_repository
    )
    journey_review_service = providers.Factory(
        JourneyReviewService,
        timeline_repository=journal_timeline_repository,
        prayer_repository=personal_prayer_repository,
        end_user_repository=end_user_repository,
        preferences_repository=preferences_repository,
    )

    device_repository = providers.Factory(DeviceRepository, session=core.request_session)
    notification_repository = providers.Factory(NotificationRepository, session=core.request_session)
    push_service = providers.Factory(
        PushService,
        device_repository=device_repository,
        end_user_repository=end_user_repository,
        notification_repository=notification_repository,
        push_gateway=core.push_gateway,
    )
    end_user_provisioning_service = providers.Factory(
        EndUserProvisioningService,
        user_repository=user_repository,
        end_user_repository=end_user_repository,
        preferences_repository=preferences_repository,
        bible_repository=bible_repository,
        password_provider=core.password_provider,
    )

    otp_token_store = providers.Factory(OtpTokenCache, redis_client=core.redis_client)
    otp_mailer = providers.Singleton(OtpMailer)
    otp_test_passcode_service = providers.Singleton(OtpTestPasscodeService, otp_test_policy=core.otp_test_policy, otp_token_store=otp_token_store)

    preferences_service = providers.Factory(
        PreferencesService, end_user_repository=end_user_repository, preferences_repository=preferences_repository, bible_repository=bible_repository
    )

    setting_repository = providers.Factory(SettingRepository, session=core.request_session)
    fellowship_repository = providers.Factory(FellowshipRepository, session=core.request_session)
    fellowship_capacity_settings = providers.Factory(FellowshipCapacitySettings, setting_repository=setting_repository)
    primary_fellowship_store = providers.Factory(PrimaryFellowshipStore, preferences_repository=preferences_repository)
    fellowship_service = providers.Factory(
        FellowshipService,
        end_user_repository=end_user_repository,
        fellowship_repository=fellowship_repository,
        capacity_settings=fellowship_capacity_settings,
        primary_fellowship_store=primary_fellowship_store,
    )
    fellowship_group_repository = providers.Factory(FellowshipGroupRepository, session=core.request_session)
    fellowship_publication_repository = providers.Factory(FellowshipPublicationRepository, session=core.request_session)
    fellowship_notification_preference_repository = providers.Factory(FellowshipNotificationPreferenceRepository, session=core.request_session)
    # Pushes for committed Fellowship events (ROO-150): queued during the request, delivered after its commit.
    fellowship_notification_dispatcher = providers.Factory(
        FellowshipNotificationDispatcher,
        fellowship_repository=fellowship_repository,
        group_repository=fellowship_group_repository,
        publication_repository=fellowship_publication_repository,
        preference_repository=fellowship_notification_preference_repository,
        push_service=push_service,
    )
    fellowship_notification_publisher = providers.Factory(
        PostCommitFellowshipNotificationPublisher, dispatcher_factory=fellowship_notification_dispatcher.provider
    )
    fellowship_admission_repository = providers.Factory(FellowshipAdmissionRepository, session=core.request_session)
    fellowship_admission_service = providers.Factory(
        FellowshipAdmissionService,
        end_user_repository=end_user_repository,
        fellowship_repository=fellowship_repository,
        admission_repository=fellowship_admission_repository,
        capacity_settings=fellowship_capacity_settings,
        notifications=fellowship_notification_publisher,
    )
    fellowship_group_service = providers.Factory(
        FellowshipGroupService,
        end_user_repository=end_user_repository,
        fellowship_repository=fellowship_repository,
        group_repository=fellowship_group_repository,
        capacity_settings=fellowship_capacity_settings,
        notifications=fellowship_notification_publisher,
    )
    fellowship_departure_service = providers.Factory(
        FellowshipDepartureService,
        end_user_repository=end_user_repository,
        fellowship_repository=fellowship_repository,
        group_repository=fellowship_group_repository,
        admission_repository=fellowship_admission_repository,
        primary_fellowship_store=primary_fellowship_store,
    )
    fellowship_publication_service = providers.Factory(
        FellowshipPublicationService,
        end_user_repository=end_user_repository,
        fellowship_repository=fellowship_repository,
        group_repository=fellowship_group_repository,
        publication_repository=fellowship_publication_repository,
        notifications=fellowship_notification_publisher,
    )
    fellowship_care_repository = providers.Factory(FellowshipCareRepository, session=core.request_session)
    fellowship_care_service = providers.Factory(
        FellowshipCareService,
        end_user_repository=end_user_repository,
        fellowship_repository=fellowship_repository,
        group_repository=fellowship_group_repository,
        care_repository=fellowship_care_repository,
        notifications=fellowship_notification_publisher,
    )
    fellowship_report_repository = providers.Factory(FellowshipReportRepository, session=core.request_session)
    fellowship_report_service = providers.Factory(
        FellowshipReportService,
        end_user_repository=end_user_repository,
        fellowship_repository=fellowship_repository,
        group_repository=fellowship_group_repository,
        publication_repository=fellowship_publication_repository,
        report_repository=fellowship_report_repository,
    )
    account_deletion_repository = providers.Factory(AccountDeletionRepository, session=core.request_session)
    account_deletion_service = providers.Factory(
        AccountDeletionService,
        end_user_repository=end_user_repository,
        fellowship_repository=fellowship_repository,
        deletion_repository=account_deletion_repository,
        notifications=fellowship_notification_publisher,
    )
    fellowship_notification_preference_service = providers.Factory(
        FellowshipNotificationPreferenceService,
        end_user_repository=end_user_repository,
        fellowship_repository=fellowship_repository,
        group_repository=fellowship_group_repository,
        preference_repository=fellowship_notification_preference_repository,
    )

    feedback_repository = providers.Factory(FeedbackRepository, session=core.request_session)
    feedback_service = providers.Factory(
        FeedbackService,
        feedback_repository=feedback_repository,
        end_user_repository=end_user_repository,
        preferences_repository=preferences_repository,
        feedback_files=file_service,
    )

    member_web_app_registry = providers.Singleton(lambda: MemberWebAppRegistry(parse_member_web_apps(app_settings.MEMBER_WEB_APPS)))
    member_login_service = providers.Factory(
        MemberLoginService,
        user_repository=user_repository,
        preferences_repository=preferences_repository,
        jwt_provider=core.jwt_provider,
        refresh_token_provider=core.refresh_token_provider,
        member_refresh_app_binding_provider=core.member_refresh_app_binding_provider,
        member_web_app_registry=member_web_app_registry,
    )
    review_passcode_service = providers.Factory(
        ReviewPasscodeService,
        policy=core.review_policy,
        users=user_repository,
        members=end_user_repository,
        accounts=account_deletion_repository,
        fellowships=fellowship_repository,
    )
    app_auth_service = providers.Factory(
        AppAuthService,
        provisioning_service=end_user_provisioning_service,
        user_repository=user_repository,
        end_user_repository=end_user_repository,
        otp_token_store=otp_token_store,
        otp_mailer=otp_mailer,
        member_login_service=member_login_service,
        review_passcode_service=review_passcode_service,
        otp_test_passcode_service=otp_test_passcode_service,
    )
    app_google_auth_service = providers.Factory(
        AppGoogleAuthService,
        provisioning_service=end_user_provisioning_service,
        user_repository=user_repository,
        end_user_repository=end_user_repository,
        google_id_token_verifier=core.google_id_token_verifier,
        member_login_service=member_login_service,
    )
    app_apple_auth_service = providers.Factory(
        AppAppleAuthService,
        provisioning_service=end_user_provisioning_service,
        user_repository=user_repository,
        end_user_repository=end_user_repository,
        apple_id_token_verifier=core.apple_id_token_verifier,
        member_login_service=member_login_service,
    )
