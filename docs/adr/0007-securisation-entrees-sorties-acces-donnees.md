# ADR 0007: Securing Inputs, Outputs, and Data Access

## Context
The Express Delivery Eligibility service exposes a public REST API (`FastAPI`), ingests live order streams from an enterprise ERP (`PostgreSQL` + `RabbitMQ`), trains models via `Apache Airflow`, and serves real-time predictions. We must ensure that untrusted HTTP payloads, model responses, credentials, container runtimes, and operational order records are systematically protected against injection, data leakage, privilege escalation, and compliance violations (RGPD).

## Decision
We enforce a defense-in-depth security posture across four boundaries:

1. **Strict Input Validation**:
   * All incoming HTTP payloads are validated at the API boundary using **Pydantic v2** schemas (`src/api/schemas/`) configured with `extra="forbid"`, strict numeric bounds (e.g., `hour` in `[0, 23]`, `carrier_capacity` in `[0.0, 1.0]`, non-negative `distance_km` and `weight_kg`), and strict `Literal` enumerations (`weather`, `delivery_zone`, `customer_type`).
   * Malformed or unexpected fields are rejected immediately with `HTTP 422 Unprocessable Entity` before reaching the ML pipeline or database layer.
   * Database access uses **SQLAlchemy ORM** parameterized queries (`PostgresOrderRepository`, `PostgresPredictionStore`), preventing SQL injection.

2. **Controlled Outputs & Error Hygiene**:
   * Every endpoint declares an explicit Pydantic `response_model` (`Prediction`, `OrderFeatures`, `ModelCard`, `OrderAccepted`, `HealthStatus`, `ReadinessStatus`), preventing unintended exposure of internal database columns or raw dicts.
   * Global exception handlers (`src/api/error_handlers.py`) return standardized JSON `Error` responses (`404`, `422`, `503`, `500`) without exposing Python stack traces or internal file paths to clients.

3. **Data Access, Secrets & RGPD Minimization**:
   * **Zero Secrets in Git**: `.env` and environment override files are excluded via `.gitignore`; only `.env.example` with non-sensitive placeholders is committed. Cloud production secrets (`DATABASE_URL`, broker credentials) are managed in **Azure Key Vault** and injected at runtime via environment variables.
   * **Data Minimization (RGPD)**: The `orders` and `predictions` tables store strictly operational logistics features (`distance_km`, `weight_kg`, `delivery_zone`, `customer_type` segment) and technical identifiers (`order_id`), containing zero Personal Identifiable Information (no customer names, emails, phone numbers, or street addresses).
   * **Network & Volume Least Privilege**: In `docker-compose.prod.yml`, PostgreSQL (`db`) is isolated on the internal Docker network with no host port published; operational UIs (`airflow` `:8080`, `rabbitmq` `:15672`) are bound strictly to `127.0.0.1`; the shared model artifact volume is mounted **read-only (`:ro`)** on the serving `api` container.

4. **Container & Supply-Chain Hardening**:
   * Multi-stage Docker builds (`python:3.11-slim`) strip compilers (`gcc`, `libpq-dev`) and apply OS security upgrades (`apt-get upgrade`).
   * Every custom container runs as a dedicated unprivileged **non-root user** (`appuser` UID `10001`, `erpuser` UID `10002`, `airflow` with shared group `10001`) with `no-new-privileges:true`.
   * Every release image is scanned for `CRITICAL` and `HIGH` OS and Python CVEs via **Aqua Security Trivy** in `.github/workflows/release-docker.yml` before publishing to `ghcr.io`.

## Consequences
* **Positive**:
  * Invalid inputs fail fast with clear `422` diagnostics and never corrupt database records or ML inference.
  * Reduced blast radius if the API container is compromised (non-root user, read-only model volume, no host DB exposure, zero PII in storage).
  * Automated CVE gating prevents vulnerable base images from reaching production.
* **Negative**:
  * Strict schema validation (`extra="forbid"`) requires explicit payload normalization (`normalize_order_payload()`) when bridging legacy ERP records to the API contract.

## Future Migration Triggers
Add OAuth2 / JWT bearer token authentication (e.g., Microsoft Entra ID / Azure API Management), TLS termination via reverse proxy/ingress, and per-client rate limiting when opening the API to external third-party consumers.
