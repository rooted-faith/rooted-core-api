"""
v1 API router
"""

from fastapi import APIRouter

from .app_support import router as app_support_router
from .auth import router as auth_router
from .bible import router as bible_router
from .bible_marks import router as bible_marks_router
from .devotion import router as devotion_router
from .feedback import router as feedback_router
from .fellowship import router as fellowship_router
from .fellowship_admission import application_router as fellowship_application_router
from .fellowship_admission import invitation_router as fellowship_invitation_router
from .fellowship_admission import router as fellowship_admission_router
from .fellowship_care import router as fellowship_care_router
from .fellowship_departure import router as fellowship_departure_router
from .fellowship_groups import router as fellowship_groups_router
from .fellowship_notification_preferences import router as fellowship_notification_preferences_router
from .fellowship_publications import router as fellowship_publications_router
from .fellowship_reports import router as fellowship_reports_router
from .journal_diaries import router as journal_diaries_router
from .journal_prayers import router as journal_prayers_router
from .journal_review import router as journal_review_router
from .journal_timeline import router as journal_timeline_router
from .public_fellowship_publications import router as public_fellowship_publications_router
from .push import router as push_router
from .user import router as user_router

router = APIRouter()

router.include_router(app_support_router, prefix="/app-support", tags=["App support"])
router.include_router(auth_router, prefix="/auth", tags=["Auth"])
router.include_router(bible_router, prefix="/bible", tags=["Bible"])
router.include_router(bible_marks_router, prefix="/bible", tags=["Bible marks"])
router.include_router(devotion_router, prefix="/devotion", tags=["Devotion"])
router.include_router(fellowship_router, prefix="/fellowships", tags=["Fellowships"])
router.include_router(fellowship_admission_router, prefix="/fellowships", tags=["Fellowship admission"])
router.include_router(fellowship_groups_router, prefix="/fellowships", tags=["Fellowship Groups and roles"])
router.include_router(fellowship_departure_router, prefix="/fellowships", tags=["Fellowship departure and dissolution"])
router.include_router(fellowship_publications_router, prefix="/fellowships", tags=["Fellowship publications"])
router.include_router(fellowship_care_router, prefix="/fellowships", tags=["Fellowship Member care"])
router.include_router(fellowship_reports_router, prefix="/fellowships", tags=["Fellowship reports"])
router.include_router(fellowship_notification_preferences_router, prefix="/fellowships", tags=["Fellowship notification preferences"])
router.include_router(fellowship_invitation_router, prefix="/fellowship-invitations", tags=["Fellowship admission"])
router.include_router(fellowship_application_router, prefix="/fellowship-applications", tags=["Fellowship admission"])
router.include_router(feedback_router, prefix="/feedback", tags=["Feedback"])
router.include_router(journal_diaries_router, prefix="/journal", tags=["Journal"])
router.include_router(journal_prayers_router, prefix="/journal", tags=["Journal"])
router.include_router(journal_timeline_router, prefix="/journal", tags=["Journal"])
router.include_router(journal_review_router, prefix="/journal", tags=["Journal"])
router.include_router(public_fellowship_publications_router, prefix="/public/fellowships", tags=["Public Fellowship publications"])
router.include_router(push_router, prefix="/push", tags=["Push"])
router.include_router(user_router, prefix="/users", tags=["Users"])
