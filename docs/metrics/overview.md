---
title: Metrics Overview
description: Overview of metric collection system, categories, and usage examples for the Meraki Dashboard Exporter
tags:
  - prometheus
  - monitoring
  - metrics
  - overview
kind: explanation
reader: user
---

# Metrics Overview

The Meraki Dashboard Exporter provides comprehensive metrics across all aspects of your Meraki infrastructure. The metric collection system and available metrics are covered below.

## Adaptive Collection Scheduling

There is no fixed FAST/MEDIUM/SLOW tier system. Every API fetch is declared as an **endpoint
group** with its own volatility floor, and an adaptive, budget-aware scheduler
(`scheduler.mode=adaptive`, the default) solves each group's actual polling interval from
organization size and the configured Meraki API request budget, stretching lower-priority
groups automatically when demand would otherwise exceed the budget. Each collector runs its
own group-clocked loop off its groups' solved intervals rather than sharing a global tick. See
[Scheduler Architecture](../observability/scheduler.md) for the full mechanism and
[Data Freshness](../data-freshness.md) for how to read live per-collector cadence.

```mermaid
graph TD
    A[Meraki API] --> B[~60s floor]
    A --> C[~300s floor]
    A --> D[~900s+ floor]

    B --> E[Sensor Metrics<br/>Temperature, Humidity, etc.]
    C --> F[Device Metrics<br/>Status, Performance]
    C --> G[Organization Metrics<br/>Licenses, API Usage]
    D --> H[Configuration<br/>Security Settings]

    style B fill:#ff6b6b,stroke:#c92a2a,color:#102e2e
    style C fill:#4dabf7,stroke:#339af0,color:#102e2e
    style D fill:#69db7c,stroke:#51cf66,color:#102e2e
```

### ~60s floor
- **Purpose**: Real-time environmental monitoring
- **Metrics**: MT sensor readings (temperature, humidity, door status, etc.)
- **Use Case**: Critical environmental alerts, real-time dashboards

### ~300s floor
- **Purpose**: Standard operational metrics
- **Metrics**: Device status, network health, client counts, traffic statistics
- **Aligned**: With Meraki's 5-minute data aggregation windows

### ~900s+ floor
- **Purpose**: Configuration and slowly changing data
- **Metrics**: Security settings, configuration changes
- **Use Case**: Compliance monitoring, configuration drift detection

These floor values are the natural volatility windows each group is never polled faster than —
the *actual* effective interval for a given deployment can be longer if the scheduler has
stretched a group to fit the API budget (see [Scheduler Architecture](../observability/scheduler.md)).

## Metric Naming Convention

Meraki product metrics use this naming pattern:

```text
meraki_<category>_<metric>_<unit>
```

Exporter self-metrics also use `meraki_exporter_*`, `io_m7kni_exporter_*` and
`otel_sdk_exporter_*` prefixes. See the [Complete Metrics Reference](metrics.md) for their names.

Examples:
- `meraki_org_devices` - Current device count
- `meraki_mt_temperature_celsius` - Temperature in Celsius
- `meraki_ms_port_traffic_bytes_per_second` - Switch port traffic rate

### Suffix and unit conventions

The suffix tells you the metric's kind and how to query it:

