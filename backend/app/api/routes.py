from fastapi import APIRouter

from app.api.activity import router as activity_router
from app.api.ai import router as ai_router
from app.api.assistant import router as assistant_router
from app.api.annotation import router as annotation_router
from app.api.auth import router as auth_router
from app.api.batches import router as batches_router
from app.api.demo import router as demo_router
from app.api.fit_scoring import router as fit_scoring_router
from app.api.health import router as health_router
from app.api.jobs import router as jobs_router
from app.api.leads import router as leads_router
from app.api.metrics import router as metrics_router
from app.api.outreach_review import router as outreach_review_router
from app.api.push import router as push_router
from app.api.seller_profile import router as seller_profile_router
from app.api.workspace import router as workspace_router

router = APIRouter()
router.include_router(health_router)
router.include_router(activity_router)
router.include_router(batches_router)
router.include_router(leads_router)
router.include_router(fit_scoring_router)
router.include_router(ai_router)
router.include_router(push_router)
router.include_router(outreach_review_router)
router.include_router(metrics_router)
router.include_router(demo_router)
router.include_router(seller_profile_router)
router.include_router(annotation_router)
router.include_router(jobs_router)
router.include_router(auth_router)
router.include_router(workspace_router)
router.include_router(assistant_router)
