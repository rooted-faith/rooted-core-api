"""PostgreSQL storage for the store review CLI. Never adopt unmarked credentials."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import sqlalchemy as sa

from portal.domain.app.review_accounts import ReviewAccount, ReviewConflict
from portal.infrastructure.persistence.repositories.app.account_deletion_repository import AccountDeletionRepository
from portal.infrastructure.persistence.repositories.fellowship.fellowship_repository import FellowshipRepository
from portal.libs.database import Session
from portal.models.app import AppUser
from portal.models.auth import AuthIdentityLink, AuthUser
from portal.models.fellowship import FellowshipMembership, FellowshipPublication
from portal.models.journal.diary import Diary
from portal.models.journal.personal_prayer import PersonalPrayer


def _marker(email: str, fellowship_id: UUID) -> str:
    return f"store-review:v1:{email}:{fellowship_id}"


class ReviewSeedRepository:
    def __init__(self, session: Session):
        self._session = session
        self._fellowships = FellowshipRepository(session)
        self._accounts = AccountDeletionRepository(session)

    async def find(self, email: str, *, owner: bool) -> ReviewAccount | None:
        rows = await self._session.fetch(
            sa.select(AuthUser.id, AuthUser.email, AuthUser.remark, AuthUser.is_active, AuthUser.verified, AuthUser.is_deleted)
            .where(sa.func.lower(AuthUser.email) == email)
            .with_for_update()
        )
        if not rows:
            return None
        row = rows[0]
        uid = row["id"]
        conflict = ReviewConflict(f"Refusing to use an unexpected or privileged credential for {email}.")
        try:
            fid = UUID((row["remark"] or "").split(":")[-1])
        except ValueError:
            raise conflict from None
        if (
            len(rows) != 1
            or row["email"] != email
            or row["remark"] != _marker(email, fid)
            or row["is_active"] != (not owner)
            or not row["verified"]
            or row["is_deleted"]
            or await self._accounts.is_platform_admin(uid)
            or await self._session.select(AuthIdentityLink.id).where(AuthIdentityLink.user_id == uid).fetchval()
        ):
            raise conflict
        user_id = await self._session.select(AppUser.id).where(AppUser.auth_user_id == uid).where(AppUser.is_deleted == False).fetchval()
        if not user_id:
            raise conflict
        return ReviewAccount(uid, user_id, fid)

    async def register(self, account: ReviewAccount, *, owner: bool) -> None:
        email = await self._session.select(AuthUser.email).where(AuthUser.id == account.auth_id).fetchval()
        await (
            self._session.update(AuthUser)
            .where(AuthUser.id == account.auth_id)
            .values(remark=_marker(email, account.fellowship_id), is_active=not owner)
            .execute()
        )

    async def validate(self, owner: ReviewAccount, reviewer: ReviewAccount | None) -> None:
        fid = owner.fellowship_id
        conflict = ReviewConflict("Unexpected review Fellowship or membership. Inspect manually.")
        if not await self._fellowships.lock_fellowship(fid):
            raise conflict
        group = await self._fellowships.get_by_id(fid)
        if not group or group.discoverability != "private" or await self._fellowships.count_active_members(fid) != (2 if reviewer else 1):
            raise conflict
        for account, role in ((owner, "owner"), (reviewer, "member")):
            if account is None:
                continue
            membership = await self._fellowships.get_membership(fellowship_id=fid, user_id=account.user_id)
            if account.fellowship_id != fid or not membership or membership.role != role or await self._accounts.list_fellowship_ids(account.user_id) != [fid]:
                raise conflict

    async def _join(self, account: ReviewAccount, role: str) -> UUID:
        membership_id = uuid4()
        await self._fellowships.insert_membership(
            dict(id=membership_id, user_id=account.user_id, fellowship_id=account.fellowship_id, role=role, covenant_accepted_at=datetime.now(UTC))
        )
        return membership_id

    async def create_fellowship(self, owner: ReviewAccount, name: str) -> None:
        await self._fellowships.insert_fellowship(dict(id=owner.fellowship_id, name=name, discoverability="private"))
        membership_id = await self._join(owner, "owner")
        for kind, body in (
            ("post", "Welcome to our practice Fellowship. What brought you joy today?"),
            ("prayer", "Please pray for patience and kindness this week."),
        ):
            await (
                self._session.insert(FellowshipPublication)
                .values(
                    id=uuid4(),
                    fellowship_id=owner.fellowship_id,
                    author_user_id=owner.user_id,
                    author_membership_id=membership_id,
                    kind=kind,
                    body=body,
                    audience_scope="fellowship",
                    visibility="internal",
                    prayer_outcome="ongoing" if kind == "prayer" else None,
                )
                .execute()
            )

    async def add_reviewer(self, reviewer: ReviewAccount) -> None:
        await self._join(reviewer, "member")
        today = datetime.now(UTC).date()
        await (
            self._session.insert(Diary)
            .values(id=uuid4(), user_id=reviewer.user_id, date=today, title="Practice walk", body="I noticed the trees today.")
            .execute()
        )
        await (
            self._session.insert(PersonalPrayer)
            .values(id=uuid4(), user_id=reviewer.user_id, date=today, title="Practice gratitude", body="Help me notice small acts of kindness.")
            .execute()
        )
