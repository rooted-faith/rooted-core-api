"""
Support admin API router aggregate.
"""

from portal.routers.auth_router import AuthRouter

from .fellowship_report import router as fellowship_report_router

router = AuthRouter(is_admin=True)
router.include_router(fellowship_report_router, prefix="/fellowship-reports", tags=["Support Fellowship Report"])
