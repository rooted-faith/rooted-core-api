"""
Operational reset of the ten fixed test End users (ROO-226).

Prepares exactly test001@test.local through test010@test.local in dev/stg with
fresh Auth credentials, End users, and Preferences in one database transaction,
then clears outstanding OTP challenges for those identities.
"""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Optional
from uuid import UUID

from portal.application.app.commands import ProvisionIdentityCommand
from portal.application.app.end_user_provisioning_service import EndUserProvisioningService
from portal.application.app.results import FixedTestUsersResetResult, ProvisionedFixedTestUser
from portal.domain.app.constants import FIXED_TEST_END_USER_BIBLE_VERSION_ID, FIXED_TEST_END_USER_LOCALE_CODE, FIXED_TEST_END_USERS
from portal.domain.app.entities import FixedTestUserCredential
from portal.domain.app.ports import FirebaseProjectValidatorPort, FixedTestUserResetRepositoryPort
from portal.domain.auth.constants import OTP_TEST_ENVIRONMENTS, OTP_TEST_FIREBASE_PROJECT_ID
from portal.domain.auth.ports import OtpTokenPort
from portal.domain.bible.ports import BibleRepositoryPort
from portal.libs.tracing.distributed_trace import distributed_trace


class FixedTestUserResetError(Exception):
    """Base error for fixed test End-user reset failures."""


class FixedTestUserResetPreflightError(FixedTestUserResetError):
    """Raised when preflight guards reject the reset before any destructive write."""


class FixedTestUserResetPostCommitError(FixedTestUserResetError):
    """Raised when the database reset committed, but post-commit external store cleanup failed."""

    def __init__(self, message: str, *, result: FixedTestUsersResetResult, failed_emails: tuple[str, ...]) -> None:
        super().__init__(message)
        self.result = result
        self.failed_emails = failed_emails


