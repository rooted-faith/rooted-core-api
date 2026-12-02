"""Member report API serializers (camelCase JSON via serialization_alias) (ROO-145)."""

from datetime import datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from portal.domain.fellowship.constants import REPORT_DETAILS_MAX_LENGTH


class ReportPublicationRequest(BaseModel):
    """Why you report this publication. Its author never learns who reported it."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(..., description="spam | harassment | hate | sexual_content | violence_or_harm | privacy_disclosure | other")
    details: Optional[str] = Field(default=None, max_length=REPORT_DETAILS_MAX_LENGTH, description="Optional context for the platform reviewer")


class ReportReceiptResponse(BaseModel):
    """Your own report. A retry while it is open returns this same report."""

    id: UUID
    publication_id: UUID = Field(..., serialization_alias="publicationId")
    reason: str = Field(..., description="spam | harassment | hate | sexual_content | violence_or_harm | privacy_disclosure | other")
    status: str = Field(..., description="open | dismissed | content_hidden")
    created_at: datetime = Field(..., serialization_alias="createdAt")
