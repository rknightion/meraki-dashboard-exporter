# Meraki Dashboard Exporter - Prometheus exporter for Cisco Meraki

[![Docs](https://img.shields.io/badge/docs-m7kni.io-003f40)](https://m7kni.io/meraki-dashboard-exporter/)
[![Release](https://img.shields.io/github/v/release/rknightion/meraki-dashboard-exporter)](https://github.com/rknightion/meraki-dashboard-exporter/releases)
[![CI](https://github.com/rknightion/meraki-dashboard-exporter/actions/workflows/ci.yml/badge.svg)](https://github.com/rknightion/meraki-dashboard-exporter/actions/workflows/ci.yml)
[![License](https://img.shields.io/github/license/rknightion/meraki-dashboard-exporter)](LICENSE)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/rknightion/meraki-dashboard-exporter/badge)](https://scorecard.dev/viewer/?uri=github.com/rknightion/meraki-dashboard-exporter)
[![FOSSA Status](https://app.fossa.com/api/projects/git%2Bgithub.com%2Frknightion%2Fmeraki-dashboard-exporter.svg?type=shield)](https://app.fossa.com/projects/git%2Bgithub.com%2Frknightion%2Fmeraki-dashboard-exporter?ref=badge_shield)

Prometheus exporter for the Cisco Meraki Dashboard API. Collects organisation, network health,
alert, and device metrics (MR, MS, MT, MX, MG, MV, plus opt-in Meraki Insight) behind an adaptive,
rate-limit-aware scheduler, serves canonical `/metrics` with built-in `/status` and `/cardinality`
UIs, and supports opt-in OpenTelemetry tracing, structured per-entity data logs, and OTLP metrics
export. Ships as a container image and OCI Helm chart with six Grafana dashboards and starter
alert rules (no PyPI package; Meraki Systems Manager is an explicit non-goal).

Read the full documentation at [m7kni.io/meraki-dashboard-exporter](https://m7kni.io/meraki-dashboard-exporter/),
compare design trade-offs in [Why this exporter](docs/comparison.md), and check per-device
verification status in the [Support matrix](docs/support-matrix.md).

To use Meraki MT sensor readings in Home Assistant dashboards and automations, see the
[Meraki MT Sensors integration for Home Assistant](https://github.com/rknightion/meraki-dashboard-ha).

> [!WARNING]
> I no longer have access to a Meraki network with anything other than MT, MR & MS devices. Changes affecting other device types (MX, MG, MV) are best-effort and driven from publicly available API documentation and SDK references rather than tested against live hardware.
> If you are willing to work with myself to boost support for other device types or add coverage please reach out! See the [Support Matrix](docs/support-matrix.md) for exactly what is collected per product line.

## Architecture

```mermaid
flowchart LR
  meraki["Cisco Meraki Dashboard API"] --> facade["Rate-limited API facade and adaptive scheduler"]
  facade --> inv["Shared inventory cache and NetworkFilter"]
  inv --> collectors["Collectors (Org, MR, MS, MT, MX, MG, MV, Health, Alerts)"]
  webhooks["Meraki alert webhooks (device-down)"] --> registry["Prometheus registry and metric expiration"]
  collectors --> registry
  registry --> scrape["/metrics, /health, /ready, /status, /cardinality"]
  registry -.->|"opt-in OTLP bridge"| otlp["OTLP metrics, traces and data logs"]
  scrape --> prom["Prometheus, Grafana Alloy and Grafana dashboards"]
  otlp -.-> otel["OpenTelemetry Collector or Grafana Cloud"]
```

## Quick start

Distribution is container image (`ghcr.io/rknightion/meraki-dashboard-exporter`) and OCI Helm
chart only - there is no `pip install` package. A read-only Meraki Dashboard API key is sufficient.

### Docker

```bash
docker run -d \
  -e MERAKI_EXPORTER_MERAKI__API_KEY=your_api_key_here \
  -p 9099:9099 \
  ghcr.io/rknightion/meraki-dashboard-exporter:latest
```

Metrics are served at `http://localhost:9099/metrics` and collector health at
`http://localhost:9099/status`.

### Docker Compose

1. Copy `.env.example` to `.env` and set your Meraki API key:
   ```bash
   cp .env.example .env
   # Edit .env and set: MERAKI_EXPORTER_MERAKI__API_KEY=your_api_key_here
   ```

2. Run with Docker Compose:
   ```bash
   docker compose up -d
   ```

3. Access metrics at `http://localhost:9099/metrics`.

### Helm (Kubernetes)

A Helm chart is published to the GHCR OCI registry alongside every release, from
[`charts/meraki-dashboard-exporter`](charts/meraki-dashboard-exporter):

```bash
helm install meraki-dashboard-exporter \
  oci://ghcr.io/rknightion/charts/meraki-dashboard-exporter \
  --version <exporter-version> \
  --set meraki.apiKey=your_api_key_here
```

Replace `<exporter-version>` with a [released version](https://github.com/rknightion/meraki-dashboard-exporter/releases)
(chart versions track exporter releases, e.g. `5.1.6`), or use an `existingSecret` instead of <!-- x-release-please-version -->
`meraki.apiKey` for production. See
[`values.yaml`](charts/meraki-dashboard-exporter/values.yaml) for all configurable settings and
[the chart's `AGENTS.md`](charts/meraki-dashboard-exporter/AGENTS.md) for implementation notes. An
edge chart tracking `main` is also published on every push, versioned `0.0.0-main.*`.

### Building from source

If you need to build the Docker image locally:

```bash
docker build -t meraki-dashboard-exporter .

docker run -d \
  -e MERAKI_EXPORTER_MERAKI__API_KEY=your_api_key_here \
  -p 9099:9099 \
  meraki-dashboard-exporter
```

> [!NOTE]
> A locally-built image reports its version as `0.0.0+dev` (and commit `unknown`)
> on `/status`, the web UI, and `meraki_exporter_build_info`. Real version/commit
> values are baked in only by CI-published images (via the `APP_VERSION` /
> `GIT_COMMIT` build-args); pass `--build-arg APP_VERSION=<v> --build-arg GIT_COMMIT=<sha>`
> to `docker build` if you want them on a local build.
>
> The bundled `docker-compose.yml` healthcheck polls `/health`, which includes a
> dead-man switch: it returns 503 (marking the container unhealthy) if no
> collector has completed a successful run within the staleness threshold, so a
> wedged exporter is restarted rather than left serving stale metrics.

## Capabilities

| Area | What it provides | Reference |
| --- | --- | --- |
| Device and org coverage | Live-verified MR, MS and MT metrics; spec-verified MX, MG, MV, Catalyst and opt-in Meraki Insight; org API usage, licences and alerts. Systems Manager (SM) is excluded by design. | [Support matrix](docs/support-matrix.md) |
| Adaptive rate-limit scheduling | Per-endpoint-group polling intervals solved from org size and API budget with AIMD feedback, bounded fan-out concurrency and shared `OrganizationInventory` caching. | [Scheduler architecture](docs/observability/scheduler.md) |
| Network filtering | Single-choke-point include/exclude scoping by network name glob, ID or tag, enforced across every collector. | [Network filter](#network-filter) |
| Lifecycle and cardinality | Automatic metric expiration for offline or removed devices, plus `/cardinality` HTML and `/api/metrics/cardinality` JSON views. | [HTTP endpoints](https://m7kni.io/meraki-dashboard-exporter/reference/endpoints/) |
| Self-observability | `/health` (dead-man switch), `/ready`, `/status` HTML dashboard, structured JSON/logfmt logs with trace correlation and per-endpoint latency metrics. | [Deployment and operations](docs/deployment-operations.md) |
| OpenTelemetry | Optional OTLP traces, structured per-entity data logs (avoiding unbounded Prometheus labels) and an opt-in OTLP metrics push bridge. | [OpenTelemetry](docs/observability/otel.md) |
| Alert webhooks | `POST /api/webhooks/meraki` receiver that fast-flips `meraki_device_up=0` on `stopped_reporting` ahead of the next poll. | [Data freshness](docs/data-freshness.md) |
| Stability contract | Published Stable vs Experimental metric tiers and a deprecation window for post-1.0 renames. | [Stability policy](docs/stability.md) |

## Grafana dashboards and alerting

Six pre-built, tabbed Grafana v2 dashboards ship in [`grafana/dashboards/`](grafana/dashboards):

- `meraki-organization.json` - organisation rollup, API usage, licences and alerts
- `meraki-devices.json` - device metrics with per-family tabs (MR, MS, MX, MT, MV)
- `meraki-network-health.json` - connection stats, RF, data rates, SSID performance and Bluetooth
- `meraki-clients.json` - client counts, usage and DNS resolution health
- `meraki-client-telemetry.json` - per-client OTLP data-log telemetry (signal quality, packet loss, webhook delivery)
- `self-observability.json` - collector health, adaptive scheduler, API rate limiting, traces and logs

Starter alert rules (~15 rules covering device down, 429 rate-limit storms, collector failures,
cardinality shedding, sensor alerts, licence expiry and `meraki_org_has_beta_api`) ship in two
formats:

- **Prometheus Operator:** [`examples/prometheus-rules.yaml`](examples/prometheus-rules.yaml), or set `prometheusRule.enabled=true` in the Helm chart
- **Grafana Cloud / Mimir ruler:** [`grafana/alerts/alerting-rules.yaml`](grafana/alerts/alerting-rules.yaml) and [`grafana/alerts/recording-rules.yaml`](grafana/alerts/recording-rules.yaml)

See [Integration and dashboards](docs/integration-dashboards.md) for Prometheus and Grafana Alloy
scrape examples.

## OpenTelemetry

Prometheus `/metrics` is the canonical, default metrics surface. OpenTelemetry adds three
independent, opt-in planes:

- **Traces** - self-observability spans for collection cycles and Meraki API calls, correlated with structured logs via `trace_id` and `span_id`.
- **Structured data logs** (`MERAKI_EXPORTER_OTEL__LOGS__ENABLED=true`) - OTLP log channel for high-cardinality per-entity telemetry (such as per-client wireless packet loss) that should not become labelled Prometheus series.
- **OTLP metrics bridge** (`MERAKI_EXPORTER_OTEL__METRICS__ENABLED=true`) - periodic push of the Prometheus registry to an OTLP metrics endpoint for push-based pipelines without altering `/metrics`.

### Enabling OpenTelemetry

```bash
# Enable OTel tracing
export MERAKI_EXPORTER_OTEL__ENABLED=true
export MERAKI_EXPORTER_OTEL__ENDPOINT=http://localhost:4317

# Optional: resource attributes and sampling rate (default: 0.1 = 10%)
export MERAKI_EXPORTER_OTEL__RESOURCE_ATTRIBUTES='{"environment":"production","region":"us-east"}'
export MERAKI_EXPORTER_OTEL__SAMPLING_RATE=0.1

# Optional: push the Prometheus registry over OTLP metrics
export MERAKI_EXPORTER_OTEL__METRICS__ENABLED=true
```

### Docker Compose example

```yaml
services:
  meraki-exporter:
    image: ghcr.io/rknightion/meraki-dashboard-exporter:latest
    environment:
      - MERAKI_EXPORTER_MERAKI__API_KEY=${MERAKI_EXPORTER_MERAKI__API_KEY}
      - MERAKI_EXPORTER_OTEL__ENABLED=true
      - MERAKI_EXPORTER_OTEL__ENDPOINT=http://otel-collector:4317
    ports:
      - "9099:9099"

  otel-collector:
    image: otel/opentelemetry-collector-contrib:latest
    command: ["--config=/etc/otel-collector-config.yaml"]
    volumes:
      - ./otel-collector-config.yaml:/etc/otel-collector-config.yaml
    ports:
      - "4317:4317"  # OTLP gRPC receiver
```

See [docs/observability/otel.md](docs/observability/otel.md) for full OTLP, TLS/mTLS, data-log
and bridge configuration, and [docs/observability/tracing.md](docs/observability/tracing.md) for
tracing details.

## Webhook support

The exporter can receive webhook events from Meraki Dashboard. Webhooks accelerate **device-down**
detection only: a `stopped_reporting` event fast-flips `meraki_device_up=0` ahead of the
next poll. Device recovery/UP and every other metric remain polled at `DeviceCollector`'s own
solved cadence (~120s by default); there is no whole-device "back online" webhook event to drive
a fast recovery path. See [docs/data-freshness.md](docs/data-freshness.md) for the full staleness
picture and recommended alert `for:` durations.

### Enabling webhooks

```bash
# Enable webhook receiver
export MERAKI_EXPORTER_WEBHOOKS__ENABLED=true

# Set shared secret for validation (recommended)
export MERAKI_EXPORTER_WEBHOOKS__SHARED_SECRET=your_secret_here

# Optional: Require secret validation (default: true)
export MERAKI_EXPORTER_WEBHOOKS__REQUIRE_SECRET=true

# Optional: Maximum payload size in bytes (default: 1MB)
export MERAKI_EXPORTER_WEBHOOKS__MAX_PAYLOAD_SIZE=1048576
```

### Configuring Meraki Dashboard

1. Navigate to **Network-wide > Configure > Alerts**
2. Add a webhook receiver pointing to: `https://your-exporter.example.com/api/webhooks/meraki`. Meraki delivers webhooks only over HTTPS and the exporter serves plain HTTP, so terminate TLS in front of it: see [Deployment & Operations](docs/deployment-operations.md#webhook-receiver-https-tls-termination)
3. Set the shared secret to match your configuration
4. Select which alert types to send

### Webhook metrics

- `meraki_webhook_events_received_total`: Total webhook events received by org and alert type
- `meraki_webhook_events_processed_total`: Successfully processed webhook events
- `meraki_webhook_events_failed_total`: Failed webhook event processing
- `meraki_webhook_processing_duration_seconds`: Time spent processing webhook events
- `meraki_webhook_validation_failures_total`: Validation failures by error type

## Configuration

All configuration is done via environment variables. See the generated
[Configuration reference](https://m7kni.io/meraki-dashboard-exporter/config/) and `.env.example`
for every available setting.

### Key settings

#### Required
- `MERAKI_EXPORTER_MERAKI__API_KEY`: Your Meraki Dashboard API key

#### Optional
- `MERAKI_EXPORTER_MERAKI__ORG_ID`: Specific org ID to monitor. If unset, startup auto-selects
  the only visible org, but fails fast when the API key can see multiple orgs; deploy one instance
  per org. See the [sharding recipe](docs/scaling-guide.md#scaling-out-ha).
- `MERAKI_EXPORTER_LOGGING__LEVEL`: Logging level (default: INFO)
- `MERAKI_EXPORTER_LOGGING__LOG_FORMAT`: Log format - `json` (default) or `logfmt`
- `MERAKI_EXPORTER_MERAKI__API_BASE_URL`: API base URL for regional endpoints (default: `https://api.meraki.com/api/v1`)
- `MERAKI_EXPORTER_API__TIMEOUT`: API request timeout in seconds (default: 30)
- `MERAKI_EXPORTER_API__MAX_RETRIES`: Maximum API request retries (default: 3)
- `MERAKI_EXPORTER_API__CONCURRENCY_LIMIT`: Max in-flight sub-requests within one collector's fan-out (default: 5)
- `MERAKI_EXPORTER_API__BATCH_SIZE`: Default batch size for API operations (default: 20)
- `MERAKI_EXPORTER_API__VALIDATE_KWARGS`: Enable Meraki SDK kwarg validation warnings (default: false; recommended for dev/CI)
- `MERAKI_EXPORTER_COLLECTORS__COLLECTOR_TIMEOUT`: Per-run collector timeout budget in seconds (default: 240)
- `MERAKI_EXPORTER_CLIENTS__ENABLED`: Enable client collector and DNS resolution (default: false)
- `MERAKI_EXPORTER_WEBHOOKS__ENABLED`: Enable Meraki webhook receiver (default: false)
- `MERAKI_EXPORTER_SERVER__API_TOKEN`: Bearer token that enables the two state-changing control POSTs (`/api/collectors/trigger`, `/api/clients/clear-dns-cache`). When unset (default), those POSTs fail closed with HTTP 401 and their UI controls are disabled. When configured, the controls are API-only and hidden from the browser. The sensitive GET UIs remain open by default; bind the exporter to a trusted network or disable them. See [security.md](docs/security.md#endpoint-authentication).
- Beta / early-access API: the exporter never calls Meraki's beta endpoints and has no opt-in flag (they are unversioned and would undermine the v1 stability promise). It instead surfaces the risk - `meraki_org_has_beta_api` (`1`/`0` per org) plus a WARN log fire when an org is on the beta Dashboard spec, which can silently break assumed-stable collection. Alert on `meraki_org_has_beta_api == 1`. See [security.md](docs/security.md#beta--early-access-api-surface).

### Adaptive scheduler

There is no fixed FAST/MEDIUM/SLOW tier system. Every API fetch is grouped into an endpoint
group with its own volatility floor, and an adaptive, budget-aware scheduler solves each
group's actual polling interval from organisation size and the configured API budget,
automatically stretching lower-priority groups when demand would exceed it. See
[Scheduler Architecture](docs/observability/scheduler.md) for the full mechanism.

- `MERAKI_EXPORTER_SCHEDULER__MODE`: `adaptive` (default) or `fixed` (floors/pins only, no stretching)
- `MERAKI_EXPORTER_SCHEDULER__TARGET_UTILIZATION`: Fraction of the effective budget the solver plans to (default: 0.7)
- `MERAKI_EXPORTER_SCHEDULER__MAX_STRETCH_FACTOR`: Per-group interval cap as a multiple of its floor (default: 4.0)
- `MERAKI_EXPORTER_SCHEDULER__MAX_INTERVAL_SECONDS`: Absolute per-group interval cap (default: 3600)
- `MERAKI_EXPORTER_SCHEDULER__RESOLVE_INTERVAL_SECONDS`: How often the solver recomputes from org shape (default: 900)
- `MERAKI_EXPORTER_SCHEDULER__FAILURE_RETRY_SECONDS`: Minimum spacing between retries of a failing group (default: 300)
- `MERAKI_EXPORTER_SCHEDULER__GROUP_INTERVAL_OVERRIDES`: Per-group interval pins as a JSON object, e.g. `{"nh_connection_stats": 900}`
- `MERAKI_EXPORTER_COLLECTORS__MAX_CONCURRENT_COLLECTORS`: Configured ceiling on collectors running concurrently (default: 5). The effective limit is `min(this, max(1, API__EXECUTOR_WORKERS // API__CONCURRENCY_LIMIT))`, which is 2 with shipped defaults

### Network filter

Restrict the exporter to a subset of networks. All fields are optional comma-separated lists; if every field is empty, every network in every configured organisation is scraped (the default).

```bash
# Include only networks whose name matches a glob (case-sensitive)
MERAKI_EXPORTER_NETWORK_FILTER__INCLUDE_NAMES=prod-*,staging-*

# Or by exact network ID
MERAKI_EXPORTER_NETWORK_FILTER__INCLUDE_IDS=L_123,L_456

# Or by network tag (any match wins)
MERAKI_EXPORTER_NETWORK_FILTER__INCLUDE_TAGS=production,critical

# Exclude rules (applied AFTER includes)
MERAKI_EXPORTER_NETWORK_FILTER__EXCLUDE_NAMES=*-test
MERAKI_EXPORTER_NETWORK_FILTER__EXCLUDE_IDS=L_999999
MERAKI_EXPORTER_NETWORK_FILTER__EXCLUDE_TAGS=lab
```

**Semantics.** If any `INCLUDE_*` field is set, a network must match at least one include rule (across name OR id OR tag) to be considered. Then any matching `EXCLUDE_*` rule drops it. Empty resolution at startup fails fast.

**Devices** in excluded networks are not scraped either. **Organization-level** metrics (licence counts, API usage) are unaffected.

**Observability.** Live filter state is published as `meraki_network_filter_match{org_id,network_id}` (value 1 if included, 0 if excluded), `meraki_network_filter_resolved{org_id}`, and `meraki_network_filter_networks{org_id}` (networks discovered before filtering) so dashboards and alerts can verify filter scope.

### Regional API endpoints

For users in specific regions, use the appropriate API base URL:

- **Global/Default**: `https://api.meraki.com/api/v1`
- **Canada**: `https://api.meraki.ca/api/v1`
- **China**: `https://api.meraki.cn/api/v1`
- **India**: `https://api.meraki.in/api/v1`
- **US Federal**: `https://api.gov-meraki.com/api/v1`

Example:
```bash
export MERAKI_EXPORTER_MERAKI__API_BASE_URL="https://api.meraki.ca/api/v1"  # For Canada region
```

## HTTP endpoints

The exporter exposes `/metrics`, health/readiness probes (`/health`, `/ready`), a
`/status` dashboard, the client and cardinality UIs, and a few control/webhook
POSTs. See the generated [HTTP Endpoints reference](https://m7kni.io/meraki-dashboard-exporter/reference/endpoints/)
for the authoritative list (method, path, and which config flag gates each one),
kept in sync via `uv run --locked python scripts/generate_endpoints_docs.py`.

## Metrics

- **Organisation and licence metrics**: API usage, device/network counts, licences, configuration, and alerts
- **Device metrics**: Availability, status info, switch port health (including per-second error rates), AP performance, camera/sensor readings, and gateway connectivity
- **Network health metrics**: RF/channel utilisation, connection stats, Bluetooth sightings, and data rates
- **Client metrics (optional)**: Per-client status and usage when `MERAKI_EXPORTER_CLIENTS__ENABLED=true`
- **Webhook metrics (optional)**: Event counts, validation failures, and processing duration for `POST /api/webhooks/meraki`
- **Infrastructure metrics**: Collector duration/error counts, parallel collection activity, API latency/counters, inventory cache hits/misses/size, and metric expiration tracking
- **Cardinality monitoring**: `/cardinality` HTML report and `/api/metrics/cardinality` JSON API for top-k series growth

See the generated [metrics reference](https://m7kni.io/meraki-dashboard-exporter/metrics/metrics/) for the authoritative metric list (regenerated by `just gen`).

Metric-name, label, and unit compatibility is governed by the [Metric Stability & Deprecation Policy](docs/stability.md), which defines the Stable vs Experimental tiers, the 1.0 promise, and the post-1.0 rename process.

## Performance

- **Bounded concurrency**: `ManagedTaskGroup` keeps each collector's fan-out within `MERAKI_EXPORTER_API__CONCURRENCY_LIMIT`; `MERAKI_EXPORTER_COLLECTORS__MAX_CONCURRENT_COLLECTORS` separately bounds how many collectors' own loops run concurrently
- **Adaptive scheduling**: each collector runs its own group-clocked loop; the scheduler solves per-endpoint-group intervals from data volatility floors (~60s/300s/900s+ typical) and the API budget, stretching lower-priority groups automatically under pressure - see [docs/observability/scheduler.md](docs/observability/scheduler.md)
- **Inventory-routed lookups**: collectors fetch network/device data through the shared `OrganizationInventory` cache to suppress duplicate API calls
- **Batch controls**: tunable batch sizes and delays (`MERAKI_EXPORTER_API__*BATCH_SIZE`, `MERAKI_EXPORTER_API__BATCH_DELAY`)
- **Adaptive smoothing**: per-collector batch smoothing spreads work across the interval, capped at 30% of `MERAKI_EXPORTER_COLLECTORS__COLLECTOR_TIMEOUT` so a single collector cannot starve the run budget
- **Metric lifecycle**: automatic expiration cleans up stale series when devices disappear or go offline

## Development

```bash
just setup          # Once, to install development dependencies
just check          # Full local gate
just test <filter>  # Run tests matching a pytest -k filter
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for more details.

## License

Apache-2.0. See [LICENSE](LICENSE).
