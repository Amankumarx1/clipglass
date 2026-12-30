import logging
import time
from collections import defaultdict
from fastapi import APIRouter, Request, HTTPException, status
from schemas.explainer import ExplainerGenerateRequest, ExplainerGenerateResponse
from services.explainer_service import generate_explainer_short
from services.security_service import get_real_client_ip
from services.redis_store import check_sliding_rate_limit
from app.config import settings

router = APIRouter(prefix="/api/v1/explainer", tags=["Explainer"])
logger = logging.getLogger(__name__)

ip_explainer_timestamps = defaultdict(list)

@router.post("/generate", response_model=ExplainerGenerateResponse)
async def create_explainer_short(request: Request, body: ExplainerGenerateRequest):
    client_ip = get_real_client_ip(request)

    allowed, retry_after = check_sliding_rate_limit(
        "explainer", client_ip, 600.0, settings.RATE_LIMIT_JOBS_PER_10_MINUTES, ip_explainer_timestamps
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            headers={"Retry-After": str(retry_after)},
            detail={
                "code": "rate-limited",
                "title": "Explainer Rate Limit Reached",
                "explanation": f"You can generate at most {settings.RATE_LIMIT_JOBS_PER_10_MINUTES} explainer videos per 10 minutes.",
                "suggestedAction": "Please wait a few minutes before starting a new generation."
            }
        )

    try:
        job_id, duration, script = await generate_explainer_short(body, client_ip)
        return ExplainerGenerateResponse(
            jobId=job_id,
            topic=body.topic,
            style=body.style,
            script=script,
            duration=duration,
            message="Viral explainer short generated successfully!"
        )
    except Exception as exc:
        logger.warning("create_explainer_short failed type=%s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Explainer video generation failed. Please try again."
        )

