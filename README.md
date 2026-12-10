# Express Delivery Eligibility (`eligibilite-livraison-express`)

Production-ready Machine Learning application and REST API that predicts whether an e-commerce order is eligible for express delivery (`oui` / `non`) based on quantitative and categorical order features.

---

## 1. Architecture Overview

This project transforms an experimental Jupyter Notebook into a modular, maintainable application following **Clean Architecture** and **SOLID / DRY / YAGNI** principles:

- **Separation of Training & Serving**: Model training is executed as an independent execution process (`python -m src.cli train` or the **Apache Airflow** retraining DAG), never during `docker build` or inside an HTTP request. `FileModelRepository` publishes artifacts atomically via write-then-rename (`os.replace`), and the FastAPI server hot-reloads safely on `st_mtime` without blocking the async event loop.
- **Dependency Inversion (Ports & Adapters)**: High-level application logic (`api/`, `ml/`, `orchestration/`) depends solely on abstract contracts (`OrderRepository`, `ModelRepository`, `PredictionStore`, `OrderMessageBroker`) defined in `src/infra/abstractions/`. Concrete adapters (`PostgresOrderRepository`, `MemoryOrderStore`, `FileModelRepository`, `MemoryPredictionStore`, `PostgresPredictionStore`, `RabbitMQOrderBroker`, `MemoryOrderBroker`) are wired in `src/core/dependencies.py`.
- **Single Feature Contract & Deterministic ETL**: `FEATURE_COLUMNS` in `src/core/constants.py`, `normalize_order_payload()` and row-wise `carrier_capacity` normalization in `src/etl/cleaning.py`, SHA-256 per-`order_id` deterministic labeling, and `orders_to_dataframe()` in `src/etl/features.py` guarantee consistent schema, units, and labels across ERP ingestion, training, and inference.

```mermaid
flowchart LR
    ERP["ERP Simulator\n(erp/, non-root erpuser)"] -->|"11k history + live stream\npublic.orders"| PG[("PostgreSQL 17\n(db container)")]
    ERP -->|"Publish live batch\n(pika -> live_orders)"| RMQ[["RabbitMQ Broker\n(:5672 / UI :15672)"]]

    subgraph APP["Python Application & MLOps (src/ + airflow/)"]
        REPO["PostgresOrderRepository\n& ETL Cleaning / Imputation"]
        TRAIN["MLTrainer & Champion-Challenger\n(src/ml/ + src/orchestration/)"]
        AF["Apache Airflow DAG :8080\n(check_new_orders -> retrain / skip)"]
        API["FastAPI REST API & SSE :8000\n(Non-root appuser, /v1/* & /dashboard)"]
        REPO --> TRAIN
        AF -->|"Hybrid trigger\nmax(300, 5% growth)"| TRAIN
    end

    PG --> REPO
    RMQ -->|"Consume queue (pika)"| API
    TRAIN -->|"Log metrics & runs"| MLF[("MLflow Tracking\nmlflow.db")]
    TRAIN -->|"Promote winning model"| VOL[["Shared Volume /app/artifacts\n(.joblib + model_card.json)"]]
    VOL -->|"st_mtime hot-reload (:ro)"| API
    API -->|"Persist predictions"| PG
    API -->|"SSE real-time Express alerts"| UI["Logistics Operator UI\n(GET /dashboard)"]
```

---

## 2. Project Structure

