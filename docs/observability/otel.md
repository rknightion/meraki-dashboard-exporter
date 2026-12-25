---
title: OpenTelemetry
description: OpenTelemetry tracing and optional structured data-log configuration for the exporter
tags:
  - opentelemetry
  - tracing
  - logs
  - observability
kind: guide
reader: operator
---

# OpenTelemetry

The exporter uses OpenTelemetry for three independent, optional planes:

- **Traces** — self-observability spans for collection runs and API calls. This is instrumentation
  *about* the exporter, not a mirror of its data.
- **Structured data logs** — an optional OTLP **log** channel carrying high-cardinality, per-entity
  product data (e.g. per-client wireless packet loss) that must never become a labelled Prometheus
  series. See [Data logs vs. metrics](#data-logs-vs-metrics-the-boundary-rule) below.
- **OTLP metrics bridge** — an optional, opt-in periodic push of the existing Prometheus registry
  to an OTLP metrics endpoint, for operators who want push delivery (e.g. no scraper reaches this
  exporter, or metrics must ride the same collector pipeline as traces/logs). See
  [OTLP metrics export](#otlp-metrics-export) below.

Prometheus `/metrics` remains the default metrics surface for this exporter. The OTLP metrics
bridge pushes snapshots of the registry and adds its own delivery metrics to `/metrics` when
enabled. It does not use a parallel OTel instrument pipeline. Tracing remains spans only, and
data logs remain log records only.

## Enable OTEL Tracing

```bash
export MERAKI_EXPORTER_OTEL__ENABLED=true
export MERAKI_EXPORTER_OTEL__ENDPOINT=http://localhost:4317

# Optional
export MERAKI_EXPORTER_OTEL__SERVICE_NAME=meraki-dashboard-exporter
export MERAKI_EXPORTER_OTEL__RESOURCE_ATTRIBUTES='{"environment":"production"}'
```

- **Endpoint**: OTLP gRPC (`http://host:4317`). By default the exporter connects
  with `insecure=True` (plaintext, non-TLS). Set
  `MERAKI_EXPORTER_OTEL__INSECURE=false` to use TLS (system trust store) when
  talking to a collector endpoint that terminates TLS directly — no sidecar is
  required for that case.
- **Required**: `ENABLED=true` requires `ENDPOINT`; startup will fail without it.
- **Resource attributes**: JSON string of key/value pairs. The
  `environment` key is promoted to the `deployment.environment` resource
  attribute (defaults to `production`).

## Tracing Configuration

Tracing is enabled whenever OTEL is enabled (with a valid endpoint). You can
configure sampling:

```bash
# Optional sampling (default: 0.1 = 10%)
export MERAKI_EXPORTER_OTEL__SAMPLING_RATE=0.1
```

`SAMPLING_RATE` is a normal pydantic settings field on `OTelSettings`
(`sampling_rate`, range `0.0`-`1.0`, default `0.1`), so it is validated and
documented the same as any other setting under the `MERAKI_EXPORTER_OTEL__`
prefix.

See [Tracing](tracing.md) for details on spans, sampling behavior, and
instrumented components.

### Scrape negotiation and trace exemplars

Instrumented collector counter and duration histogram updates can record `trace_id` and
`span_id` exemplars when a recording trace span is active. `/metrics` defaults to Prometheus text exposition
(`text/plain; version=1.0.0; charset=utf-8`), and negotiates OpenMetrics 1.0.0
(`application/openmetrics-text`) with exemplars when a scraper sends an
OpenMetrics `Accept` header. It compresses responses with gzip when
`Accept-Encoding` allows it (send `gzip;q=0` or `identity` to opt out) and sets
`Vary: Accept, Accept-Encoding`.

## TLS / mTLS for OTLP channels

`ca_cert_path`, `client_cert_path`, and `client_key_path` on `OTelSettings` are shared,
**paths-only** certificate configuration used by all three OTLP gRPC channels — traces, data
logs, and metrics:

```bash
export MERAKI_EXPORTER_OTEL__CA_CERT_PATH=/etc/otel/ca.pem
export MERAKI_EXPORTER_OTEL__CLIENT_CERT_PATH=/etc/otel/client.pem
export MERAKI_EXPORTER_OTEL__CLIENT_KEY_PATH=/etc/otel/client-key.pem
```

- **Paths only, never inline PEM.** Inline certificate material in an env var is exactly the kind
  of secret that ends up leaking into env dumps, `/status`, or log output — mount certs as files
  (the normal pattern for both Kubernetes and Docker) and point these settings at the mounted
  paths.
- **`client_cert_path` and `client_key_path` must be set together or not at all** (mTLS needs both
  the certificate and its key) — setting only one fails validation at startup.
- **Certs are only used on a channel whose resolved `insecure` is `false`.** If every enabled OTLP
  channel resolves to `insecure=true`, configuring any cert path is a startup validation error
  (it would silently do nothing, which is worse than failing loudly).
- **One trust domain for v1.** These fields are shared by all channels — there is no per-channel
  cert override. If you need different CAs per channel (e.g. traces to one collector, metrics to
  another with a different CA), that is a future extension, not supported today.
- **How the resolved `insecure` value works, per channel:** `otel.insecure` is the base value used
  by tracing; `otel.logs.insecure` and `otel.metrics.insecure` each independently inherit it when
  left `null`/unset, or override it explicitly. The same inheritance pattern applies to
  `endpoint` (see the data logs and OTLP metrics sections below).

## Data logs vs. metrics: the boundary rule

Per-entity signals whose population is unbounded or churny — a client ID/MAC, a per-delivery
webhook attempt, any row that fans out per-request rather than per-inventory-item — must never
become a labelled Prometheus series (see the cardinality rules in the root `AGENTS.md`). Instead
they are emitted as structured OTLP **log** records through a dedicated `DataLogEmitter`
(`core/otel_data_logs.py`):

- **Metrics** carry bounded, fleet-shaped aggregates: label sets drawn from stable inventory
  (org / network / device serial / SSID number / port / band) or top-N sets bounded by
  construction.
- **Data logs** carry per-entity detail where the entity population is unbounded or churny
  (client ID/MAC, per-event, per-connection rows).
- New per-client (or otherwise unbounded per-entity) signals route to the data-log emitter, not to
  a new labelled metric. The existing opt-in `meraki_client_*`/`meraki_clients_*` surface
  (`collectors/clients.py`) is grandfathered under the ID-only + `meraki_client_info` join
  contract — it predates this doctrine and is not migrated by it.

This channel is completely independent of tracing: an operator can enable data logs without
tracing, or vice versa. It is also independent of the app's own stdout logging — the emitter
builds its own private `LoggerProvider` and never touches structlog/stdout output.

### Enable data logs

```bash
export MERAKI_EXPORTER_OTEL__LOGS__ENABLED=true

# Optional (defaults shown / inherited)
export MERAKI_EXPORTER_OTEL__LOGS__ENDPOINT=http://localhost:4317   # inherits otel.endpoint if unset
export MERAKI_EXPORTER_OTEL__LOGS__INSECURE=true                    # inherits otel.insecure if unset
export MERAKI_EXPORTER_OTEL__LOGS__INCLUDE_IDENTIFIERS=false        # PII opt-in, see below
export MERAKI_EXPORTER_OTEL__LOGS__EVENTS='["meraki.wireless.client.packet_loss"]'  # allowlist, default = all
```

| Setting | Env var | Default | Notes |
|---|---|---|---|
| `enabled` | `MERAKI_EXPORTER_OTEL__LOGS__ENABLED` | `false` | Independent of `otel.enabled` (tracing). Off by default. |
| `endpoint` | `MERAKI_EXPORTER_OTEL__LOGS__ENDPOINT` | `null` (inherits `otel.endpoint`) | OTLP gRPC endpoint for data logs. An endpoint must resolve (own or inherited) when `logs.enabled` is `true`, or startup fails. |
| `insecure` | `MERAKI_EXPORTER_OTEL__LOGS__INSECURE` | `null` (inherits `otel.insecure`) | Plaintext vs TLS transport for the data-log OTLP channel. |
| `include_identifiers` | `MERAKI_EXPORTER_OTEL__LOGS__INCLUDE_IDENTIFIERS` | `false` | PII opt-in. When `false`, identifier attributes (`client.mac`, `client.hostname`, `client.description`) are dropped from every record; only the stable `client.id` is emitted. Set `true` to include human-readable identifiers. |
| `events` | `MERAKI_EXPORTER_OTEL__LOGS__EVENTS` | `null` (all built-in events enabled) | JSON array allowlist of built-in event names (see `DataLogEvent` in `core/otel_data_logs.py`) to enable selectively, e.g. `["meraki.wireless.client.packet_loss"]`. |

Producers gate the underlying API fetch behind `is_event_enabled(...)` before making any Meraki
API call, so a disabled or non-allowlisted event costs zero rate-limit budget — not just zero
Prometheus cardinality.

### Built-in events and their API cost

The events are **not** equal in cost. The default (`events=null`) enables **all** of them,
which includes the expensive per-client fan-out — scope `events` to the cheap ones if you don't
want that.

| Event (`event.name`) | Emits | API cost when enabled |
|---|---|---|
| `meraki.wireless.client.packet_loss` | one record per wireless client per cycle (up/down/total loss %) | **Low** — a single org-wide bulk call (`getOrganizationWirelessDevicesPacketLossByClient`). |
| `meraki.org.webhook.delivery` | one record per outbound webhook delivery attempt | **Low** — reuses the webhook-logs fetch the aggregate metric already makes (no extra call). |
| `meraki.wireless.client.signal_quality` | one record per wireless client per cycle (RSSI/SNR) | **High — experimental.** One `getNetworkWirelessSignalQualityHistory` call **per client**, not a bulk endpoint. Paced per network by `MERAKI_EXPORTER_API__CLIENT_SIGNAL_QUALITY_INTERVAL` (default 600 s) and capped per network by `MERAKI_EXPORTER_API__CLIENT_SIGNAL_QUALITY_MAX_CLIENTS` (default 200), but still linear in client count. |

To ship the cheap events without the per-client fan-out:

```bash
export MERAKI_EXPORTER_OTEL__LOGS__EVENTS='["meraki.wireless.client.packet_loss","meraki.org.webhook.delivery"]'
```

Note this data-log event is independent of the `MERAKI_EXPORTER_CLIENTS__SIGNAL_QUALITY_ENABLED`
metric path — that flag drives the ID-only `wireless_client_rssi`/`snr` **Prometheus** series;
the `signal_quality` data-log event above is its own per-client fan-out and runs on its own interval whenever the
event is enabled. Enabling both runs the fan-out twice.

### Record shape

Each record carries a bounded, dot-namespaced attribute set: an `event.name` (the `DataLogEvent`
value, e.g. `meraki.wireless.client.packet_loss`), inventory context (`org.id`, `network.id`,
`network.name`, `device.serial` when applicable), the entity's stable `client.id` (always
present — not treated as PII), a `data.window_seconds` field describing the aggregation window,
and per-signal numeric payload attributes. Severity is always `INFO` — this is data, not an
alert. Identifier attributes (`client.mac`, `client.hostname`, `client.description`) are present
only when `include_identifiers=true`.

### Volume and cost caveat

Data logs are **per-entity, not per-metric-series** — a network with 10,000 active clients at a
5-minute cadence produces roughly 10,000 log records per interval per enabled event. This is
appropriate for a log/trace backend with volume-based retention (Loki, Elastic, any OTLP log
sink) but is a materially different cost profile from Prometheus scraping. Built-in producers run
on their host collector's own endpoint-group cadence (see [Scheduler
Architecture](scheduler.md)) — e.g. the MR packet-loss producer runs on every `DeviceCollector` cycle (about every 120 s by
default), the signal-quality producer runs per network at most once per
`MERAKI_EXPORTER_API__CLIENT_SIGNAL_QUALITY_INTERVAL`, and the webhook-delivery producer rides
`org_webhook_logs` (300s floor) — specifically to bound this; enabling more events or a shorter effective cadence
multiplies volume linearly. Size your backend's ingest/retention accordingly before enabling this
in a large environment.

