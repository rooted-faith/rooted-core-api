"""Production store review sign-in. Never provision or resolve a second identity after redemption."""

import hmac
import re
import secrets
from dataclasses import dataclass
from uuid import UUID

from pydantic import SecretStr

from portal.application.auth.results import UserSensitive
from portal.config import settings
from portal.domain.app.ports import AccountDeletionRepositoryPort, EndUserRepositoryPort
from portal.domain.auth.constants import REVIEW_STORES, OtpDeliveryMode
from portal.domain.auth.entities import OtpChallenge
from portal.domain.auth.ports import ReviewPolicyPort, UserRepositoryPort
from portal.domain.fellowship.constants import FellowshipDiscoverability, FellowshipRole
from portal.domain.fellowship.ports import FellowshipRepositoryPort
from portal.libs.decorators.sentry_tracer import distributed_trace


@dataclass(frozen=True)
class ReviewGrant:
    user: UserSensitive
    end_user_id: UUID
    generation: str
    passcode: SecretStr

    def challenge(self, nonce: str) -> OtpChallenge:
        payload = f"review:{self.user.id}:{self.end_user_id}:{self.generation}:{nonce}:{self.passcode.get_secret_value()}"
        digest = hmac.digest(settings.JWT_SECRET_KEY.encode(), payload.encode(), "sha256").hex()
        return OtpChallenge(delivery_mode=OtpDeliveryMode.FIXED, code_hash=f"{nonce}:{digest}")


class ReviewPasscodeService:
    def __init__(
        self,
        policy: ReviewPolicyPort,
        users: UserRepositoryPort,
        members: EndUserRepositoryPort,
        accounts: AccountDeletionRepositoryPort,
        fellowships: FellowshipRepositoryPort,
    ):
        self._policy = policy
        self._users = users
        self._members = members
        self._accounts = accounts
        self._fellowships = fellowships

    @distributed_trace()
    async def _grant(self, email: str) -> ReviewGrant | None:
        store = REVIEW_STORES.get(email)
        if settings.explicit_env != "prod" or not store:
            return None
        if not settings.JWT_SECRET_KEY or settings.JWT_SECRET_KEY == "change-me-in-production":
            return None
        auth_id, fellowship_id, secret = settings.review_identity(store)
        code = secret.get_secret_value()
        if not re.fullmatch("[0-9]{6}", code) or settings.REVIEW_APPLE_CODE == settings.REVIEW_GOOGLE_CODE or code in ("123456", settings.OTP_FIXED_CODE):
            return None
        if not auth_id or not fellowship_id:
            return None
        generation = await self._policy.generation(email)
        if not generation:
            return None
        user = await self._users.get_sensitive_by_email_without_profile(email)
        if (
            not user
            or str(user.id) != auth_id
            or user.email != email
            or not user.verified
            or not user.is_active
            or await self._accounts.is_platform_admin(user.id)
        ):
            return None
        member = await self._members.get_by_auth_user_id(user.id)
        if not member:
            return None
        memberships = await self._fellowships.list_for_user(member.id)
        if len(memberships) != 1:
            return None
        membership = memberships[0]
        if (
            str(membership.fellowship_id) != fellowship_id
            or membership.discoverability != FellowshipDiscoverability.PRIVATE
            or membership.role != FellowshipRole.MEMBER
            or membership.active_member_count != 2
        ):
            return None
        return ReviewGrant(user, member.id, generation, secret)

    @distributed_trace()
    async def issue(self, email: str) -> OtpChallenge | None:
        grant = await self._grant(email)
        return grant.challenge(secrets.token_hex(16)) if grant else None

    @distributed_trace()
    async def verify(self, email: str, code: str, challenge: OtpChallenge) -> ReviewGrant | None:
        grant = await self._grant(email)
        nonce = challenge.code_hash.partition(":")[0]
        if grant and grant.challenge(nonce) == challenge and secrets.compare_digest(code.encode(), grant.passcode.get_secret_value().encode()):
            return grant
        return None
