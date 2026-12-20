"""Provision dedicated store review identities and synthetic data without changing login policy."""

from uuid import UUID, uuid4

from portal.application.app.commands import ProvisionIdentityCommand
from portal.application.app.end_user_provisioning_service import EndUserProvisioningService
from portal.domain.app.review_accounts import ReviewAccount, ReviewConflict, ReviewSeedPort
from portal.domain.auth.constants import REVIEW_STORES
from portal.libs.decorators.sentry_tracer import distributed_trace


class ReviewAccountService:
    def __init__(self, repository: ReviewSeedPort, provisioning: EndUserProvisioningService):
        self._repository = repository
        self._provisioning = provisioning

    async def _create(self, email: str, name: str, fellowship_id: UUID, *, owner: bool) -> ReviewAccount:
        result = await self._provisioning.provision(ProvisionIdentityCommand(email=email, display_name=name, locale_code="en"))
        if result.end_user_id is None:
            raise ReviewConflict("Missing End user.")
        account = ReviewAccount(result.auth_user_id, result.end_user_id, fellowship_id)
        await self._repository.register(account, owner=owner)
        return account

    @distributed_trace()
    async def provision(self, store: str) -> dict[str, tuple[str, ReviewAccount]]:
        results = {}
        for email, key in REVIEW_STORES.items():
            if store not in ("both", key):
                continue
            owner_email = f"{key}-review-owner@example.invalid"
            owner = await self._repository.find(owner_email, owner=True)
            reviewer = await self._repository.find(email, owner=False)
            action = "unchanged"
            if owner is None:
                if reviewer:
                    raise ReviewConflict("Missing synthetic Owner. Inspect the existing account.")
                owner = await self._create(owner_email, f"{key.title()} Guide", uuid4(), owner=True)
                await self._repository.create_fellowship(owner, f"{key.title()} Review Fellowship")
                action = "created"
            await self._repository.validate(owner, reviewer)
            if reviewer is None:
                reviewer = await self._create(email, f"{key.title()} Reviewer", owner.fellowship_id, owner=False)
                await self._repository.add_reviewer(reviewer)
                if action != "created":
                    action = "recovered"
            results[key] = (action, reviewer)
        return results