### Self-observability

The emitter tracks its own health via two bounded Prometheus counters (not part of the data-log
channel itself — these are ordinary `meraki_exporter_*` self-observability metrics):

- `meraki_exporter_data_log_records_emitted_total{event=...}` — records successfully handed to the
  OTLP log pipeline.
- `meraki_exporter_data_log_records_dropped_total{event=...}` — records dropped before entering
  the pipeline (the `emit` call itself raised). Best-effort: batch-queue overflow drops inside the
  OTel SDK are logged by the SDK, not counted here.

Both are labelled only by the bounded `event` name (the fixed `DataLogEvent` enum), so they carry
no per-entity cardinality.

The **Data Logs** section of `/status` shows whether the emitter is enabled and, when enabled,
the total and per-event emitted and dropped counts. These counts have the same pipeline boundary
and drop limitation described above.

### Schema stability

The data-log record schema (event names and their attribute keys) is **experimental** and
explicitly excluded from the [Metric Stability & Deprecation Policy](../stability.md) — that
policy covers the Prometheus `/metrics` surface only. Event names and attributes may change
across any release, including patch releases, until the schema is proven out and promoted to a
documented contract.

## OTLP metrics export

The OTLP metrics bridge periodically takes a snapshot of the same Prometheus `CollectorRegistry`
that backs `/metrics` and pushes it over OTLP gRPC to a metrics collector endpoint. It is a pure
**push mirror** of the scrape surface - no separate OTel instrument pipeline exists and no collector
re-emits metrics through it. Enabling the bridge adds delivery metrics to `/metrics`; see the
[Complete Metrics Reference](../metrics/metrics.md#otelmetricsbridge).
Use it when you want push delivery (no scraper reachable, or you want metrics riding the same
OTLP collector pipeline as traces/data logs) rather than as a replacement for scraping.

If collecting the registry snapshot fails, the exporter logs `OTLP metrics snapshot failed` and
skips that push. It does not record an export operation or update the last-success heartbeat;
check the logs when the heartbeat stops advancing.

**This plane is experimental** and explicitly excluded from the
[Metric Stability & Deprecation Policy](../stability.md), which covers the Prometheus `/metrics`
surface only — the bridge's translation behaviour and its own self-observability metric names may
still change, including in a patch release, ahead of the Phase-6 live-collector verification
tracked in the v1-readiness follow-up work.

### Enable the OTLP metrics bridge

```bash
export MERAKI_EXPORTER_OTEL__METRICS__ENABLED=true

# Optional (defaults shown / inherited)
export MERAKI_EXPORTER_OTEL__METRICS__ENDPOINT=http://localhost:4317   # inherits otel.endpoint if unset
export MERAKI_EXPORTER_OTEL__METRICS__INSECURE=true                    # inherits otel.insecure if unset
export MERAKI_EXPORTER_OTEL__METRICS__EXPORT_INTERVAL_SECONDS=60
export MERAKI_EXPORTER_OTEL__METRICS__INCLUDE=all
export MERAKI_EXPORTER_OTEL__METRICS__TEMPORALITY=cumulative
```

| Setting | Env var | Default | Notes |
|---|---|---|---|
| `enabled` | `MERAKI_EXPORTER_OTEL__METRICS__ENABLED` | `false` | Independent of `otel.enabled` (tracing) and `otel.logs.enabled`. Off by default; enabling it adds bridge delivery metrics to `/metrics`. |
| `endpoint` | `MERAKI_EXPORTER_OTEL__METRICS__ENDPOINT` | `null` (inherits `otel.endpoint`) | OTLP gRPC endpoint for metrics. An endpoint must resolve (own or inherited) when `metrics.enabled` is `true`, or startup fails. |
| `insecure` | `MERAKI_EXPORTER_OTEL__METRICS__INSECURE` | `null` (inherits `otel.insecure`) | Plaintext vs TLS transport for the metrics OTLP channel. See [TLS / mTLS for OTLP channels](#tls-mtls-for-otlp-channels) above. |
| `export_interval_seconds` | `MERAKI_EXPORTER_OTEL__METRICS__EXPORT_INTERVAL_SECONDS` | `60` | Seconds between registry snapshots pushed via OTLP. Range 10–3600. |
| `include` | `MERAKI_EXPORTER_OTEL__METRICS__INCLUDE` | `all` | Which telemetry plane to push, split on the metric-name prefix: `product` = `meraki_*` excluding `meraki_exporter_*`; `self` = everything else (`io_m7kni_exporter_*`, `otel_sdk_exporter_*`, `meraki_exporter_*` and the process/python runtime families); `all` = both. Defaults to `all` so an OTLP-only deployment (no scraper at all) doesn't silently lose exporter self-observability — `product` is the documented knob for cost-sensitive users who already collect self-obs elsewhere. |
| `temporality` | `MERAKI_EXPORTER_OTEL__METRICS__TEMPORALITY` | `cumulative` | Only `cumulative` is supported in v1, matching `prometheus_client`'s cumulative-since-start counter semantics and typical backend expectations. Delta temporality is out of scope until a concrete backend need arises. |

The heartbeat gauge described below is **always included in every push regardless of `include`**
— it is the one deliberate routing exemption, so an `include=product` deployment still gets bridge
liveness.

### Scrape vs. OTLP: differences to know

Pushing a copy of the registry over OTLP is not byte-identical to scraping `/metrics`. These are
the known, deliberate differences:

| Area | Scrape (`/metrics`) | OTLP push | Why |
|---|---|---|---|
| Liveness / `up` | Prometheus's own `up{job=...}` from the scrape itself | No `up` series is faked. Instead a self-obs gauge `meraki_exporter_otlp_metrics_last_success_timestamp_seconds` (unix timestamp of the last successful export) is pushed on every export after the first successful one, in every `include` mode. | Faking `up` would collide with backend scrape semantics that assume it comes from the scrape loop itself, not from pushed data. Alert on staleness instead: `time() - meraki_exporter_otlp_metrics_last_success_timestamp_seconds > 3 * export_interval_seconds`, plus `absent(meraki_exporter_otlp_metrics_last_success_timestamp_seconds)` to catch a total outage (the metric itself never arriving). |
| `job` / `instance` identity | Set by the Prometheus scrape config | Derived from the same OTel resource (`service.name` → `job`, `service.instance.id` → `instance`, remaining resource attributes → `target_info`) used by traces and data logs, so dashboard label selectors can target either path with the same values. `service.instance.id` falls back to the `HOSTNAME` env var or the literal `"unknown"` — running multiple instances without `HOSTNAME` set will collide on `instance` (this is pre-existing OTel-resource behaviour, not specific to the metrics bridge). | Reuses the single shared resource-builder so all three OTLP channels stay identity-consistent. |
| Metric/series names | Prometheus text-exposition names exactly as scraped (`_total`, `_bucket`/`_sum`/`_count`, `_info`, etc.) | The names shared by every exporter (`io_m7kni_exporter_*`) and OpenTelemetry's own (`otel_sdk_exporter_*`) go out in OpenTelemetry form, such as `io.m7kni.exporter.collector.duration` with unit `s`. A backend that applies the standard OTLP to Prometheus translation shows the scrape name again. The attribute `io.m7kni.exporter.collector.name` replaces the label `io_m7kni_exporter_collector_name` on every metric that has it. Delivery metrics use `otel.component.name`, `otel.component.type` and, for failures, `error.type` attributes; an empty `error_type` is left out. Other metric names stay the same as their scrape names, and their OTLP `Metric.unit` field is empty. | The bridge translates shared names, units and attributes using the telemetry registry. |
| Temporality | N/A (Prometheus counters are cumulative-since-process-start by definition) | `Sum`/`Histogram` are always tagged `AggregationTemporality.CUMULATIVE` | Matches `prometheus_client` semantics; see the `temporality` setting above. |
| Series lifetime / staleness | A series that `MetricExpirationManager` expires simply stops appearing in the next scrape; Prometheus's own staleness handling marks it stale after the configured lookback. | An expired series likewise stops appearing in the next push, but push-based backends (e.g. Grafana Cloud/Mimir) apply their own ingest-side staleness window (commonly ~5 minutes) before marking it stale — so an expired series can visibly linger longer on the OTLP path than on the scrape path. When a counter is later recreated, its fresh `prometheus_client`-issued `_created` timestamp becomes the pushed point's new OTLP start time, so backends see a clean counter reset rather than a value going backwards. | The bridge has no extra state beyond the live registry snapshot each interval; it relies on `_created` to signal resets. |
| `_created` series | Present in Prometheus text exposition for every counter/histogram | Never pushed as its own series — `_created` samples are consumed only as each data point's OTLP start time. | `_created` is a Prometheus exposition-format artifact, not real data; the push path has fewer series than the scrape path for this reason alone. |

**Cost note:** `include=all` (the default) pushes both the product-metrics plane and the exporter's
own self-observability plane every interval. On a large fleet this is a real data-point-per-minute
cost on a push-based backend; switch to `include=product` if you already collect exporter
self-observability another way (e.g. you also scrape `/metrics`) and only need product data pushed.

### Bridge parity vs the Prometheus scrape

Aside from the table above, the OTLP bridge is a **faithful mirror** of the `/metrics` scrape: selected
`meraki_*` metric families are pushed, product data labels are preserved (including `org_id`), and sample
values agree with what a concurrent scrape would read. Two further differences are deliberate and
worth calling out on their own, because they are easy to trip over when writing a query that's meant
to work identically against both paths:

- **The `_created` series is omitted, not lost.** `/metrics` exposition includes a `_created`
  timestamp sample for every counter/histogram label-set; the bridge never pushes it as its own
  series. Instead `_translate_counter` and `_translate_histogram` consume each label-set's `_created`
  sample as that data point's OTLP `start_time_unix_nano` (`core/otel_metrics.py`), falling back to the bridge's own start time when no `_created`
  sample exists for that label-set. So the information isn't dropped — it's relocated from a
  standalone Prometheus series into the OTLP data point's `start_time_unix_nano` field, which is
  exactly what that field is for.
- **Resource identity is represented by `job`/`instance` plus `target_info`.** The scrape's
  `job`/`instance` come from the Prometheus scrape config; the OTLP path
  derives them from the same OTel resource used by traces and data logs (`service.name` → `job`,
  `service.instance.id` → `instance`), and every other resource attribute — including the scrape's
  `env` label, which maps to `deployment.environment`, and `service.version`, which normalizes to
  `service_version` — lands on a synthetic `target_info` series rather than as a label on every
  ordinary metric. `service.version` deliberately remains on the OTel Resource: receiver-side
  options such as `resource_to_telemetry_conversion` or `promote_resource_attributes` can copy it
  onto every ordinary series, but that is downstream, opt-in promotion and should stay disabled for
  version. To recover the version from `target_info`, join on the actual OTLP identity labels:

  ```promql
  meraki_exporter_otlp_metrics_last_success_timestamp_seconds
    * on (job, instance) group_left (service_version)
      target_info
  ```

  The scrape's explicit build identity is also queryable without promoting a Resource attribute:

  ```promql
  meraki_exporter_otlp_metrics_last_success_timestamp_seconds
    * on (job, instance) group_left (version, commit)
      meraki_exporter_build_info
  ```

  The OTLP bridge includes `meraki_exporter_build_info` in the default `include=all` mode and in
  `include=self`; `include=product` excludes that self-observability metric, so use `target_info` for
  the Resource version on that path. The build-info gauge remains present on the `/metrics` scrape.
  This `target_info` join is the standard OTLP-to-Prometheus pattern (the same join Prometheus's own
  OTLP receiver support and most OTLP-native backends use), not something bespoke to this exporter.

  This is correct-by-design — it's how the OTLP data model represents resource attributes versus
  per-point attributes — but it is a real surprise if you expect `job`/`instance`/resource labels to
  read identically on both paths without the join.

- **`le` bucket-boundary labels render as integers on the bridge path, floats on the scrape path.**
  `_translate_histogram` builds `explicit_bounds` as Python floats (`core/otel_metrics.py`, the
  `explicit_bounds = [float(le) for le in les if le != "+Inf"]` line), but Grafana Cloud's OTLP
  metrics ingestion renders whole-number bucket bounds as integer `le` labels (`le="1"`, `"10"`,
  `"60"`), whereas the native `/metrics` scrape keeps Prometheus's own float formatting
  (`le="1.0"`, `"10.0"`). `histogram_quantile()` is unaffected either way. An EXACT `le="1.0"`
  selector, however, will miss on the bridge path — prefer `histogram_quantile()` or a regex match
  (`le=~"1(\.0)?"`) over an exact `le=` match if a query needs to work against both paths. This is a
  known, accepted non-parity, not a bug: no shipped dashboard in `grafana/dashboards/` uses an exact
  `le=` selector (verified via `grep -rn 'le=' grafana/dashboards/` — every histogram query goes
  through `histogram_quantile()`), so this has not been an issue in practice so far.

### Log level spellings: `level` vs `detected_level`

A related non-parity worth knowing about when filtering logs rather than metrics: the exporter's
structlog output emits its `level` field using Python's own spelling, `"warning"`, while Loki's
automatic `detected_level` label normalizes that same line to `"warn"`. Both are independently
queryable — nothing is broken — but a dashboard template variable or alert rule seeded from one
spelling and filtered on the other will silently miss warnings. Match the spelling to the field
you're querying: `level="warning"` (structured log field, e.g. via a JSON/logfmt parser) vs
`detected_level="warn"` (Loki's own derived label).
