# SRE OpenTelemetry & SLO Burn-Rate Alerting Lab

A $0 local SRE and platform engineering lab that follows an order request through two FastAPI services, measures gateway reliability in Prometheus, and uses distributed traces in Grafana Tempo to investigate failures and latency. Docker Compose runs the entire stack and Grafana provisions its dashboard and data sources automatically. The lab requires no cloud account or paid service.

The demo connects three steps in an incident workflow. Prometheus detects when HTTP 5xx responses threaten the availability objective. Grafana shows how availability, burn rate, and tail latency change during the incident. A Tempo trace shows which service handled each part of the request.

## Architecture

```mermaid
flowchart LR
    Client["Client"] -->|"GET /orders"| Gateway["gateway-api<br/>:8000"]
    Gateway -->|"GET /inventory/check<br/>W3C trace context"| Inventory["inventory-api<br/>:8001"]
    Gateway -->|"OTLP gRPC traces"| Collector["OpenTelemetry Collector<br/>:4317 gRPC · :4318 HTTP<br/>:8889 metrics"]
    Inventory -->|"OTLP gRPC traces"| Collector
    Collector -->|"Batched OTLP traces"| Tempo["Grafana Tempo<br/>:3200 HTTP · :4317 OTLP"]
    Prometheus["Prometheus<br/>:9090"] -->|"Scrape /metrics every 5s"| Gateway
    Prometheus -->|"Scrape /metrics every 5s"| Inventory
    Prometheus -->|"Scrape :8889 every 5s"| Collector
    Grafana["Grafana<br/>:3000"] -->|"Query metrics and alerts"| Prometheus
    Grafana -->|"Search and open traces"| Tempo
```

Both services expose `/healthz` and `/metrics`. FastAPI instrumentation creates server spans, and HTTPX instrumentation propagates the trace context when the gateway calls inventory. The Collector batches spans and forwards them to Tempo, which stores traces on local disk under `/tmp/tempo`. Prometheus scrapes application metrics directly and also scrapes the Collector's Prometheus exporter for metrics received over OTLP. The application request metrics used by the SLO come from the gateway's `/metrics` endpoint.

## SLI, SLO, and error budget

The gateway has a **99.9% request-based availability SLO over 30 days**, allowing up to **0.1% of requests** to return HTTP 5xx. The SLI aggregates instrumented gateway routes across methods and paths, including health checks. The service excludes the `/metrics` endpoint from request measurements.

The `http_requests_total` counter has `service`, `method`, `path`, and `status` labels. The `http_request_duration_seconds` histogram has `service`, `method`, and `path` labels. Prometheus evaluates the [SLO rules](observability/prometheus/slo-rules.yml) every five seconds for `service="gateway-api"`.

| Recording rule | Meaning |
| --- | --- |
| `sli:http_requests:rate5m` | Total gateway requests per second over five minutes. |
| `sli:http_errors:rate5m` | Gateway HTTP 5xx responses per second over five minutes. Falls back to zero when there is a request-rate series and no 5xx rate series. |
| `sli:availability:ratio_rate5m` | One minus the 5xx fraction. The calculation requires a positive request rate. |

**Burn rate** is the observed 5xx fraction divided by `0.001`, the fraction allowed by the SLO. A burn rate of `1x` matches the budgeted error rate. At `14.4x`, the gateway returns 5xx for 1.44% of requests.

| Alert | Severity | Fires when | Hold time |
| --- | --- | --- | --- |
| `GatewaySLOFastBurn` | Critical | Five-minute 5xx fraction exceeds 1.44% (`14.4x` burn). | 15 seconds |
| `GatewaySLOSlowBurn` | Warning | Five-minute 5xx fraction exceeds 0.6% (`6x` burn). | 30 seconds |
| `GatewayHighP95Latency` | Warning | Gateway p95 exceeds 0.5 seconds. Prometheus uses `histogram_quantile(0.95, ...)` on five-minute histogram bucket rates. | 15 seconds |

The lab demonstrates the fast/slow tiers of multi-window burn-rate alerting with short hold times. Both burn tiers currently use the same five-minute lookback. A production multi-window policy would pair distinct short and long lookbacks for each tier. The 30-day period defines the objective and budget, while the dashboard displays the five-minute SLI and burn rate.

