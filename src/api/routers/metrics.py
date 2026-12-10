from fastapi import APIRouter, Depends, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from src.core.dependencies import get_model_repository, get_order_repository
from src.core.observability import get_monitoring_summary, sync_model_metrics
from src.infra.abstractions.model_repository import ModelRepository
from src.infra.abstractions.order_repository import OrderRepository

router = APIRouter(tags=["metrics"])


@router.get("/metrics")
def get_metrics(model_repo: ModelRepository = Depends(get_model_repository)):
    """Expose HTTP and ML metrics in Prometheus text exposition format."""
    sync_model_metrics(model_repo)
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


@router.get("/v1/monitoring/summary")
def get_monitoring_summary_endpoint(
    model_repo: ModelRepository = Depends(get_model_repository),
    order_repo: OrderRepository = Depends(get_order_repository),
):
    """Return structured JSON telemetry for the unified MLOps Control Center UI."""
    return get_monitoring_summary(model_repo=model_repo, order_repo=order_repo)
