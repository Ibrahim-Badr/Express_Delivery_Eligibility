from fastapi import APIRouter, Depends, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from src.core.dependencies import get_model_repository
from src.core.observability import sync_model_metrics
from src.infra.abstractions.model_repository import ModelRepository

router = APIRouter(tags=["metrics"])


@router.get("/metrics")
def get_metrics(model_repo: ModelRepository = Depends(get_model_repository)):
    """Expose HTTP and ML metrics in Prometheus text exposition format."""
    sync_model_metrics(model_repo)
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
