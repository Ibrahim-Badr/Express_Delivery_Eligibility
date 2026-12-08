# ADR 0011: Monitoring Solution — Machine Learning Performance

## Context
Unlike conventional REST services, a Machine Learning system can silently degrade even while returning `HTTP 200` — due to shifting order distributions (data drift), sudden skew in predicted express eligibility rates (prediction drift), or regressions introduced during continuous retraining. Because real-world delivery outcomes are delayed relative to inference time, we need observability covering both **offline retraining quality** and **online serving behavior**.

### Technical Comparison

| Dimension | Two-Tier: MLflow (Offline) + Prometheus ML Metrics (Online) | Evidently AI Only | Commercial MLOps (Arize / WhyLabs) |
| :--- | :--- | :--- | :--- |
| **Offline Quality Gating** | **Built-in**: MLflow tracks every run + `RetrainingOrchestrator` enforces quality floors & Champion vs. Challenger non-regression. | Report generation only (no experiment registry or model gate). | Full platform, external SaaS dependency. |
| **Online Serving Telemetry** | **Real-time**: Prometheus tracks prediction counts (`oui`/`non`), probability distribution, latency, and active model scores on every request. | Primarily batch/windowed DataFrame comparisons. | Real-time via cloud ingestion API. |
| **Cost & Complexity** | **$0**, reuses existing MLflow + Prometheus stack with zero new services. | Adds heavy HTML/scipy/pydantic dependencies. | Commercial SaaS cost and data egress. |

## Decision
We implement a **two-tier Machine Learning performance monitoring architecture** combining **MLflow** (offline retraining) and **Prometheus custom ML metrics** (online serving):

1. **Offline Quality & Retraining Governance (`src/ml/training.py`, `src/orchestration/retraining.py`)**:
   * Every training and Airflow retraining run logs `accuracy`, `precision`, `recall`, `f1_score`, and `roc_auc` alongside dataset size and hyperparameters to **MLflow** (`local_databases/mlflow.db`).
   * **Hard Quality Floors**: Candidate models are rejected if `roc_auc < 0.75` or `f1_score < 0.70` (calibrated to the observed ERP production baseline of `roc_auc ≈ 0.895`, `f1_score ≈ 0.747`).
   * **Same-Split Champion vs. Challenger Gate**: Candidates are evaluated on the exact same held-out test split as the active champion (with deterministic per-`order_id` labels) and promoted atomically (`os.replace`) only if they match or outperform the champion.

2. **Online Serving & Prediction Drift Telemetry (`src/core/observability.py`, `GET /metrics`)**:
   * `ml_predictions_total{decision="oui"|"non"}`: Tracks live eligibility ratio (`rate(ml_predictions_total{decision="oui"}[5m]) / rate(ml_predictions_total[5m])`) to detect class-balance shift / prediction drift.
   * `ml_prediction_probability`: Histogram (buckets `0.1` to `1.0`) monitoring model confidence distribution shifts.
   * `ml_prediction_latency_seconds`: Tracks inference SLA latency independently of network/HTTP overhead.
   * `ml_model_available`, `ml_model_roc_auc`, `ml_model_f1_score`: Live gauges refreshed from `model_card.json` whenever the API hot-reloads a newly promoted champion.

## Consequences
* **Positive**:
  * Zero additional infrastructure or commercial SaaS costs; unifies ML observability directly with operational metrics (ADR 0008).
  * Prevents silent model regressions during automated Airflow retraining while exposing real-time prediction drift signals on `/metrics`.
* **Negative**:
  * Online telemetry monitors prediction and confidence drift rather than statistical per-feature input drift (e.g., Population Stability Index or Kolmogorov-Smirnov tests) or delayed post-delivery ground-truth accuracy.

## Future Migration Triggers
Add a scheduled **Evidently AI** batch task inside the Apache Airflow DAG (`airflow/dags/retraining_dag.py`) to compute weekly feature-level drift reports (PSI / KS-test on `distance_km`, `weight_kg`, `carrier_capacity`, `weather`) against the training reference distribution and trigger retraining early when input drift exceeds threshold.
