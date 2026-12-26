"""
Root DI container: composes core, admin, app, and events sub-containers.
"""

from dependency_injector import containers, providers

from portal.containers.admin import AdminContainer
from portal.containers.app import AppContainer
from portal.containers.core import CoreContainer
from portal.containers.events import EventsContainer
from portal.events.bus import EventBus


class RootContainer(containers.DeclarativeContainer):
    """Application composition root."""

    wiring_config = containers.WiringConfiguration(modules=[], packages=["portal.application", "portal.routers", "portal.routers.admin", "portal.middlewares"])

    core = providers.Container(CoreContainer)
    admin: AdminContainer = providers.Container(AdminContainer, core=core)
    app: AppContainer = providers.Container(AppContainer, core=core, file_service=admin.content.file_service)
    events = providers.Container(EventsContainer, core=core)

    config = core.config
    postgres_connection = core.postgres_connection
    db_session = core.db_session
    request_session = core.request_session
    redis_client = core.redis_client
    jwt_provider = core.jwt_provider
    password_provider = core.password_provider
    refresh_token_provider = core.refresh_token_provider
    token_blacklist_provider = core.token_blacklist_provider
    member_refresh_app_binding_provider = core.member_refresh_app_binding_provider

    user_repository = admin.user_repository
    user_read_service = admin.user_read_service
    admin_user_service = admin.admin_user_service
    login_service = admin.login_service
    admin_google_auth_service = admin.admin_google_auth_service
    refresh_token_service = admin.refresh_token_service
    member_web_app_registry = admin.member_web_app_registry
    locale_service = admin.locale_service
    setting_service = admin.setting_service
    permission_service = admin.permission_service
    resource_service = admin.resource_service
    role_service = admin.role_service
    verb_service = admin.verb_service
    permission_checker = admin.permission_checker
    rbac_audit_service = admin.rbac_audit_service

    file_service = admin.content.file_service
    legal_document_service = admin.content.legal_document_service

    app_support_service = app.app_support_service
    bible_service = app.bible_service
    verse_mark_service = app.verse_mark_service
    youversion_client = app.youversion_client
    devotion_service = app.devotion_service
    daily_lesson_start_service = app.daily_lesson_start_service
    daily_devotion_completion_service = app.daily_devotion_completion_service
    diary_service = app.diary_service
    personal_prayer_service = app.personal_prayer_service
    journal_timeline_service = app.journal_timeline_service
    journey_review_service = app.journey_review_service
    end_user_provisioning_service = app.end_user_provisioning_service
    preferences_service = app.preferences_service
    account_deletion_service = app.account_deletion_service
    fellowship_service = app.fellowship_service
    fellowship_admission_service = app.fellowship_admission_service
    fellowship_group_service = app.fellowship_group_service
    fellowship_departure_service = app.fellowship_departure_service
    fellowship_publication_service = app.fellowship_publication_service
    fellowship_care_service = app.fellowship_care_service
    fellowship_notification_preference_service = app.fellowship_notification_preference_service
    fellowship_report_service = app.fellowship_report_service
    feedback_service = app.feedback_service
    admin_feedback_service = admin.admin_feedback_service
    app_auth_service = app.app_auth_service
    app_apple_auth_service = app.app_apple_auth_service
    app_google_auth_service = app.app_google_auth_service
    push_service = app.push_service

    event_bus = events.event_bus

    @staticmethod
    def register_event_handlers(event_bus_instance: EventBus, container: "RootContainer") -> None:
        """
        Register event handlers via events sub-container.
        :param event_bus_instance:
        :param container:
        :return:
        """
        EventsContainer.register_event_handlers(event_bus_instance, container.events)
