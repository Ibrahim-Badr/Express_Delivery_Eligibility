# ADR 0008: Monitoring Solution — Metrics

## Context
To guarantee production reliability and meet the observability contract defined in `openapi.yml` (`GET /metrics`, Session 7), the FastAPI service must expose real-time operational and Machine Learning metrics (request rate, error rate, latency distribution, and inference statistics) in a standard, scrapeable format without adding heavy infrastructure overhead or vendor lock-in.

### Technical Comparison

| Dimension | Prometheus (`prometheus-client`) + Grafana | Azure Monitor Metrics | Datadog APM |
| :--- | :--- | :--- | :--- |
| **OpenAPI Contract Fit** | **Native**: Directly implements `GET /metrics` in Prometheus `text/plain` exposition format. | Requires custom exporter or OpenTelemetry bridge. | Requires proprietary Datadog Agent sidecar. |
| **Runtime Footprint** | Pure Python (`prometheus-client`, zero transitive dependencies, 0-CVE impact). | Requires Azure SDK dependencies. | Commercial agent container (~300+ MB RAM). |
| **Portability** | Works identically on local Docker, Azure VM, AKS, or any Kubernetes cluster. | Tied to Azure cloud resources. | Commercial SaaS subscription. |
| **Cost (Student Budget)** | **$0** (open-source). | Free tier for basic metrics; paid custom metrics. | Paid beyond short trial. |

## Decision
We adopt **Prometheus** as the metrics standard, implemented directly in the FastAPI serving container via **`prometheus-client`** (`src/core/observability.py` and `src/api/routers/metrics.py`):

1. **Scrape Endpoint (`GET /metrics`)**: Exposes standard Prometheus `text/plain` (`version=0.0.4`) metrics directly from the `api` container, matching `openapi.yml`.
2. **HTTP RED Metrics** (recorded via FastAPI middleware using route templates to avoid high-cardinality label explosion):
   * `http_requests_total{method, path, status}` — request throughput and error rate (`4xx`/`5xx`).
   * `http_request_duration_seconds{method, path}` — HTTP latency histogram.
3. **ML Operational Metrics** (updated across synchronous `/v1/predictions`, asynchronous `/v1/orders`, and RabbitMQ `/v1/stream/*` scoring paths):
   * `ml_predictions_total{decision}` — live count of `oui` vs. `non` predictions.
   * `ml_prediction_latency_seconds` — model inference latency histogram.
   * `ml_prediction_probability` — predicted probability distribution histogram.
   * `ml_model_available`, `ml_model_roc_auc`, `ml_model_f1_score` — gauges synced from the active `ModelRepository`.
4. **Built-in Dashboard Summary (`GET /v1/monitoring/summary`)**: Aggregates live snapshots from the exact same in-process Prometheus collectors to power Tabs 3 and 4 of the unified 4-tab `/dashboard` Control Center with zero external Grafana overhead.
5. **Deployment Topology**: Only the `api` container exposes `GET /metrics` in `docker-compose.prod.yml` to keep the production stack lean; an external Prometheus server (or Azure Managed Prometheus + Grafana) scrapes `http://api:8000/metrics` on a 15-second interval.

## Consequences
* **Positive**:
  * Strict compliance with `openapi.yml` (`GET /metrics`) and industry-standard PromQL alerting/dashboards.
  * Zero transitive Python dependencies in `prometheus-client`, preserving fast builds and 0-CVE Trivy scans.
  * Clean separation between application instrumentation and external scraping infrastructure.
* **Negative**:
  * In-process counters reset when the `api` container restarts (handled naturally by Prometheus `rate()` / `increase()` functions across scrapes).
  * Multi-worker Uvicorn deployments require `PROMETHEUS_MULTIPROC_DIR` aggregation if scaled beyond a single worker process.
