import logging
from typing import Any, Dict

from fastapi.testclient import TestClient

from src.api.routers import streaming
from src.core.dependencies import (
    get_message_broker,
    get_model_repository,
    get_order_repository,
    get_prediction_store,
)
from src.core.logging import TraceIdFilter, trace_id_var
from src.infra.local.memory_broker import MemoryOrderBroker
from src.infra.local.memory_order_store import MemoryOrderStore
from src.infra.local.memory_prediction_store import MemoryPredictionStore
from src.main import app
from tests.conftest import FakeModelRepository


def _create_client(model_available: bool = True) -> TestClient:
    streaming._RECENT_DELIVERIES.clear()
    model_repo = FakeModelRepository(available=model_available)
    order_store = MemoryOrderStore()
    pred_store = MemoryPredictionStore()
    broker = MemoryOrderBroker()
    app.dependency_overrides[get_model_repository] = lambda: model_repo
    app.dependency_overrides[get_order_repository] = lambda: order_store
    app.dependency_overrides[get_prediction_store] = lambda: pred_store
    app.dependency_overrides[get_message_broker] = lambda: broker
    return TestClient(app)


def test_health_and_readiness_ok():
    client = _create_client(model_available=True)
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"

    ready = client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json()["status"] == "ready"

    fav = client.get("/favicon.ico")
    assert fav.status_code == 204
    app.dependency_overrides.clear()


def test_readiness_and_prediction_return_503_when_model_unavailable(
    sample_order_dict: Dict[str, Any],
):
    client = _create_client(model_available=False)
    ready = client.get("/health/ready")
    assert ready.status_code == 503
    assert ready.json()["status"] == "not_ready"

    pred = client.post("/v1/predictions", json=sample_order_dict)
    assert pred.status_code == 503
    app.dependency_overrides.clear()


def test_predictions_v1_and_root_predict_alias(sample_order_dict: Dict[str, Any]):
    client = _create_client(model_available=True)

    # POST /v1/predictions
    res = client.post("/v1/predictions", json=sample_order_dict)
    assert res.status_code == 200
    data = res.json()
    assert data["express_eligible"] is True
    assert data["decision"] == "oui"
    order_id = data["order_id"]

    # GET /v1/predictions/{order_id}
    hist = client.get(f"/v1/predictions/{order_id}")
    assert hist.status_code == 200
    assert hist.json()["order_id"] == order_id

    # POST /predict alias
    alias_res = client.post("/predict", json=sample_order_dict)
    assert alias_res.status_code == 200
    assert alias_res.json()["decision"] == "oui"

    # Batch predictions
    batch_res = client.post("/v1/predictions/batch", json={"orders": [sample_order_dict]})
    assert batch_res.status_code == 200
    assert batch_res.json()["count"] == 1
    app.dependency_overrides.clear()


def test_orders_and_model_card_endpoints(sample_order_dict: Dict[str, Any]):
    client = _create_client(model_available=True)

    order_res = client.post("/v1/orders", json=sample_order_dict)
    assert order_res.status_code == 202
    order_id = order_res.json()["order_id"]

    get_order = client.get(f"/v1/orders/{order_id}")
    assert get_order.status_code == 200
    assert get_order.json()["distance_km"] == sample_order_dict["distance_km"]

    model_res = client.get("/v1/model")
    assert model_res.status_code == 200
    assert model_res.json()["model_type"] == "LogisticRegression"
    app.dependency_overrides.clear()


def test_invalid_payload_returns_422(sample_order_dict: Dict[str, Any]):
    client = _create_client(model_available=True)
    bad_payload = dict(sample_order_dict)
    bad_payload["carrier_capacity"] = 2.5  # Must be <= 1.0

    res = client.post("/v1/predictions", json=bad_payload)
    assert res.status_code == 422
    app.dependency_overrides.clear()