```text
Express_Delivery_Eligibility/
├── .github/
│   ├── pull_request_template.md            # Standardized PR checklist (GitFlow, tests, docs)
│   └── workflows/                          # Automated CI/CD pipelines (GitHub Actions)
│       ├── ci.yml                          # Linting (Ruff + Pylint), Pytest & Docker Compose integration test
│       └── release-docker.yml              # Automated Docker build, Trivy CVE scan & push to GHCR on release
├── airflow/                                # Apache Airflow Orchestrator
│   ├── Dockerfile                          # Airflow 2.10.5 image with isolated ML app virtualenv
│   └── dags/
│       └── retraining_dag.py               # Scheduled DAG (check_new_orders -> retrain_and_promote / skip)
├── artifacts/                              # Generated model artifacts (created by train job)
│   ├── express_delivery_model.joblib       # Trained scikit-learn Pipeline (preprocessor + classifier)
│   ├── model_card.json                     # Full model metadata and evaluation metrics
│   ├── metrics.json                        # Accuracy, Precision, Recall, F1, ROC AUC
│   └── features.json                       # Ordered list of model features
├── data/                                   # Local dataset directory
│   └── raw_orders.csv                      # Synthetic orders dataset
├── erp/                                    # Self-contained ERP Simulator ("ERP Pro 2015")
│   ├── Dockerfile                          # Hardened container definition (non-root erpuser)
│   ├── requirements.txt                    # Simulator dependencies (psycopg[binary], pika)
│   ├── config.py                           # Simulator environment settings (defaults live date to today)
│   ├── erp_simulator.py                    # Main simulator entrypoint (historical + live stream)
│   ├── generator.py                        # Order generation with legacy 2015/2017 schema shifts
│   ├── simulator.py                        # Batching and orchestration logic (PostgreSQL + RabbitMQ)
│   └── storage.py                          # PostgreSQL writer and RabbitMQ pika publisher
├── local_databases/                        # Local SQLite runtime databases (ignored by Git)
│   ├── .gitkeep
│   ├── local.db                            # Local application state (orders & prediction records)
│   └── mlflow.db                           # Local MLflow experiment tracking & metrics database
├── docs/                                   # Collaboration, security, presentation & architectural documentation
│   ├── CONTRIBUTING.md                     # GitFlow workflow, coding standards & PR guidelines
│   ├── SECURITY.md                         # Security policy, vulnerability reporting, hardening & RGPD
│   ├── CODE_OF_CONDUCT.md                  # Contributor Covenant Code of Conduct
│   ├── presentation.html                   # Offline interactive French End-to-End presentation deck (9 slides)
│   ├── assets/                             # Custom white-background illustrations for presentation.html
│   └── adr/                                # Architecture Decision Records (13 ADRs)
│       ├── 0001-order-storage.md
│       ├── 0002-model-artifact-storage.md
│       ├── 0003-deployment-platform.md
│       ├── 0004-cloud-on-premise-or-local.md
│       ├── 0005-deployment-strategy.md
│       ├── 0006-database-choice.md
│       ├── 0007-securing-inputs-outputs-data-access.md
│       ├── 0008-monitoring-metrics.md
│       ├── 0009-monitoring-traces.md
│       ├── 0010-monitoring-logs.md
│       ├── 0011-monitoring-ml-performance.md
│       ├── 0012-cost-estimation.md
│       └── 0013-personal-data-rgpd-architecture.md
├── notebooks/
│   └── project_test_v1_final_final2.ipynb  # Original experimental notebook
├── src/
│   ├── __init__.py
│   ├── main.py                             # FastAPI application entrypoint & router registration
│   ├── cli.py                              # CLI entrypoint (train, serve, predict, retrain-should-run, retrain-daemon)
│   ├── domain/                             # Core business entities (framework-independent)
│   │   ├── __init__.py
│   │   └── entities.py                     # Immutable dataclasses: OrderEntity, PredictionEntity, ModelEntity
│   ├── core/                               # Configuration, Dependency Injection & Cross-cutting concerns
│   │   ├── __init__.py
│   │   ├── config.py                       # Pydantic Settings loaded from environment / .env
│   │   ├── constants.py                    # Single source of truth for FEATURE_COLUMNS
│   │   ├── dependencies.py                 # Composition root for FastAPI Depends()
│   │   ├── errors.py                       # Custom domain exceptions
│   │   ├── logging.py                      # Semi-structured stdout logging with trace_id filter
│   │   └── observability.py                # Prometheus HTTP/ML metrics & OpenTelemetry API tracer
│   ├── etl/                                # Data validation, cleaning & feature engineering
│   │   ├── __init__.py
│   │   ├── cleaning.py                     # validate_dataset(), clean_orders_data(), deterministic labels & row-wise scaling
│   │   └── features.py                     # orders_to_dataframe(), dataframe_to_training_entities() & ColumnTransformer
│   ├── ml/                                 # Machine Learning pipeline, training, evaluation & inference
│   │   ├── __init__.py
│   │   ├── data_generation.py              # Reproducible synthetic order generator
│   │   ├── pipeline.py                     # MLPipeline (Imputer + StandardScaler/OneHot + LogisticRegression)
│   │   ├── training.py                     # TrainTestSplitter, MLTrainer (with MLflow logging) & train()
│   │   ├── evaluation.py                   # Classification metrics computation
│   │   └── predictor.py                    # MLPredict service with configurable decision threshold
│   ├── orchestration/                      # MLOps Continuous Retraining Orchestrator
│   │   ├── __init__.py
│   │   └── retraining.py                   # RetrainingOrchestrator hybrid trigger & Champion-Challenger validation
│   ├── infra/                              # Infrastructure layer (Ports & Adapters)
│   │   ├── __init__.py
│   │   ├── abstractions/                   # Abstract interfaces (Ports)
│   │   │   ├── message_broker.py           # OrderMessageBroker ABC
│   │   │   ├── model_repository.py         # ModelRepository ABC
│   │   │   ├── order_repository.py         # OrderRepository ABC
│   │   │   └── prediction_store.py         # PredictionStore ABC
│   │   ├── local/                          # Local / In-memory implementations (Dev & Test adapters)
│   │   │   ├── file_model_repository.py    # Atomic write-then-rename joblib & JSON model repository
│   │   │   ├── memory_broker.py            # In-memory OrderMessageBroker for local dev & unit tests
│   │   │   ├── memory_order_store.py       # InMemoryOrderRepository / MemoryOrderStore
│   │   │   └── memory_prediction_store.py  # In-memory prediction store
│   │   ├── messaging/                      # Streaming broker implementations (Prod adapter)
│   │   │   └── rabbitmq_broker.py          # RabbitMQ OrderMessageBroker adapter using pika
│   │   └── database/                       # SQL database implementations (Prod adapter)
│   │       ├── database.py                 # SQLAlchemy engine & session factory
│   │       ├── postgres_order_repository.py# PostgreSQL OrderRepository adapter (ordered & incremental queries)
│   │       └── postgres_prediction_store.py# PostgreSQL / SQLAlchemy prediction store
│   └── api/                                # HTTP Presentation layer (FastAPI)
│       ├── __init__.py
│       ├── error_handlers.py               # Exception to HTTP status code mappings (404, 422, 503)
│       ├── static/
│       │   └── dashboard.html              # Unified 4-tab MLOps Control Center (offline HTML/CSS/JS)
│       ├── schemas/                        # Pydantic request/response schemas (OpenAPI contract)
│       │   └── __init__.py
│       └── routers/                        # Versioned non-blocking route handlers
│           ├── health.py                   # GET /health & GET /health/ready
│           ├── metrics.py                  # GET /metrics (Prometheus) & GET /v1/monitoring/summary
│           ├── model.py                    # GET /v1/model
│           ├── orders.py                   # POST /v1/orders & GET /v1/orders/{order_id}
│           ├── predictions.py              # POST /v1/predictions, /batch, GET /v1/predictions/{order_id}
│           └── streaming.py                # GET /dashboard, SSE /v1/stream/deliveries, /recent, /simulate
├── tests/                                  # Automated Pytest suite (37 tests)
│   ├── conftest.py                         # Shared fixtures, FakePipeline & FakeModelRepository
│   ├── etl/
│   │   └── test_cleaning.py                # Validation, mixed-unit scaling, deterministic labeling & feature contract
│   ├── ml/
│   │   └── test_ml.py                      # MLPredict thresholds, splitter & MLTrainer tests
│   ├── orchestration/
│   │   └── test_retraining.py              # Hybrid threshold, Champion-Challenger & persisted state tests
│   ├── infra/
│   │   └── test_repositories.py            # OrderRepository, atomic FileModelRepository, ERP dates & pika broker tests
│   └── api/
│       └── test_api.py                     # REST API, SSE streaming, dashboard & error handler tests
├── .dockerignore                           # Excludes non-production files from Docker build context
├── .env.example                            # Example environment variables template
├── Dockerfile                              # Hardened 2-stage production container image (non-root appuser)
├── docker-compose.test.yml                 # Automated containerized test environment (Postgres + ERP + Trainer + Pytest)
├── docker-compose.prod.yml                 # Production stack (Postgres + RabbitMQ + ERP + Trainer + FastAPI + Airflow)
├── LICENSE                                 # MIT License
├── openapi.yml                             # OpenAPI 3.1 specification contract
├── order.json                              # Sample order payload for CLI and HTTP testing
├── pyproject.toml                          # Package metadata, Pytest, Ruff & Pylint configuration
├── requirements.txt                        # Full development & CI dependencies
└── requirements-prod.txt                   # Lightweight production runtime dependencies
```