class FixedTestUserResetService:
    """Reset the ten fixed test End users in one database transaction and clear their OTP challenges."""

    def __init__(
        self,
        *,
        reset_repository: FixedTestUserResetRepositoryPort,
        bible_repository: BibleRepositoryPort,
        provisioning_service: EndUserProvisioningService,
        firebase_project_validator: FirebaseProjectValidatorPort,
        otp_token_store: OtpTokenPort,
        commit: Callable[[], Awaitable[None]],
        rollback: Callable[[], Awaitable[None]],
        explicit_env: Optional[str],
        clock: Optional[Callable[[], datetime]] = None,
    ):
        self._reset_repository = reset_repository
        self._bible_repository = bible_repository
        self._provisioning_service = provisioning_service
        self._firebase_project_validator = firebase_project_validator
        self._otp_token_store = otp_token_store
        self._commit = commit
        self._rollback = rollback
        self._explicit_env = explicit_env
        self._clock = clock or (lambda: datetime.now(UTC))

    async def _preflight(self) -> tuple[str, str, dict[str, FixedTestUserCredential]]:
        if not self._explicit_env or self._explicit_env not in OTP_TEST_ENVIRONMENTS:
            allowed = ", ".join(sorted(OTP_TEST_ENVIRONMENTS))
            raise FixedTestUserResetPreflightError(
                f"Refusing to reset test End users: ENV must be explicitly set to one of ({allowed}), got {self._explicit_env!r}"
            )

        try:
            project_id = self._firebase_project_validator.get_project_id()
        except Exception as error:  # noqa: BLE001 - malformed credential payload must fail preflight cleanly
            raise FixedTestUserResetPreflightError(f"Refusing to reset test End users: Firebase credentials are invalid ({type(error).__name__})") from error

        if not project_id:
            raise FixedTestUserResetPreflightError(
                f"Refusing to reset test End users: Firebase credentials are not configured (expected project {OTP_TEST_FIREBASE_PROJECT_ID!r})"
            )
        if project_id != OTP_TEST_FIREBASE_PROJECT_ID:
            raise FixedTestUserResetPreflightError(
                f"Refusing to reset test End users: Firebase project {project_id!r} does not match required {OTP_TEST_FIREBASE_PROJECT_ID!r}"
            )

        if not await self._bible_repository.youversion_bible_id_is_active(FIXED_TEST_END_USER_BIBLE_VERSION_ID):
            raise FixedTestUserResetPreflightError(
                f"Refusing to reset test End users: active Traditional Chinese Bible version {FIXED_TEST_END_USER_BIBLE_VERSION_ID!r} is missing"
            )

        fixed_emails = [email for email, _ in FIXED_TEST_END_USERS]
        existing = await self._reset_repository.list_existing_credentials(fixed_emails)
        admin_collisions = sorted(item.email for item in existing if item.is_admin_identity)
        if admin_collisions:
            raise FixedTestUserResetPreflightError(
                f"Refusing to reset test End users: target email(s) belong to Admin User identities ({', '.join(admin_collisions)})"
            )

        by_email = {item.email.strip().lower(): item for item in existing}
        return self._explicit_env, project_id, by_email

    @distributed_trace()
    async def reset(self) -> FixedTestUsersResetResult:
        environment, firebase_project_id, existing_by_email = await self._preflight()

        existing_auth_user_ids = [item.auth_user_id for item in existing_by_email.values()]
        existing_end_user_ids = [item.end_user_id for item in existing_by_email.values() if item.end_user_id is not None]
        dissolved_fellowship_ids: list[UUID] = []
        provisioned_users: list[ProvisionedFixedTestUser] = []

        try:
            if existing_end_user_ids:
                owned_ids = await self._reset_repository.list_owned_fellowship_ids(existing_end_user_ids)
                member_ids = await self._reset_repository.list_member_fellowship_ids(existing_end_user_ids)
                locked_fellowship_ids = set(owned_ids) | set(member_ids)
                await self._reset_repository.lock_fellowships(sorted(locked_fellowship_ids))
                await self._reset_repository.lock_end_users(existing_end_user_ids)

                # Re-read owned Fellowships after acquiring locks so concurrent ownership changes cannot escape purge.
                owned_ids = await self._reset_repository.list_owned_fellowship_ids(existing_end_user_ids)
                newly_discovered = sorted(set(owned_ids) - locked_fellowship_ids)
                if newly_discovered:
                    await self._reset_repository.lock_fellowships(newly_discovered)

                dissolved_fellowship_ids = owned_ids
                await self._reset_repository.dissolve_and_purge_owned_fellowships(dissolved_fellowship_ids, decided_at=self._clock())

            if existing_auth_user_ids or existing_end_user_ids:
                await self._reset_repository.purge_non_owned_contributions_and_identities(
                    end_user_ids=existing_end_user_ids, auth_user_ids=existing_auth_user_ids
                )

            for email, display_name in FIXED_TEST_END_USERS:
                provisioned = await self._provisioning_service.provision(
                    ProvisionIdentityCommand(
                        email=email,
                        password=None,
                        display_name=display_name,
                        create_end_user=True,
                        is_admin=False,
                        is_superuser=False,
                        locale_code=FIXED_TEST_END_USER_LOCALE_CODE,
                    )
                )
                if provisioned.end_user_id is None:
                    raise RuntimeError(f"Provisioning did not produce an End user for {email}")
                previous = existing_by_email.get(email)
                provisioned_users.append(
                    ProvisionedFixedTestUser(
                        email=email,
                        display_name=display_name,
                        auth_user_id=provisioned.auth_user_id,
                        end_user_id=provisioned.end_user_id,
                        replaced=previous is not None,
                    )
                )

            await self._commit()
        except Exception:
            await self._rollback()
            raise

        failed_emails: list[str] = []
        last_error: Optional[Exception] = None
        for email, _ in FIXED_TEST_END_USERS:
            try:
                await self._otp_token_store.clear(email)
            except Exception as error:  # noqa: BLE001 - external Redis failure after DB commit must be reported accurately
                failed_emails.append(email)
                last_error = error

        result = FixedTestUsersResetResult(
            environment=environment,
            firebase_project_id=firebase_project_id,
            bible_version=FIXED_TEST_END_USER_BIBLE_VERSION_ID,
            users=provisioned_users,
            dissolved_fellowship_count=len(dissolved_fellowship_ids),
            otp_challenges_cleared=not failed_emails,
        )
        if failed_emails:
            raise FixedTestUserResetPostCommitError(
                f"Database reset committed, but clearing outstanding OTP challenges failed for {len(failed_emails)} email(s) "
                f"({type(last_error).__name__}: {last_error}). Database changes were NOT rolled back.",
                result=result,
                failed_emails=tuple(failed_emails),
            )
        return result
