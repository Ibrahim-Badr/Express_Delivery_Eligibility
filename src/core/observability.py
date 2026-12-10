from __future__ import annotations

import json
import uuid
from collections import deque
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from opentelemetry import trace
from prometheus_client import Counter, Gauge, Histogram

from src.core.config import settings
from src.core.logging import trace_id_var
from src.infra.abstractions.model_repository import ModelRepository
from src.infra.abstractions.order_repository import OrderRepository

tracer = trace.get_tracer("express_delivery")

_PROBABILITY_BUCKETS = (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0)
_RECENT_EVENTS: deque[dict[str, str]] = deque(maxlen=40)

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
    buckets=_PROBABILITY_BUCKETS,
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


def record_recent_event(source: str, event: str, message: str) -> None:
    """Record a correlated semi-structured event in the bounded in-memory ring buffer."""
    _RECENT_EVENTS.appendleft(
        {
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
            "trace_id": trace_id_var.get("-"),
            "source": source,
            "event": event,
            "message": message,
        }
    )


def record_prediction_metrics(
    decision: str,
    probability: float,
    latency_seconds: float,
    order_id: str = "",
) -> None:
    """Record online ML prediction telemetry into Prometheus collectors and event buffer."""
    ML_PREDICTIONS_TOTAL.labels(decision=decision).inc()
    ML_PREDICTION_LATENCY_SECONDS.observe(max(latency_seconds, 0.0))
    ML_PREDICTION_PROBABILITY.observe(min(max(probability, 0.0), 1.0))
    if order_id:
        record_recent_event(
            source="ml.predict",
            event="prediction_computed",
            message=(
                f"order_id={order_id} decision={decision} "
                f"probability={probability:.4f} latency_ms={latency_seconds * 1000:.2f}"
            ),
        )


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


def _collect_http_summary() -> dict[str, Any]:
    routes: list[dict[str, Any]] = []
    total_requests = 0
    error_requests = 0

    for metric in HTTP_REQUESTS_TOTAL.collect():
        for sample in metric.samples:
            if not sample.name.endswith("_total"):
                continue
            count = int(sample.value)
            status = sample.labels.get("status", "200")
            total_requests += count
            if status.startswith(("4", "5")):
                error_requests += count
            routes.append(
                {
                    "method": sample.labels.get("method", "GET"),
                    "path": sample.labels.get("path", "/"),
                    "status": status,
                    "count": count,
                }
            )

    routes.sort(key=lambda item: item["count"], reverse=True)
    error_rate_pct = round((error_requests / total_requests) * 100, 2) if total_requests else 0.0
    return {
        "total_requests": total_requests,
        "error_requests": error_requests,
        "error_rate_pct": error_rate_pct,
        "routes": routes,
    }


def _collect_avg_latency_ms() -> float:
    lat_sum = 0.0
    lat_count = 0.0
    for metric in ML_PREDICTION_LATENCY_SECONDS.collect():
        for sample in metric.samples:
            if sample.name.endswith("_sum"):
                lat_sum = float(sample.value)
            elif sample.name.endswith("_count"):
                lat_count = float(sample.value)
    return round((lat_sum / lat_count) * 1000, 2) if lat_count > 0 else 0.0


def _collect_probability_buckets() -> list[dict[str, Any]]:
    cumulative: dict[str, int] = {}
    for metric in ML_PREDICTION_PROBABILITY.collect():
        for sample in metric.samples:
            if sample.name.endswith("_bucket"):
                le_val = sample.labels.get("le")
                if le_val is not None:
                    cumulative[le_val] = int(sample.value)

    probability_buckets: list[dict[str, Any]] = []
    prev_cum = 0
    for upper in _PROBABILITY_BUCKETS:
        curr_cum = cumulative.get(str(upper), prev_cum)
        probability_buckets.append(
            {"label": f"≤{upper:.1f}", "count": max(0, curr_cum - prev_cum)}
        )
        prev_cum = curr_cum
    return probability_buckets


def _collect_ml_summary() -> dict[str, Any]:
    oui_count = 0
    non_count = 0
    for metric in ML_PREDICTIONS_TOTAL.collect():
        for sample in metric.samples:
            if not sample.name.endswith("_total"):
                continue
            decision = sample.labels.get("decision")
            if decision == "oui":
                oui_count = int(sample.value)
            elif decision == "non":
                non_count = int(sample.value)

    total_predictions = oui_count + non_count
    oui_rate_pct = round((oui_count / total_predictions) * 100, 1) if total_predictions else 0.0
    return {
        "total_predictions": total_predictions,
        "oui_count": oui_count,
        "non_count": non_count,
        "oui_rate_pct": oui_rate_pct,
        "avg_latency_ms": _collect_avg_latency_ms(),
        "probability_buckets": _collect_probability_buckets(),
    }


def _collect_retraining_summary(order_repo: OrderRepository) -> dict[str, Any]:
    try:
        total_orders = order_repo.count()
    except Exception:
        total_orders = 0

    last_trained = 0
    state_file = Path(settings.artifacts_dir) / "retraining_state.json"
    if state_file.exists():
        try:
            payload = json.loads(state_file.read_text(encoding="utf-8"))
            last_trained = int(payload.get("last_trained_order_count", 0))
        except (OSError, ValueError, TypeError):
            last_trained = 0

    threshold = max(
        settings.retrain_min_new_orders,
        int(last_trained * settings.retrain_growth_ratio),
    )
    new_orders = max(0, total_orders - last_trained) if last_trained > 0 else total_orders
    progress_pct = round(min(100.0, (new_orders / threshold) * 100), 1) if threshold > 0 else 0.0

    return {
        "total_orders": total_orders,
        "last_trained_order_count": last_trained,
        "new_orders_since_train": new_orders,
        "next_threshold": threshold,
        "progress_pct": progress_pct,
        "min_roc_auc": settings.retrain_min_roc_auc,
        "min_f1_score": settings.retrain_min_f1_score,
    }


def get_monitoring_summary(
    model_repo: ModelRepository,
    order_repo: OrderRepository,
) -> dict[str, Any]:
    """Return a structured JSON snapshot of HTTP, ML, model, and retraining telemetry."""
    sync_model_metrics(model_repo)
    model_available = model_repo.is_available()
    model_card: dict[str, Any] | None = None
    if model_available:
        try:
            model_card = model_repo.load_model_card()
        except OSError:
            model_card = None

    return {
        "http": _collect_http_summary(),
        "ml": _collect_ml_summary(),
        "model": {
            "available": model_available,
            "card": model_card,
        },
        "retraining": _collect_retraining_summary(order_repo),
        "recent_events": list(_RECENT_EVENTS)[:20],
    }