---

## 3. Quickstart & Usage

### Local Installation

```bash
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### CLI Commands

```bash
# 1. Train the model (automatically generates & cleans data if missing, logs to MLflow, writes artifacts/)
python -m src.cli train

# 2. Predict eligibility for a single order JSON file locally (without starting the HTTP server)
python -m src.cli predict --file order.json

# 3. Start the FastAPI server (default: http://127.0.0.1:8000)
python -m src.cli serve --host 127.0.0.1 --port 8000

# 4. (Optional) Explicitly regenerate the raw synthetic dataset
python -m src.cli generate-data --n-rows 6000 --random-state 42
```

---

## 4. REST API Endpoints

Once the server is running (`python -m src.cli serve`), interactive documentation is available at `http://127.0.0.1:8000/docs`.

| Method | Endpoint | Description | Status Codes |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | Liveness probe (process is alive) | `200` |
| `GET` | `/health/ready` | Readiness probe (checks if ML model is loaded) | `200`, `503` |
| `GET` | `/metrics` | Prometheus metrics scrape endpoint (HTTP RED + ML performance metrics) | `200` |
| `GET` | `/v1/monitoring/summary` | JSON telemetry snapshot (HTTP, ML drift histogram, model card, retraining) | `200` |
| `POST` | `/predict` | Predict single order eligibility (lite alias) | `200`, `422`, `503` |
| `POST` | `/v1/predictions` | Predict single order eligibility and persist result | `200`, `422`, `503` |
| `POST` | `/v1/predictions/batch` | Predict batch of orders (up to 1000) | `200`, `422`, `503` |
| `GET` | `/v1/predictions/{order_id}` | Retrieve a previously computed prediction | `200`, `404` |
| `POST` | `/v1/orders` | Submit an order for asynchronous processing | `202`, `422` |
| `GET` | `/v1/orders/{order_id}` | Retrieve stored order features | `200`, `404` |
| `GET` | `/v1/model` | Retrieve active model card metadata and metrics | `200`, `503` |
| `GET` | `/dashboard` | Unified 4-tab MLOps Control Center (Logistics Stream, Predict Tester, Monitoring, Model Card) | `200` |
| `GET` | `/v1/stream/deliveries` | Server-Sent Events (SSE) stream consuming live orders via RabbitMQ (`pika`) | `200`, `503` |
| `GET` | `/v1/stream/deliveries/recent` | Fetch recent scored live deliveries and daily KPI summary | `200`, `503` |
| `POST` | `/v1/stream/simulate` | Publish a live order event into RabbitMQ and score it immediately | `200`, `503` |

