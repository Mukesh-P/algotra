from fastapi import APIRouter

from ..config import get_settings

router = APIRouter(tags=["health"])


@router.get("/health")
def health():
    s = get_settings()
    if s.is_production:
        return {"status": "ok"}   # public endpoint: reveal nothing else
    return {
        "status": "ok",
        "app": s.app_name,
        "paper_trading": s.paper_trading,
    }
