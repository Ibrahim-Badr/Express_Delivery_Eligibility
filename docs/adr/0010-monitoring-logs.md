# ADR 0010: Monitoring Solution — Logs

## Context
The application runs across multiple containerized services (`api`, `erp-simulator`, `trainer`, `airflow`). Operators and developers need clear, consistent, searchable logs to diagnose HTTP errors, model reloads, retraining triggers, and RabbitMQ streaming events — both during local Docker debugging (`docker compose logs`) and when aggregated in cloud production.

### Technical Comparison

| Dimension | Semi-Structured Standard Stdout Logs | Full JSON Logging + ELK Stack | Unstructured `print()` Statements |
| :--- | :--- | :--- | :--- |
| **Human Readability** | **High**: Immediately readable in terminal and `docker compose logs`. | Harder to scan visually without `jq` or Kibana. | Readable but inconsistent. |
| **Machine Parseability** | **High**: Consistent delimited header + `key=value` (`logfmt`) fields easily parsed by Loki / Azure Log Analytics. | Native JSON indexing. | Poor (no reliable fields or severity levels). |
| **Infrastructure Cost** | **$0** (Python stdlib `logging`, zero extra packages or sidecars). | High RAM/CPU overhead for Elasticsearch + Logstash + Kibana. | $0, but unsuitable for production. |

## Decision
We adopt **semi-structured standard stdout logging** built on Python's standard `logging` library (`src/core/logging.py`), adhering to the 12-Factor App principle (containers write logs to `stdout`, never to local log files):

1. **Unified Standard Format**:
   ```text
   %(asctime)s | %(levelname)s | %(name)s | trace_id=%(trace_id)s | %(message)s
   ```
2. **Automatic Trace Correlation**:
   * A custom `TraceIdFilter(logging.Filter)` attached to the root `StreamHandler` injects the active `trace_id` from `trace_id_var` (defaulting to `-` outside HTTP requests) into every log record.
3. **Consistent `key=value` Operational Fields**:
   * HTTP access logs emit: `event=http_request method=POST path=/v1/predictions status=200 duration_ms=4.12`.
   * Inference logs emit: `event=prediction_computed order_id=CMD-001 decision=oui probability=0.9123 latency_ms=2.45`.
4. **Log Hygiene & Aggregation**:
   * Log verbosity is controlled via `LOG_LEVEL` (`INFO` by default).
   * Sensitive values (database passwords, tokens, raw secrets) and PII are never logged.
   * In cloud production, Docker's stdout log driver forwards container logs to **Grafana Loki** or **Azure Log Analytics** for centralized search and alerting.

## Consequences
* **Positive**:
  * Zero additional Python dependencies and zero container bloat.
  * Equally ergonomic for local debugging (`docker compose logs -f api`) and automated log ingestion/parsing (`trace_id=...`, `event=...`, `decision=...`).
  * Unifies logs with OpenTelemetry traces (ADR 0009) via `trace_id`.
* **Negative**:
  * Complex nested payloads are less natural than pure JSON; if multi-line structured payloads become necessary later, swapping the `StreamHandler` formatter to a JSON formatter requires changing only `src/core/logging.py`.