---

## 5. Running with Docker & PostgreSQL (Test & Prod Environments)

Following the project requirements, two dedicated Docker Compose environments are provided:

### A. Test Environment (`docker-compose.test.yml`)
The test environment runs against a lightweight, bounded test database (`port 5433:5432`) to validate ERP data ingestion, model training, and automated test execution inside containers:

```bash
# Start the test environment (Postgres -> bounded ERP simulator -> Trainer -> Pytest)
docker compose -f docker-compose.test.yml run --rm --build test-runner

# Teardown and reset test volumes
docker compose -f docker-compose.test.yml down -v
```

Services orchestrated:
1. **`db` (`postgres:17-alpine`)**: Test database `livraison_express` on port `5433`.
2. **`erp-simulator`**: Populates bounded historical orders (100 orders) and a small live stream.
3. **`trainer`**: Trains the model on the newly ingested PostgreSQL data and exports artifacts.
4. **`test-runner`**: Runs the complete `pytest` test suite against the live test database.

---

### B. Production Environment (`docker-compose.prod.yml`)
The production environment operates 24/7 with the full ERP live stream, model inference API, and continuous retraining orchestrator:

```bash
# Build and launch production stack in detached mode
docker compose -f docker-compose.prod.yml up -d --build

# View logs from all services (or specifically erp-simulator / airflow)
docker compose -f docker-compose.prod.yml logs -f erp-simulator
docker compose -f docker-compose.prod.yml logs -f airflow

# Stop production stack
docker compose -f docker-compose.prod.yml down
```

