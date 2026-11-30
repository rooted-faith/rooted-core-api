"""SQLAlchemy-backed persistence for per-Fellowship notification preferences (ROO-143)."""

from typing import Optional
from uuid import UUID

from portal.domain.fellowship.entities import FellowshipNotificationPreference
from portal.libs.database import Session
from portal.models.fellowship import FellowshipMembership
from portal.models.fellowship import FellowshipNotificationPreference as FellowshipNotificationPreferenceModel

_SWITCHES = tuple(name for name in FellowshipNotificationPreference.model_fields if name != "membership_id")


class FellowshipNotificationPreferenceRepository:
    """One row per current membership; every read joins the current (not soft-deleted) membership."""

    def __init__(self, session: Session):
        self._session = session

    async def get_preference(self, membership_id: UUID) -> Optional[FellowshipNotificationPreference]:
        return await (
            self._session.select(
                FellowshipNotificationPreferenceModel.membership_id, *(getattr(FellowshipNotificationPreferenceModel, name) for name in _SWITCHES)
            )
            .select_from(FellowshipNotificationPreferenceModel)
            .join(FellowshipMembership, FellowshipMembership.id == FellowshipNotificationPreferenceModel.membership_id)
            .where(FellowshipMembership.is_deleted == False)
            .where(FellowshipNotificationPreferenceModel.is_deleted == False)
            .where(FellowshipNotificationPreferenceModel.membership_id == membership_id)
            .fetchrow(as_model=FellowshipNotificationPreference)
        )

    async def save_preference(self, preference: FellowshipNotificationPreference) -> None:
        switches = preference.model_dump(include=set(_SWITCHES))
        await (
            self._session.insert(FellowshipNotificationPreferenceModel)
            .values(membership_id=preference.membership_id, **switches)
            .on_conflict_do_update(
                index_elements=[FellowshipNotificationPreferenceModel.membership_id],
                index_where=FellowshipNotificationPreferenceModel.is_deleted == False,
                set_=switches,
            )
            .execute()
        )