## Quick start

1. Install Docker with the Compose v2 plugin, and use a shell with Bash and `curl`. On Windows, the scripts can run from Git Bash with Docker available on the path.
2. From the repository root, start the stack and check the containers.

   ```bash
   docker compose up -d --build
   docker compose ps
   ```

3. Send an order request. A healthy gateway passes through inventory's response.

   ```bash
   curl -fsS http://localhost:8000/orders
   ```

   ```json
   {"in_stock":true,"sku":"cloud-node-01"}
   ```

4. Open the local interfaces.

   | Interface | What to look for |
   | --- | --- |
   | [Prometheus Alerts](http://localhost:9090/alerts) | Pending and firing states for the `gateway-slo` rule group. |
   | [Grafana](http://localhost:3000) | The [SRE SLO & Error Budget Dashboard](http://localhost:3000/d/sre-slo-lab/sre-slo-and-error-budget-dashboard) shows Request Rate (RPS), Availability SLI (%), Error Budget Burn Rate, P95 Latency, and Active Alerts. |

   Grafana enables anonymous Admin access for this demo. Compose binds the published ports to the host's loopback interface.

## SLO burn simulation

```bash
./scripts/simulate_slo_burn.sh
```

The script waits for the gateway, Prometheus, and Grafana to respond, then verifies the order path. It sends healthy `GET /orders` requests, primes the 500 counter so Prometheus can observe the subsequent increase, and injects 30 requests to `/orders?fail=true` and 20 to `/orders?slow=true`. The failure path returns HTTP 500. The slow path adds 600 ms before calling inventory.

After about 25 seconds of evaluation time, the script queries Prometheus at `/api/v1/alerts` and prints `[PASS] GatewaySLOFastBurn is firing.` when it finds the critical alert in the firing state. Check Prometheus for the other rules and use the Grafana dashboard to see availability fall as burn rate and p95 rise. In Grafana **Explore**, select **Tempo**, search for a recent `gateway-api` trace, and open a successful `GET /orders` request to see the nested `inventory-api` span.

## Clean teardown

```bash
./scripts/teardown.sh
```

The script runs `docker compose down -v --remove-orphans`. This removes the stack containers, network, and volumes, including stored Prometheus and Grafana data. Tempo's local trace data goes away with its container.

## Tests and CI

With Python 3.12 available, run the same lint and gateway tests used by CI.

```bash
python -m pip install -r services/gateway/requirements.txt -r services/inventory/requirements.txt
ruff check services/
pytest services/gateway/test_main.py
```

The four tests cover gateway health, Prometheus metrics, a mocked inventory request that verifies propagation of the trace ID, and the simulated 500 response. [GitHub Actions](.github/workflows/ci.yml) runs on pushes and pull requests targeting `main` and also checks the Compose configuration, validates the Prometheus rules with `promtool`, and lints the scripts with ShellCheck.

## Verification screenshots

### 1. Gateway tests

Four gateway tests passed, including metrics and downstream trace propagation.

![Terminal output showing four passing gateway pytest tests](docs/screenshots/01-pytest-passed.png)

### 2. Stack startup and burn simulation

Compose started all six services, and the simulator confirmed that `GatewaySLOFastBurn` was firing.

![Docker Compose startup followed by a passing fast-burn check](docs/screenshots/02-stack-up-and-slo-burn-pass.png)

### 3. Prometheus alert state

Prometheus shows the critical fast-burn alert firing in the `gateway-slo` rule group.

![Prometheus Alerts page showing GatewaySLOFastBurn firing](docs/screenshots/03-prometheus-slo-alerts-firing.png)

### 4. Grafana SLO dashboard

Request rate, availability, burn rate, and p95 show the impact of the injected traffic.

![Grafana dashboard showing falling availability and rising burn rate and latency](docs/screenshots/04-grafana-slo-dashboard.png)

### 5. Tempo distributed trace

A single trace contains the gateway's `GET /orders` span and the downstream inventory check.

![Grafana Explore displaying a Tempo trace across the gateway and inventory services](docs/screenshots/05-tempo-distributed-trace.png)