Services orchestrated:
1. **`db` (`postgres:17-alpine`)**: Stateful production ERP database isolated on the Docker internal network with persistent volume `prod_postgres_data`.
2. **`rabbitmq` (`rabbitmq:3.13-management-alpine`)**: AMQP streaming broker (`live_orders` durable queue) with Management UI on [http://127.0.0.1:15672](http://127.0.0.1:15672).
3. **`erp-simulator`**: Enterprise ERP simulator (`ERP Pro 2015`) continuously publishing batches of 5 orders every 5 seconds stamped with `date.today()` (configurable via `ADVANCE_DATE_PER_BATCH`) to PostgreSQL and RabbitMQ (`pika`).
4. **`trainer`**: Initial training batch job waiting for PostgreSQL historical seeding before building initial model artifacts.
5. **`api` (`FastAPI`)**: Stateless prediction API, SSE consumer (`pika`), and Logistics Operator Dashboard ([http://127.0.0.1:8000/dashboard](http://127.0.0.1:8000/dashboard)) running as non-root `appuser` on port `8000`.
6. **`airflow` (`Apache Airflow 2.10.5`)**: Scheduled DAG (`express_delivery_retraining`) monitoring PostgreSQL order growth via the dynamic hybrid trigger (`max(300, 5% * last_trained_count)`), running same-split Champion vs. Challenger validation before promoting artifacts. Web UI available at [http://127.0.0.1:8080](http://127.0.0.1:8080).

---

## 6. Complete Local Testing Guide (All Layers)

### Layer 1: Automated Unit & Contract Tests (Pytest)
Run all 37 automated unit, contract, and integration tests:
```bash
python -m pytest -v
```

Run specific test modules:
```bash
# Infrastructure, atomic model repository, ERP simulator dates & RabbitMQ pika broker contracts
python -m pytest tests/infra/test_repositories.py -v

# ETL pipeline, row-wise carrier_capacity scaling, deterministic labels & category harmonization
python -m pytest tests/etl/test_cleaning.py -v

# ML training, train/test stratified splitter, decision thresholds, and MLflow logging
python -m pytest tests/ml/test_ml.py -v

# Continuous retraining orchestrator, hybrid thresholds & Champion-Challenger validation
python -m pytest tests/orchestration/test_retraining.py -v

# FastAPI REST API endpoints, SSE streaming, dashboard & 422/503 exception handlers
python -m pytest tests/api/test_api.py -v
```

### Layer 2: Machine Learning Training (CLI)
Execute the complete data loading, ETL cleaning, model fitting, and artifact export pipeline:
```bash
python -m src.cli train
```
* **Inputs**: Historical order stream from `PostgresOrderRepository` (or local dataset generator fallback).
* **Outputs**: Production artifacts saved in `artifacts/` (`express_delivery_model.joblib`, `metrics.json`, `features.json`, `model_card.json`) and run metrics tracked in MLflow.

### Layer 3: Offline Model Prediction (CLI)
Evaluate eligibility directly from a JSON order payload without running the web server:
```bash
python -m src.cli predict --file order.json
```
Output:
```json
{
  "express_eligible": true,
  "decision": "oui",
  "probability": 0.9376,
  "model_version": "1.0.0",
  "prediction_timestamp": "...",
  "order_id": null,
  "latency_ms": null
}
```

### Layer 4: Running the Live FastAPI REST API Server
Start the local development server with auto-reload:
```bash
python -m uvicorn src.main:app --reload --port 8000
# Or via CLI helper:
python -m src.cli serve --host 127.0.0.1 --port 8000
```
* **Interactive OpenAPI Swagger UI**: [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)
* **ReDoc Documentation**: [http://127.0.0.1:8000/redoc](http://127.0.0.1:8000/redoc)

### Layer 5: Testing API Endpoints via PowerShell or cURL
In a second terminal, execute HTTP requests against the running service:

#### A. Health and Readiness Checks
```powershell
# Liveness probe (HTTP 200)
Invoke-RestMethod -Uri http://127.0.0.1:8000/health -Method GET

# Readiness probe (HTTP 200 when model is loaded, HTTP 503 if unavailable)
Invoke-RestMethod -Uri http://127.0.0.1:8000/health/ready -Method GET
```

#### B. Synchronous Model Inference (`/predict` & `/v1/predictions`)
```powershell
# Root alias prediction
Invoke-RestMethod -Uri http://127.0.0.1:8000/predict `
  -Method POST `
  -ContentType "application/json" `
  -InFile order.json

# Versioned prediction with storage persistence
Invoke-RestMethod -Uri http://127.0.0.1:8000/v1/predictions `
  -Method POST `
  -ContentType "application/json" `
  -InFile order.json
```

#### C. Asynchronous Order Submission (`/v1/orders`)
```powershell
# Post order for asynchronous background processing (HTTP 202 Accepted)
Invoke-RestMethod -Uri http://127.0.0.1:8000/v1/orders `
  -Method POST `
  -ContentType "application/json" `
  -InFile order.json
```

#### D. Model Card & Governance Metadata (`/v1/model`)
```powershell
# Retrieve active model card, performance metrics, and governance limitations
Invoke-RestMethod -Uri http://127.0.0.1:8000/v1/model -Method GET
```

#### E. Real-Time Streaming & Logistics Operator Dashboard (`/dashboard` & `/v1/stream/*`)
```powershell
# Publish and immediately score a simulated live order through RabbitMQ / broker
Invoke-RestMethod -Uri http://127.0.0.1:8000/v1/stream/simulate -Method POST

# Fetch recent scored live deliveries and daily preparation KPIs
Invoke-RestMethod -Uri http://127.0.0.1:8000/v1/stream/deliveries/recent -Method GET
```
Open [http://127.0.0.1:8000/dashboard](http://127.0.0.1:8000/dashboard) in a browser to access all 4 tabs (Live Logistics Stream, Predict Tester, Monitoring & ML Drift, Model Card & Retraining).

#### F. Observability, Traces & Prometheus Metrics (`/metrics` & `/v1/monitoring/summary`)
```powershell
# Trace propagation check (echoes X-Trace-Id header and logs correlated trace_id)
$resp = Invoke-WebRequest -UseBasicParsing -Uri http://127.0.0.1:8000/v1/predictions `
  -Method POST -ContentType "application/json" `
  -Headers @{ "X-Trace-Id" = "demo-trace-001" } -InFile order.json
$resp.Headers["X-Trace-Id"]

# Scrape raw Prometheus metrics (HTTP RED + ML performance & drift histogram)
((Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8000/metrics).Content -split "`n") |
  Select-String -Pattern "^(http_requests_total|ml_predictions_total|ml_model_)"

# Fetch JSON monitoring summary used by the 4-tab Control Center
Invoke-RestMethod -Uri http://127.0.0.1:8000/v1/monitoring/summary -Method GET
```

### Layer 6: MLflow Experiment Tracking Dashboard
To visualize model runs, ROC-AUC metrics, and hyperparameter comparisons in the browser:
```bash
# Note: Use 'python -m mlflow' to bypass Windows launcher path issues
python -m mlflow ui --backend-store-uri sqlite:///./local_databases/mlflow.db --port 5000
```
Open [http://127.0.0.1:5000](http://127.0.0.1:5000) to view experiment metrics and artifacts.

---

## 7. CI/CD Pipeline (GitFlow to GHCR)

Following MLOps separation of concerns, **CI/CD builds, lints, tests, scans, and publishes the stateless application container**, while model training executes solely at runtime against PostgreSQL.

```mermaid
flowchart LR
    DEV["feature/* -> develop\n& Pull Requests"] --> CI_Q["CI Job 1: quality-and-tests\n(Ruff + Pylint >= 8.0 + Pytest)"]
    CI_Q --> CI_D["CI Job 2: docker-integration\n(docker-compose.test.yml + Airflow build)"]
    CI_D --> REL["release/vX.Y.Z -> main\n& GitHub Release / Tag v*.*.*"]
    REL --> CD_B["CD: Multi-Stage Docker Build\n(python:3.11-slim, non-root appuser)"]
    CD_B --> TRIVY["CD: Trivy CVE Scan\n(CRITICAL / HIGH OS & Python libs)"]
    TRIVY --> GHCR["CD: Push Tagged Image\nghcr.io/OWNER/REPO"]
```

- **Continuous Integration ([`.github/workflows/ci.yml`](.github/workflows/ci.yml))**:
  1. `quality-and-tests`: Enforces formatting/imports (`python -m ruff check .`), static quality score >= 8.0 (`python -m pylint src/`), and automated unit/ETL/ML/API/orchestrator tests (`python -m pytest -v`).
  2. `docker-integration`: Validates both `docker-compose.test.yml` and `docker-compose.prod.yml`, boots the isolated test stack (`Postgres` $\rightarrow$ `ERP` $\rightarrow$ `Trainer` $\rightarrow$ `Pytest`), and verifies the `airflow` image builds cleanly.
- **Continuous Delivery ([`.github/workflows/release-docker.yml`](.github/workflows/release-docker.yml))**:
  - Triggered on published GitHub releases or semantic version tags (`v*.*.*`), authenticates with `GITHUB_TOKEN`, scans the built image with **Aqua Security Trivy**, and pushes versioned tags (`semver`, `sha-*`, `latest`) to **GitHub Container Registry (`ghcr.io`)**.

---

## 8. Architecture Decision Records (ADRs)

- [ADR 0001 - Order Storage (OrderRepository & Adapters)](docs/adr/0001-order-storage.md)
- [ADR 0002 - Model Artifact Storage (FileModelRepository & MLflow)](docs/adr/0002-model-artifact-storage.md)
- [ADR 0003 - Deployment Platform Choice (Docker & Azure IaaS/PaaS)](docs/adr/0003-deployment-platform.md)
- [ADR 0004 - Cloud, On-Premise, or Local Environment?](docs/adr/0004-cloud-on-premise-or-local.md)
- [ADR 0005 - Deployment Strategy & Environments (GitFlow, IaC & CI/CD)](docs/adr/0005-deployment-strategy.md)
- [ADR 0006 - Database Choice (PostgreSQL vs. MongoDB vs. Other)](docs/adr/0006-database-choice.md)
- [ADR 0007 - Securing Inputs, Outputs, and Data Access](docs/adr/0007-securing-inputs-outputs-data-access.md)
- [ADR 0008 - Monitoring Solution: Metrics (Prometheus)](docs/adr/0008-monitoring-metrics.md)
- [ADR 0009 - Monitoring Solution: Traces (OpenTelemetry)](docs/adr/0009-monitoring-traces.md)
- [ADR 0010 - Monitoring Solution: Logs (Semi-Structured Stdout)](docs/adr/0010-monitoring-logs.md)
- [ADR 0011 - Monitoring Solution: ML Performance (MLflow + Prometheus)](docs/adr/0011-monitoring-ml-performance.md)
- [ADR 0012 - Cloud Cost Estimation and FinOps Strategy](docs/adr/0012-cost-estimation.md)
- [ADR 0013 - Personal Data Identification & RGPD Architecture](docs/adr/0013-personal-data-rgpd-architecture.md)

---

## 9. Presentation Deck, Cloud FinOps & RGPD Highlights

- **Interactive End-to-End Presentation**: Open [`docs/presentation.html`](docs/presentation.html) directly in any browser (works 100% offline with keyboard navigation `←` / `→`, fullscreen `F`, and PDF export).
- **Cloud Cost & FinOps ([ADR 0012](docs/adr/0012-cost-estimation.md))**:
  - **Azure Free Tier Default (\$0/mo)**: `Standard_B2ats_v2` (2 vCPU AMD, 750h/mo free) + `P6` 64 GiB disk + Azure PostgreSQL `B1ms` (750h/mo free) + `ghcr.io` + built-in 4-tab `/dashboard`.
  - **Full Airflow Demo (~\$5.85 / 5 days)**: `Standard_B2s` (4 GiB RAM) covered easily by the **\$91** Azure for Students credit with `terraform destroy`, VM auto-shutdown, and \$15 / \$40 / \$70 budget alerts.
- **RGPD Privacy by Design ([ADR 0013](docs/adr/0013-personal-data-rgpd-architecture.md) & [`docs/SECURITY.md`](docs/SECURITY.md))**:
  - **Zero Direct PII** stored (rejected with `HTTP 422` by Pydantic `extra="forbid"`), `order_id` isolated as pseudonymized indirect PII (Art. 4(5)), EU residency (`francecentral`), and human-in-the-loop oversight in `/dashboard`.