def test_streaming_dashboard_and_broker_endpoints(sample_order_dict: Dict[str, Any]):
    client = _create_client(model_available=True)

    dash = client.get("/dashboard")
    assert dash.status_code == 200
    assert "Logistics Operator Dashboard" in dash.text
    assert "Predict Tester" in dash.text
    assert "Monitoring &amp; ML Drift" in dash.text
    assert "Model Card &amp; Retraining" in dash.text

    sim = client.post("/v1/stream/simulate", json=sample_order_dict)
    assert sim.status_code == 200
    sim_data = sim.json()
    assert sim_data["decision"] == "oui"

    recent = client.get("/v1/stream/deliveries/recent")
    assert recent.status_code == 200
    body = recent.json()
    assert body["summary"]["total"] == 1
    assert body["summary"]["express_count"] == 1

    # Publish raw ERP message directly to broker and stream 1 SSE event
    broker = app.dependency_overrides[get_message_broker]()
    broker.publish_order({"order_id": "ERP-SSE-01", **sample_order_dict})
    sse = client.get("/v1/stream/deliveries?max_events=1&poll_interval=0.01")
    assert sse.status_code == 200
    assert "ERP-SSE-01" in sse.text
    app.dependency_overrides.clear()


def test_metrics_endpoint_exposes_prometheus_format_and_ml_metrics(
    sample_order_dict: Dict[str, Any],
):
    client = _create_client(model_available=True)

    pred_res = client.post("/v1/predictions", json=sample_order_dict)
    assert pred_res.status_code == 200
    assert "x-trace-id" in pred_res.headers

    metrics_res = client.get("/metrics")
    assert metrics_res.status_code == 200
    assert metrics_res.headers["content-type"].startswith("text/plain")
    body = metrics_res.text
    assert "http_requests_total" in body
    assert "http_request_duration_seconds" in body
    assert "ml_predictions_total" in body
    assert "ml_prediction_latency_seconds" in body
    assert "ml_prediction_probability" in body
    assert "ml_model_available 1.0" in body
    assert "ml_model_roc_auc" in body
    app.dependency_overrides.clear()


def test_trace_id_propagation_and_logging_filter():
    client = _create_client(model_available=True)

    custom_res = client.get("/health", headers={"X-Trace-Id": "trace-custom-1234"})
    assert custom_res.status_code == 200
    assert custom_res.headers["x-trace-id"] == "trace-custom-1234"

    w3c_header = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
    w3c_res = client.get("/health", headers={"traceparent": w3c_header})
    assert w3c_res.status_code == 200
    assert w3c_res.headers["x-trace-id"] == "4bf92f3577b34da6a3ce929d0e0e4736"

    token = trace_id_var.set("unit-trace-42")
    try:
        record = logging.LogRecord("test", logging.INFO, __file__, 1, "hello", (), None)
        assert TraceIdFilter().filter(record) is True
        assert getattr(record, "trace_id", None) == "unit-trace-42"
    finally:
        trace_id_var.reset(token)

    app.dependency_overrides.clear()


def test_monitoring_summary_endpoint_returns_http_ml_and_retraining_stats(
    sample_order_dict: Dict[str, Any],
):
    client = _create_client(model_available=True)

    pred_res = client.post(
        "/v1/predictions",
        json=sample_order_dict,
        headers={"X-Trace-Id": "summary-trace-01"},
    )
    assert pred_res.status_code == 200

    res = client.get("/v1/monitoring/summary")
    assert res.status_code == 200
    body = res.json()

    assert body["http"]["total_requests"] >= 1
    assert body["ml"]["total_predictions"] >= 1
    assert len(body["ml"]["probability_buckets"]) == 10
    assert body["model"]["available"] is True
    assert body["model"]["card"]["metrics"]["roc_auc"] == 0.95
    assert body["retraining"]["min_f1_score"] == 0.70
    assert any(ev["trace_id"] == "summary-trace-01" for ev in body["recent_events"])
    app.dependency_overrides.clear()


def test_global_exception_handler_logs_traceback_and_returns_500(caplog):
    def _broken_repo():
        raise RuntimeError("boom-db-failure")

    app.dependency_overrides[get_model_repository] = _broken_repo
    client = TestClient(app, raise_server_exceptions=False)
    try:
        with caplog.at_level(logging.ERROR, logger="src.api.error_handlers"):
            res = client.get("/v1/model", headers={"X-Trace-Id": "err-trace-500"})
        assert res.status_code == 500
        assert res.json()["error"] == "internal_error"
        assert any("event=unhandled_exception" in rec.message for rec in caplog.records)
    finally:
        app.dependency_overrides.clear()
