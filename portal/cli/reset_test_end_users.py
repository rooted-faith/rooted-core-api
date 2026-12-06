"""
Reset the ten fixed test End users (test001@test.local..test010@test.local) in dev/stg and synchronize
the Firebase Remote Config Server template test-passcode policy (ROO-226, ROO-227).
"""

import asyncio

import click

from portal.application.app.end_user_provisioning_service import EndUserProvisioningService
from portal.application.app.fixed_test_user_reset_service import FixedTestUserResetPostCommitError, FixedTestUserResetPreflightError, FixedTestUserResetService
from portal.application.app.results import FixedTestUsersResetResult
from portal.config import settings
from portal.container import Container
from portal.domain.app.ports import OtpTestPolicySynchronizerPort
from portal.domain.auth.ports import OtpTokenPort
from portal.infrastructure.cache.otp_token_cache import OtpTokenCache
from portal.infrastructure.firebase.firebase_otp_test_policy_sync import FirebaseOtpTestPolicySynchronizer
from portal.infrastructure.firebase.project_validator import FirebaseCredentialsProjectValidator
from portal.infrastructure.persistence.repositories.app.end_user_repository import EndUserRepository, PreferencesRepository
from portal.infrastructure.persistence.repositories.app.fixed_test_user_reset_repository import FixedTestUserResetRepository
from portal.infrastructure.persistence.repositories.bible.bible_repository import BibleRepository
from portal.infrastructure.persistence.repositories.user_repository import UserRepository
from portal.libs.logger import logger


def _create_otp_token_store(container: Container) -> OtpTokenPort:
    return OtpTokenCache(redis_client=container.redis_client())


def _create_remote_config_synchronizer() -> OtpTestPolicySynchronizerPort:
    return FirebaseOtpTestPolicySynchronizer(settings.FIREBASE_CREDENTIALS)


def _format_reset_report(result: FixedTestUsersResetResult) -> list[str]:
    replaced_count = sum(1 for user in result.users if user.replaced)
    created_count = len(result.users) - replaced_count
    lines = [
        f"Environment: {result.environment} | Firebase project: {result.firebase_project_id} | Default Bible version: {result.bible_version}",
        f"Database reset: committed ({created_count} created, {replaced_count} replaced, {result.dissolved_fellowship_count} owned Fellowship(s) dissolved and purged)",
    ]
    for user in result.users:
        action = "replaced" if user.replaced else "created"
        lines.append(f"  - {user.email} ({user.display_name}) [{action}] auth_user_id={user.auth_user_id} end_user_id={user.end_user_id}")
    otp_status = "cleared" if result.otp_challenges_cleared else "FAILED (database changes were NOT rolled back)"
    lines.append(f"OTP challenges: {otp_status}")
    if result.remote_config_sync is not None:
        sync = result.remote_config_sync
        version_suffix = f", version={sync.version_number}" if sync.version_number else ""
        lines.append(
            f"Remote Config: published to {sync.project_id} Server template "
            f"(otp_test_mode_enabled=true, otp_test_allowlist={sync.allowlist_count} entries, {len(sync.added_emails)} added{version_suffix})"
        )
    elif result.remote_config_error is not None:
        lines.append(
            f"Remote Config: FAILED ({result.remote_config_error}; database changes were NOT rolled back; "
            "rerunning performs another destructive reset before retrying configuration)"
        )
    else:
        lines.append("Remote Config: not published")
    return lines


async def reset_test_end_users() -> FixedTestUsersResetResult:
    """Run the transactional database reset, post-commit OTP challenge cleanup, and Remote Config synchronization."""
    container = Container()
    session = container.db_session()
    try:
        bible_repository = BibleRepository(session)
        provisioning_service = EndUserProvisioningService(
            user_repository=UserRepository(session),
            end_user_repository=EndUserRepository(session),
            preferences_repository=PreferencesRepository(session),
            bible_repository=bible_repository,
            password_provider=container.password_provider(),
        )
        service = FixedTestUserResetService(
            reset_repository=FixedTestUserResetRepository(session),
            bible_repository=bible_repository,
            provisioning_service=provisioning_service,
            firebase_project_validator=FirebaseCredentialsProjectValidator(settings.FIREBASE_CREDENTIALS),
            remote_config_synchronizer=_create_remote_config_synchronizer(),
            otp_token_store=_create_otp_token_store(container),
            commit=session.commit,
            rollback=session.rollback,
            explicit_env=settings.explicit_env,
        )
        return await service.reset()
    finally:
        await session.close()


def reset_test_end_users_process() -> None:
    """Synchronous Click entry point for resetting the ten fixed test End users."""
    try:
        result = asyncio.run(reset_test_end_users())
    except FixedTestUserResetPreflightError as error:
        raise click.ClickException(str(error)) from error
    except FixedTestUserResetPostCommitError as error:
        for line in _format_reset_report(error.result):
            click.echo(line)
        raise click.ClickException(str(error)) from error
    except click.ClickException, click.Abort:
        raise
    except Exception as error:
        logger.exception(error)
        raise click.ClickException(f"Fixed test End-user reset failed and was rolled back; no database changes were written: {error}") from error

    for line in _format_reset_report(result):
        click.echo(line)
