"""PostgreSQL persistence for App feedback (ROO-374)."""

from portal.domain.feedback.entities import Feedback
from portal.libs.database import Session
from portal.models.app import AppFeedback


class FeedbackRepository:
    def __init__(self, session: Session):
        self._session = session

    async def insert(self, feedback: Feedback) -> None:
        await self._session.insert(AppFeedback).values(**feedback.model_dump(), updated_at=feedback.created_at).execute()
