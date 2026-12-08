from __future__ import annotations

import uuid
from collections.abc import Mapping

from opentelemetry import trace
from prometheus_client import Counter, Gauge, Histogram

from src.infra.abstractions.model_repository import ModelRepository

tracer = trace.get_tracer("express_delivery")

HTTP_REQUESTS_TOTAL = Counter(
    "http_requests_total",
    "Total HTTP requests handled by the Express Delivery API.",
    ["method", "path", "status"],
)

HTTP_REQUEST_DURATION_SECONDS = Histogram(
    "http_request_duration_seconds",
    "HTTP request duration in seconds.",
    ["method", "path"],
)

ML_PREDICTIONS_TOTAL = Counter(
    "ml_predictions_total",
    "Total ML eligibility predictions grouped by decision.",
    ["decision"],
)

ML_PREDICTION_LATENCY_SECONDS = Histogram(
    "ml_prediction_latency_seconds",
    "ML pipeline inference duration in seconds.",
)

ML_PREDICTION_PROBABILITY = Histogram(
    "ml_prediction_probability",
    "Distribution of predicted express delivery probabilities.",
    buckets=(0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0),
)

ML_MODEL_AVAILABLE = Gauge(
    "ml_model_available",
    "Whether the ML model artifact is available (1=yes, 0=no).",
)

ML_MODEL_ROC_AUC = Gauge(
    "ml_model_roc_auc",
    "ROC-AUC score of the currently loaded model card.",
)

ML_MODEL_F1_SCORE = Gauge(
    "ml_model_f1_score",
    "F1 score of the currently loaded model card.",
)


def extract_or_generate_trace_id(headers: Mapping[str, str]) -> str:
    """Extract trace ID from W3C traceparent, X-Trace-Id, or X-Request-ID."""
    normalized = {key.lower(): value.strip() for key, value in headers.items()}

    traceparent = normalized.get("traceparent", "")
    if traceparent:
        parts = traceparent.split("-")
        if len(parts) >= 2 and len(parts[1]) >= 16:
            return parts[1][:32]

    for header_name in ("x-trace-id", "x-request-id"):
        candidate = normalized.get(header_name, "")
        if candidate:
            return candidate[:64]

    return uuid.uuid4().hex[:16]


def record_prediction_metrics(
    decision: str,
    probability: float,
    latency_seconds: float,
) -> None:
    """Record online ML prediction telemetry into Prometheus collectors."""
    ML_PREDICTIONS_TOTAL.labels(decision=decision).inc()
    ML_PREDICTION_LATENCY_SECONDS.observe(max(latency_seconds, 0.0))
    ML_PREDICTION_PROBABILITY.observe(min(max(probability, 0.0), 1.0))


def sync_model_metrics(model_repo: ModelRepository) -> None:
    """Refresh active model availability and quality gauges from ModelRepository."""
    if not model_repo.is_available():
        ML_MODEL_AVAILABLE.set(0)
        return

    ML_MODEL_AVAILABLE.set(1)
    try:
        card = model_repo.load_model_card()
    except OSError:
        return

    metrics = card.get("metrics", {})
    if isinstance(metrics, dict):
        if "roc_auc" in metrics:
            ML_MODEL_ROC_AUC.set(float(metrics["roc_auc"]))
        if "f1_score" in metrics:
            ML_MODEL_F1_SCORE.set(float(metrics["f1_score"]))
