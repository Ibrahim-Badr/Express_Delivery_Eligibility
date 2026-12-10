# ADR 0013: Personal Data Identification and RGPD Architecture

## Context
The Express Delivery Eligibility service ingests e-commerce order streams from an enterprise ERP (`PostgreSQL` + `RabbitMQ`), trains Machine Learning models (`scikit-learn` + `MLflow` + `Apache Airflow`), and serves real-time predictions (`FastAPI` + `/dashboard`). Under the **GDPR / RGPD (Regulation EU 2016/679)**, we must identify all personal data (direct and indirect) handled by the platform and embed **Privacy by Design and by Default (Art. 25)** directly into the software and infrastructure architecture.

---

## 1. Personal Data Inventory

| Data Element | Layer / Storage | Category | RGPD Classification | Architectural Handling |
| :--- | :--- | :--- | :--- | :--- |
| Customer name, email, phone, street address, IP, payment details | **None** | Direct PII | **Not collected** | Strictly excluded; rejected with `HTTP 422` by Pydantic `extra="forbid"`. |
| `order_id` (`ERP-00000001`, `CMD-xxxxxx`) | `orders`, `predictions`, RabbitMQ, stdout logs | Technical business key | **Indirect / Pseudonymized PII (Art. 4(5))** | Cannot identify an individual inside this service alone, but linkable via the upstream ERP customer table; treated as pseudonymized personal data. |
| `distance_km`, `weight_kg`, `order_value_eur`, `preparation_time_min`, `carrier_capacity`, `stock_available`, `hour`, `day_of_week`, `weekend`, `weather`, `delivery_zone` | `orders`, ML pipeline, `/dashboard` | Operational logistics features | **Non-personal operational data** | Coarse categorical zones (`centre`, `banlieue`, `rurale`) only — no GPS coordinates or postal codes. |
| `customer_type` (`standard` / `premium`) | `orders`, ML pipeline | Coarse commercial tier | **Low-sensitivity attribute** | Binary segment only; no behavioral profile or customer history stored. |
| `express_eligible`, `decision`, `probability`, `latency_ms` | `predictions`, Prometheus `/metrics` | Model output & telemetry | **Operational output** | Aggregated counters/histograms in `/metrics` contain zero `order_id` or user labels. |
| `trace_id` (`X-Trace-Id` / `traceparent`) | HTTP headers, stdout logs, in-memory buffer | Observability ID | **Technical metadata** | Ephemeral correlation identifier; no user identity encoded. |

---

## 2. Decision: Architectural Safeguards (Privacy by Design)

1. **Data Minimization at the Boundary (RGPD Art. 5(1)(c))**:
   * **API Boundary**: `OrderFeatures` (`src/api/schemas/`) enforces `extra="forbid"`, immediately rejecting payloads containing unexpected PII fields (`email`, `name`, `address`) with `HTTP 422`.
   * **ETL Boundary**: `normalize_order_payload()` (`src/etl/cleaning.py`) projects incoming ERP records strictly to the 12 `FEATURE_COLUMNS` plus `order_id`, dropping any extra upstream columns before inference or storage.

2. **Pseudonymization & Separation of Concerns (RGPD Art. 4(5), Art. 32)**:
   * Customer identity tables remain strictly inside the upstream ERP system; our ML database (`livraison_express`) stores only the opaque `order_id` and operational logistics attributes.
   * Serialized model artifacts (`express_delivery_model.joblib`, `model_card.json`) contain only aggregate mathematical weights (`StandardScaler`, `OneHotEncoder`, `LogisticRegression` coefficients) and zero raw customer records.

3. **Storage Limitation & Volatile Buffers (RGPD Art. 5(1)(e))**:
   * In-memory streaming and observability buffers (`_RECENT_DELIVERIES` max 100 items, `_RECENT_EVENTS` max 40 items) are strictly bounded and non-persistent.
   * Prometheus `/metrics` stores only numeric counters, gauges, and histograms with zero `order_id` labels.
   * Container stdout logs exclude secrets and direct PII (`ADR-0010`) and follow bounded cloud retention (30–90 days in Loki / Azure Log Analytics).

4. **Data Residency, Access Control & Security (RGPD Art. 32 & Chapter V)**:
   * **EU Data Residency**: Cloud resources (Azure VM and Azure Database for PostgreSQL Flexible Server) are provisioned in EU regions (`francecentral` / `westeurope`) so data remains within the European Economic Area.
   * **Network & Runtime Isolation**: PostgreSQL is isolated on the internal Docker network with no public host port (`ADR-0007`); containers run as non-root users (`appuser`, `erpuser`, `airflow`); model artifacts are mounted `:ro` on `api`; cloud database traffic uses TLS (`sslmode=require`) and secrets live in Azure Key Vault.

5. **Data Subject Rights & Automated Decision Governance (RGPD Art. 15–22 & EU AI Act)**:
   * **Erasure / Anonymization (Art. 17)**: Because `order_id` is the sole indirect identifier, honoring a customer erasure request propagated from the upstream ERP requires only deleting or irreversibly hashing the matching `order_id` rows in `orders` and `predictions`.
   * **Human Oversight & Transparency (Art. 22)**: Express delivery eligibility is an operational logistics classification (non-high-risk under the EU AI Act) with human-in-the-loop operator control in `/dashboard` (`Mark Prepared`) and full model transparency exposed via `GET /v1/model` (`model_card.json`).

---

## Consequences
* **Positive**:
  * Minimal RGPD compliance surface: zero direct PII stored, zero risk of PII leakage in model weights, Prometheus metrics, or API responses.
  * Strict schema projection prevents future upstream ERP schema additions from silently leaking personal data into the ML pipeline.
* **Negative**:
  * Because `order_id` is retained to join orders with predictions (`GET /v1/predictions/{order_id}`), the database still requires EU residency, encrypted backups, and an erasure/anonymization workflow synchronized with the upstream ERP.

## Future Migration Triggers
Add a scheduled Apache Airflow retention task to anonymize `order_id` values older than 24 months in `orders` and `predictions`, and expose an authenticated internal `DELETE /v1/orders/{order_id}` erasure hook when integrating with a live enterprise ERP.
