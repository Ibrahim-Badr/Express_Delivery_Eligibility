# ADR 0009: Monitoring Solution — Traces

## Context
A prediction request or live delivery event traverses multiple internal boundaries (FastAPI HTTP middleware, Pydantic validation, PostgreSQL or RabbitMQ I/O, and scikit-learn inference). When latency spikes or errors occur, we need a **single, vendor-neutral tracing standard** to correlate operations across components and link traces directly to logs and Prometheus metrics — without bloating the container image with heavy vendor SDKs.

### Technical Comparison

| Dimension | OpenTelemetry (`opentelemetry-api`) | Jaeger / Zipkin Direct Clients | Proprietary APM (Datadog / New Relic) |
| :--- | :--- | :--- | :--- |
| **Standardization** | **CNCF Industry Standard** (W3C `traceparent` context propagation, vendor-neutral). | Legacy client libraries (deprecated in favor of OpenTelemetry). | Vendor-locked proprietary SDKs. |
| **Dependency Footprint** | Ultra-lightweight API package (`opentelemetry-api` only); SDK/exporters plug in at deploy time. | Requires backend-specific exporter dependencies. | Heavy proprietary agent + license. |
| **Log & Metric Correlation** | Native `trace_id` correlation into semi-structured logs and HTTP response headers. | Requires manual glue code. | Tightly coupled to vendor platform. |

## Decision
We standardize on **OpenTelemetry** as our single tracing tool, following Dependency Inversion by installing **`opentelemetry-api` only** in the application runtime (`requirements-prod.txt`):

1. **In-Process Span Instrumentation (`src/core/observability.py`)**:
   * Acquires a module tracer via `opentelemetry.trace.get_tracer("express_delivery")`.
   * Wraps incoming HTTP requests in an `http.request` span (recording `http.method`, `http.route`, `http.status_code`) and wraps inference calls in an `ml.predict` span (recording `ml.order_id`, `ml.decision`, `ml.probability`).
2. **Active Trace-ID Propagation (`X-Trace-Id` & W3C `traceparent`)**:
   * FastAPI HTTP middleware extracts an incoming trace ID from W3C `traceparent`, `X-Trace-Id`, or `X-Request-ID` (or generates a 16-hex trace ID), binds it to a Python `ContextVar` (`trace_id_var`), echoes it in the `X-Trace-Id` response header, and injects it into every semi-structured log line.
3. **Zero-Code Backend Activation**:
   * By default, `opentelemetry-api` runs with its built-in zero-overhead no-op tracer while active `trace_id` correlation works out of the box.
   * When deploying to Azure or a full observability stack, attaching `opentelemetry-sdk` + an OTLP exporter (`OTEL_EXPORTER_OTLP_ENDPOINT`) streams all instrumented spans to **Grafana Tempo**, **Jaeger**, or **Azure Monitor Application Insights** with **zero changes to application code**.

## Consequences
* **Positive**:
  * Single unified tracing standard with zero vendor lock-in.
  * Minimal runtime overhead and container footprint (avoids `protobuf`/exporter dependency bloat in lean deployments).
  * Every HTTP response and log line carries an active `trace_id` immediately, simplifying debugging across API calls and background tasks.
* **Negative**:
  * Without registering `opentelemetry-sdk` and an OTLP collector at deployment time, spans are not exported to an external trace UI (only `trace_id` correlation in headers and logs is active locally).