- `_total` is a monotonic counter: query it with `rate()` or `increase()`. Example: `meraki_exporter_api_requests_total`.
- Standalone `_count` gauges count events or members, often over a trailing window stated in the metric's `# HELP`: read these gauges directly, not through `rate()`. Example: `meraki_org_api_requests_count` (trailing hour). Histogram and summary `_count` series instead count cumulative observations and can be queried with `rate()`.
- A bare plural is a gauge holding the current number of inventory objects. Example: `meraki_org_devices`.
- `_info` is a join carrier with the value `1` whose labels hold names (see [Info Metrics](#info-metrics)).
- `total` inside a name means a whole or a sum, not a counter: `meraki_org_usage_total_bytes` is a gauge.

Units are Prometheus base units, spelled in the name: `_bytes`, `_seconds`, `_joules`, `_percent` (0 to 100), `_ratio` (a fraction, where 1 is 100%) and `_bytes_per_second` for rates. Where the domain's own unit is the useful one it is named instead: `_mbps`, `_mhz`, `_dbm`.

Two exporter self-metrics, `meraki_exporter_client_dns_cache_total` and `meraki_exporter_client_store_total`, are gauges that keep a legacy `_total` name. For any single metric, the Type column of the [Complete Metrics Reference](metrics.md) is authoritative.

## Metric Types

### Gauges
Most metrics are gauges representing current values:
- Device status (0/1)
- Temperature readings
- Client counts
- License counts

### Counters
Some metrics are counters that only increase:
- Total API calls
- Error counts

### Info Metrics
Informational metrics with labels:
- `meraki_org_info` - Organization details (carries `org_name`, keyed by `org_id`)
- `meraki_network_info` - Network details (carries `network_name`, keyed by `network_id`)
- `meraki_network_tag_info` - One series per network tag, with `org_id`, `network_id`, and `tag`
- `meraki_device_status_info` - Device status/identity information (carries `name`, keyed by `serial`)

`meraki_network_tag_info` uses the already-fetched, network-filtered inventory. Untagged networks
have no tag series. Select one tag before joining it to device metrics; joining all tags at once
would give a multi-tag network several right-hand matches.

```promql
# Offline devices in networks tagged critical; the result carries tag="critical"
(meraki_device_up
  * on (org_id, network_id) group_left (tag)
  meraki_network_tag_info{tag="critical"}) == 0
```

`meraki_network_info` remains the one-series-per-network carrier for `network_name`. The new tag
metric does not add mutable tags to `meraki_device_up` or change existing network-name joins.

Mutable, human-readable **name** labels (`org_name`, `network_name`, device `name`, `port_name`,
`zone_name`, ...) are **not** present on numeric series — they live only on these id-keyed `*_info`
carriers. To display a name alongside a measurement, join the numeric series to its info metric on
the stable ID and pull the name across with `group_left`:

```promql
meraki_device_up
  * on (serial) group_left (name)
  meraki_device_status_info
```

See [Metric Stability & Deprecation Policy](../stability.md#name-labels-are-not-part-of-numeric-series)
for the rationale.

## Common Labels

All metrics include relevant labels for filtering and grouping:

| Label | Description | Example |
|-------|-------------|---------|
| `org_id` | Organization ID | `123456` |
| `org_name` | Organization name — **only on `meraki_org_info`**, not on numeric series (join on `org_id`) | `Acme Corp` |
| `network_id` | Network ID | `N_123456` |
| `network_name` | Network name — **only on `meraki_network_info`**, not on numeric series (join on `network_id`) | `Main Office` |
| `tag` | One network tag, on `meraki_network_tag_info` only | `critical` |
| `serial` | Device serial number | `Q2XX-XXXX-XXXX` |
| `name` | Device name — **only on `meraki_device_status_info`**, not on numeric series (join on `serial`) | `3rd Floor Switch` |
| `model` | Device model | `MS120-8LP` |
| `device_type` | Device type | `ms` |
| `io_m7kni_exporter_collector_name` | Collector name (infrastructure metrics) | `DeviceCollector` |

## Metrics vs. OTel data logs: the cardinality boundary

Not every signal the exporter can collect belongs on `/metrics`. The dividing line:

- **Metrics** (this page, `/metrics`) carry bounded, fleet-shaped aggregates — label sets drawn
  from stable inventory (org / network / device serial / SSID number / port / band) or top-N sets
  bounded by construction.
- **OTel data logs** (opt-in, off by default) carry per-entity detail where the entity population
  is unbounded or churny — a client ID/MAC, a per-delivery-attempt row, any signal that fans out
  per-request rather than per-inventory-item.

No new client-keyed (or otherwise unbounded per-entity) labelled metric may be added. New
per-client/per-entity signals route to the OTel data-log emitter instead; see [OTel data logs
vs. metrics](../observability/otel.md#data-logs-vs-metrics-the-boundary-rule) for the full
doctrine, config, and record shape. The existing opt-in `meraki_client_*`/`meraki_clients_*`
numeric series (`collectors/clients.py`) are grandfathered under the ID-only +
`meraki_client_info` join contract (see the [Stability
Policy](../stability.md#name-labels-are-not-part-of-numeric-series)) — they predate this doctrine
and are not migrated by it.

## Metric Categories

<div class="grid cards" markdown>

- :material-domain: **Organization Metrics**
  API usage, licenses, device counts, client statistics

- :material-router-network: **Device Metrics**
  Status, performance, uptime for all device types

- :material-alert: **Alert Metrics**
  Active alerts by severity, type, and category

- :material-thermometer: **Sensor Metrics**
  Environmental monitoring from MT sensors

- :material-security: **Configuration Metrics**
  Security settings and configuration tracking

- :material-tune-variant: **Platform Metrics**
  Collector health, API client metrics, cardinality, and webhooks

</div>

For a network where all known appliances are vMX instances and the cached deployment mode is
`passthrough`, the exporter skips the Advanced Malware Protection request. It does not refresh
the [malware metrics](metrics.md#mxfirewallcollector), and any existing series expire. Content
filtering and intrusion settings are still collected. If the deployment mode has never been
read, the exporter attempts the malware request; a failed refresh retains the last known mode.

## API Alignment

The exporter is designed to work efficiently with Meraki's API:

### Data Freshness
- **5-minute alignment**: Many Meraki APIs return data in 5-minute intervals
- **Last complete interval**: APIs return the last complete time period
- **Example**: At 11:04, the API returns data for 10:55-11:00

### Rate Limiting
- Respects Meraki API rate limits
- Configurable retry logic
- Exponential backoff for failures

### Pagination
- Handles paginated responses automatically
- Uses `total_pages='all'` where supported
- Efficient batch collection

## Performance Metrics

The exporter tracks its own performance:

```prometheus
# Collection duration (a histogram); error_type is empty for a successful run
io_m7kni_exporter_collector_duration_seconds_sum{error_type="",io_m7kni_exporter_collector_name="OrganizationCollector"} 2.5

# API calls made, one for each call whatever its pages or retries; a cache hit counts nothing
meraki_exporter_collector_api_calls_total{endpoint="getOrganizationDevices",io_m7kni_exporter_collector_name="DeviceCollector"} 145

# Errors a collector met, by type; absent until the first one
io_m7kni_exporter_collector_errors_total{error_type="timeout",io_m7kni_exporter_collector_name="MTSensorCollector"} 1

# Timestamp of last successful collection; absent until the first one
io_m7kni_exporter_collector_last_success_timestamp_seconds{io_m7kni_exporter_collector_name="AlertsCollector"} 1705320000
```

`meraki_exporter_inventory_cache_size` also reports `cache_type="licenses"` as the number of
cached licences and `cache_type="licenses_overview"` as one for a cached overview, even when the
overview is empty. Invalidating a cache entry sets its gauge to zero.

## Best Practices

### 1. Use Appropriate Queries
```promql
# Good: rate() on a counter (the name ends in _total)
sum(rate(meraki_exporter_api_requests_total[5m]))

# Good: read a windowed gauge directly, never through rate()
meraki_org_usage_total_bytes

# Good: Alert on missing data
up{job="meraki"} == 0
```

### 2. Label Filtering
```promql
# Filter by organization (numeric series are keyed by org_id; the org_name
# label lives on meraki_org_info). Filtering the right-hand side both
# restricts to that org and attaches the org_name label.
meraki_device_up
  * on (org_id) group_left (org_name)
  meraki_org_info{org_name="Production"}

# Filter by device type
meraki_device_up{model=~"MS.*"}
```

### 3. Aggregation
```promql
# Total devices by type
sum by (model) (meraki_device_up)

# Average temperature by location (group by the stable network_id, then
# attach network_name from meraki_network_info)
avg by (network_id) (meraki_mt_temperature_celsius)
  * on (network_id) group_left (network_name)
  meraki_network_info
```

## Grafana Integration

Example queries for common dashboards:

### Device Status Overview
```promql
sum by (model) (meraki_device_up)
```

### Temperature Heatmap
```promql
# Drive the $network variable off network_id; join to meraki_network_info to
# pull the display name across (or label the variable from meraki_network_info)
meraki_mt_temperature_celsius{network_id="$network"}
  * on (network_id) group_left (network_name)
  meraki_network_info
```

### API Usage Rate
```promql
# Requests per second this exporter sends to the Meraki API
sum(rate(meraki_exporter_api_requests_total[5m]))

# Requests from every API client of the organization in the trailing hour (a gauge)
meraki_org_api_requests_count
```

## Next Steps

- Explore the [Complete Metrics Reference](metrics.md) for detailed metric information
- Learn about [Integration & Dashboards](../integration-dashboards.md) for visualization setup
- Set up [Deployment & Operations](../deployment-operations.md) for production monitoring
- Configure alerts using the examples in [Integration & Dashboards](../integration-dashboards.md)
