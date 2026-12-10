import time

from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import RedirectResponse

from src.api.error_handlers import (
    global_exception_handler,
    invalid_input_handler,
    model_unavailable_handler,
    not_found_handler,
    validation_exception_handler,
)
from src.api.routers import health, metrics, model, orders, predictions, streaming
from src.api.schemas import OrderFeatures, Prediction
from src.core.config import settings
from src.core.dependencies import get_model_repository, get_prediction_store
from src.core.errors import InvalidInputError, ModelUnavailableError, NotFoundError
from src.core.logging import logger, setup_logging, trace_id_var
from src.core.observability import (
    HTTP_REQUEST_DURATION_SECONDS,
    HTTP_REQUESTS_TOTAL,
    extract_or_generate_trace_id,
    record_recent_event,
    tracer,
)
from src.infra.abstractions.model_repository import ModelRepository
from src.infra.abstractions.prediction_store import PredictionStore

setup_logging()

app = FastAPI(
    title=settings.app_name,
    version=settings.model_version,
    description="Express Delivery Eligibility Prediction REST API",
)


@app.middleware("http")
async def observability_middleware(request: Request, call_next):
    """Propagate trace_id, record OpenTelemetry spans, Prometheus metrics, and access logs."""
    trace_id = extract_or_generate_trace_id(request.headers)
    token = trace_id_var.set(trace_id)
    start = time.perf_counter()
    status_code = 500
    try:
        with tracer.start_as_current_span("http.request") as span:
            span.set_attribute("http.method", request.method)
            span.set_attribute("http.target", request.url.path)
            span.set_attribute("trace.id", trace_id)
            response = await call_next(request)
            status_code = response.status_code
            span.set_attribute("http.status_code", status_code)
            response.headers["X-Trace-Id"] = trace_id
            return response
    finally:
        duration_seconds = time.perf_counter() - start
        route = request.scope.get("route")
        route_path = getattr(route, "path", request.url.path)
        if route_path not in ("/metrics", "/v1/monitoring/summary", "/favicon.ico"):
            HTTP_REQUESTS_TOTAL.labels(
                method=request.method,
                path=route_path,
                status=str(status_code),
            ).inc()
            HTTP_REQUEST_DURATION_SECONDS.labels(
                method=request.method,
                path=route_path,
            ).observe(duration_seconds)
            duration_ms = duration_seconds * 1000
            logger.info(
                "event=http_request method=%s path=%s status=%d duration_ms=%.2f",
                request.method,
                route_path,
                status_code,
                duration_ms,
            )
            record_recent_event(
                source="api.http",
                event="http_request",
                message=(
                    f"method={request.method} path={route_path} "
                    f"status={status_code} duration_ms={duration_ms:.2f}"
                ),
            )
        trace_id_var.reset(token)


# Register custom exception handlers
app.add_exception_handler(RequestValidationError, validation_exception_handler)
app.add_exception_handler(NotFoundError, not_found_handler)
app.add_exception_handler(InvalidInputError, invalid_input_handler)
app.add_exception_handler(ModelUnavailableError, model_unavailable_handler)
app.add_exception_handler(Exception, global_exception_handler)

# Register API routers
app.include_router(health.router)
app.include_router(metrics.router)
app.include_router(orders.router)
app.include_router(predictions.router)
app.include_router(model.router)
app.include_router(streaming.router)


@app.get("/", include_in_schema=False)
async def root_redirect():
    """Redirect root URL to interactive Swagger UI documentation."""
    return RedirectResponse(url="/docs")


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    """Return 204 No Content so browser favicon probes never pollute 404 error metrics."""
    return Response(status_code=204)


@app.post("/predict", response_model=Prediction, tags=["predictions"])
def predict_root_alias(
    order: OrderFeatures,
    model_repo: ModelRepository = Depends(get_model_repository),
    pred_store: PredictionStore = Depends(get_prediction_store),
):
    """Root alias for POST /v1/predictions."""
    return predictions.create_prediction(
        order=order,
        model_repo=model_repo,
        pred_store=pred_store,
    )
