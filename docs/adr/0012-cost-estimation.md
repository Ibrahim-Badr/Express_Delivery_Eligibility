# ADR 0012: Cloud Cost Estimation and FinOps Strategy

## Context
The Express Delivery Eligibility platform runs six cooperating services (`PostgreSQL`, `RabbitMQ`, `erp-simulator`, `trainer`, `api` with 4-tab `/dashboard` + `/metrics`, and `airflow` / `retrainer`) targeting **Microsoft Azure** (`francecentral` / EU region). Under our **Azure for Students** subscription, we have:
- **\$91.00 USD** in available credits (312 days remaining).
- **12-Month Free Services**: 750 hours/month of `Standard_B1s` / `Standard_B2ats_v2` / `Standard_B2pts_v2` Linux VM, 2 × `P6` (64 GiB) managed disks, and 750 hours/month of Azure Database for PostgreSQL Flexible Server (`Standard_B1ms`).

We must estimate monthly costs across Free Tier, Student Credit (full stack with Airflow), and Post-Free-Tier Production scales, and establish FinOps controls to prevent surprise billing.

---

## 1. Monthly Cost Estimation (Region: `francecentral`)

| Component | Scenario A: Free Tier (`retrain-daemon`) | Scenario B: Full Stack + Airflow (`B2s`) | Scenario C: Post-Free-Tier Production |
| :--- | :---: | :---: | :---: |
| **Compute (Linux VM)** | `Standard_B2ats_v2` (2 vCPU AMD, 1 GiB RAM + 4 GB swap) — **\$0.00** *(750h free)* | `Standard_B2s` (2 vCPU, 4 GiB RAM) — **~\$30.40 / mo** *(~\$0.042/hr)* | `Standard_B2ms` (2 vCPU, 8 GiB RAM) — **~\$60.70 / mo** |
| **Managed OS Disk** | 1 × `P6` (64 GiB SSD) — **\$0.00** *(2 × P6 free)* | 1 × `P6` (64 GiB SSD) — **\$0.00** *(Free Tier)* | 64 GiB Standard SSD — **~\$5.30 / mo** |
| **Database (PostgreSQL)** | Azure PostgreSQL Flexible `Standard_B1ms` (32 GiB) — **\$0.00** *(750h free)* | Azure PostgreSQL Flexible `Standard_B1ms` — **\$0.00** *(750h free)* | `Standard_B1ms` (paid) or `D2s_v3` — **\$15.00 – \$125.00 / mo** |
| **Public IP & Egress** | Dynamic/Standard IP (< 15 GB egress free) — **\$0.00 – \$3.65** | Static Public IP — **~\$3.65 / mo** | Static IP + Ingress — **~\$5.00 / mo** |
| **Container Registry & CI/CD** | `ghcr.io` + GitHub Actions (public repo) — **\$0.00** | `ghcr.io` + GitHub Actions — **\$0.00** | `ghcr.io` / ACR Basic — **\$0.00 – \$5.00 / mo** |
| **Secrets & Monitoring** | Azure Key Vault (< 10k ops) + built-in `/metrics` & `/dashboard` — **~\$0.03** | Azure Key Vault + built-in `/metrics` & `/dashboard` — **~\$0.03** | Key Vault + Azure Log Analytics / Grafana — **~\$20.00 / mo** |
| **Estimated Monthly Total** | **\$0.00 – \$3.68 / mo** | **~\$34.08 / mo** *(or **~\$5.85** for a 5-day demo)* | **~\$106 – \$221 / mo** |

### Why `Standard_B2ats_v2` (Free) vs. `Standard_B2s` (Airflow)
- `Standard_B2ats_v2` (AMD x64) matches our `linux/amd64` `ghcr.io` image natively (unlike `B2pts_v2` ARM64) and runs `api` + `erp-simulator` + `rabbitmq` + lightweight `src.cli retrain-daemon` (~600 MB RAM total) at **\$0.00 / month**.
- Running the full **Apache Airflow Web UI** (~1.3 GB RAM) alongside all other containers requires `Standard_B2s` (4 GiB RAM). Provisioned only during testing and oral defense (~5 days) and destroyed afterward, it consumes **< \$6 of our \$91 credit**.

---

## 2. Decision: FinOps Controls

1. **Free-Tier-First Default**: Default cloud deployment targets `Standard_B2ats_v2` + `P6` + Azure PostgreSQL `B1ms` + `ghcr.io` (avoiding paid Azure Container Registry and paid managed Grafana).
2. **Ephemeral Environments (IaC)**: Use Terraform (`terraform apply` / `terraform destroy`) plus Azure VM auto-shutdown schedules so non-production VMs are deallocated when idle (stopping compute charges completely).
3. **Zero Cloud Spend in Dev & CI**: Local development (`.venv` / SQLite / Docker Compose) and GitHub Actions CI (`ubuntu-latest` + `docker-compose.test.yml`) incur **\$0.00** in Azure costs.
4. **Budget Alerts**: Configure Azure Cost Management budget alerts at **\$15**, **\$40**, and **\$70** to protect the \$91 student credit.

---

## Consequences
* **Positive**:
  * Complete transparency between student free-tier operation (**\$0/mo**), full Airflow demo (**< \$6 / 5 days**), and real production scale-out (**~\$106–\$221/mo**).
  * Eliminates idle cloud waste through IaC teardown and free open-source observability (`/metrics` + built-in 4-tab `/dashboard`).
* **Negative**:
  * Running on the 1 GiB free-tier VM (`Standard_B2ats_v2`) requires swapping Apache Airflow for the lightweight `retrain-daemon` CLI unless upgraded to `Standard_B2s`.
