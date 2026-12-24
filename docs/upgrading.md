---
title: Upgrading
description: How to upgrade the Meraki Dashboard Exporter, the breaking changes to expect at 1.0 and 2.0, and where breaking metric and configuration changes are announced.
tags:
  - upgrade
  - migration
  - versioning
  - metrics
kind: guide
reader: operator
---

# Upgrading

Upgrading the exporter safely means checking a few things before and after each release; this page
covers those steps. It also documents the deliberate, one-time breaking changes made immediately
before **1.0**, so dashboards and alerts built against pre-1.0 metric names can be migrated cleanly.

If you only read one thing: the 1.0 release includes a **single, deliberate breaking sweep** of
metric names and labels. After 1.0, Stable metrics only change through the dual-publish
deprecation window in the [Metric Stability & Deprecation Policy](stability.md).

## How to upgrade

The exporter ships as a Docker image and a Helm chart, both published per release (see the
[Release Process](https://github.com/rknightion/meraki-dashboard-exporter/blob/main/contributing/release-process.md)). Upgrading is a matter of moving to the new
image tag.

1. **Read the [Changelog](changelog.md) first.** Every release's breaking changes, renames, and
   deprecations are listed there. Do this before bumping the tag - it is where breaking metric
   and configuration changes are announced (see [Where breaking changes are
   announced](#where-breaking-changes-are-announced)).
2. **Pin to a specific version tag**, not `:main` (which is a rolling edge build). Use the
   `vX.Y.Z` release tag for reproducible upgrades.
3. **Roll out to a non-production instance first** if you run one, scrape it, and confirm your
   dashboards and alert rules still resolve against the new metric surface.
4. **Apply the new tag to production.** The exporter is stateless (all state is derived from the
   Meraki API on each collection cycle), so a rolling restart is safe - there is no migration
   step or persistent store to convert.

!!! tip "Verify image signatures"
    Release images and charts are signed. See [Security](security.md) for how to verify
    signatures before deploying.

## Comparing API retries across an upgrade

If you monitor `meraki_exporter_api_retry_total`, include both `retry_reason` values.
Dashboard can report throttling in an HTTP 200 response body (`http_200_rate_limit`) or
return HTTP 429 (`http_429_rate_limit`). Older versions counted some HTTP 200 retries as
HTTP 429 and could miss errors on later pages. You may see fewer 429 retries and more 200
retries for the same traffic. The `endpoint` label identifies the SDK operation. For a paginated
request, the exporter retries only the affected page.

If Dashboard returns HTTP 200 with an error in the body, the exporter counts the response in
`meraki_exporter_api_requests_total{status_code="200"}` even for a request without pagination.
The corresponding `meraki_exporter_api_request_attempts_total` sample moves from
`status="exception"` to `status="200"`. You may see more requests for the same traffic.
HTTP 200 does not mean collection succeeded. Check the collector error counter for failures.

## Monitoring settings now take effect

`monitoring.max_consecutive_failures` and `monitoring.license_expiration_warning_days` are now
honoured. Earlier releases ignored both and used 5 and 30. The default of
`max_consecutive_failures` is now 5, matching that behaviour, where the reference used to say 10.
If you set either value, it now takes effect.

## Network filter scope

If the last matching network in an organisation disappears during collection, the device-model
and packet-capture totals now go absent instead of reporting whole-organisation values. Under an
active filter, wireless controller and RF profile rows that do not identify their network are no
longer published. Check alerts that use these series for how they handle missing data.

The help text for totals that ignore the network filter now says so. Their values, names and labels
are unchanged. See [Network Filter](deployment-operations.md#network-filter) for the scope of these
totals.

## Collector failure and backoff signals

If every client-list request fails, the clients collector now records a failed run instead of a
success. A run skipped because the organisation is in backoff also records a failure. Configuration,
Insight and MT sensor collection now respect global organisation backoff. Check your collector
failure alerts and investigate the underlying API error if they fire. See [Per-org backoff](troubleshooting.md#per-org-backoff-repeated-collection-skips-for-one-organization).

## MR SSID firewall fetch logs

If an L3 or L7 SSID firewall request returns HTTP 200 but the rules response is not a JSON
object, the exporter logs `API call failed` at error level instead of `API call completed` at
debug level. The request still counts as HTTP 200. The collector records one error and does
not publish a new rule count for that layer. If you alert on these logs, check the response
format rather than treating the message as a second request.

## Changes after 4.1.2

### The exporter's own metrics use the shared exporter names

The metrics about collectors now have the names that every exporter from this author uses, so one
dashboard and one alert can cover them all. Delivery over the OTLP metrics bridge uses
OpenTelemetry's own exporter metrics. Metrics about Meraki devices, networks and organisations keep
their names. There is no release with both names, so update dashboards and alerts with the upgrade.

| Old Prometheus name | New Prometheus name | New OTLP name |
|---|---|---|
| `meraki_exporter_collector_success_timestamp_seconds` | `io_m7kni_exporter_collector_last_success_timestamp_seconds` | `io.m7kni.exporter.collector.last_success.timestamp` |
| `meraki_exporter_collector_duration_seconds` | `io_m7kni_exporter_collector_duration_seconds` | `io.m7kni.exporter.collector.duration` |
| `meraki_exporter_collector_errors_total` | `io_m7kni_exporter_collector_errors_total` | `io.m7kni.exporter.collector.errors` |
| `meraki_exporter_collection_errors_total` | `io_m7kni_exporter_collector_duration_seconds_count{error_type!=""}` | `io.m7kni.exporter.collector.duration` with `error.type` |
| label `collector` | label `io_m7kni_exporter_collector_name` | attribute `io.m7kni.exporter.collector.name` |
| `meraki_exporter_otlp_metrics_exports_total{status}` | `otel_sdk_exporter_operation_duration_seconds_count{error_type}` | `otel.sdk.exporter.operation.duration` |
| `meraki_exporter_otlp_metrics_points_exported_total` | `otel_sdk_exporter_metric_data_point_exported_total{error_type=""}` | `otel.sdk.exporter.metric_data_point.exported` |

The old OTLP names were the same as the old Prometheus names. The label changes on every metric that
had it, so that they still join: `meraki_exporter_collections_active`,
`meraki_exporter_collector_cadence_seconds`, `meraki_exporter_collector_failure_streak`,
`meraki_exporter_collector_api_calls_total`, `meraki_exporter_collector_start_offset_seconds`,
`meraki_exporter_collection_smoothing_window_seconds`,
`meraki_exporter_collection_utilization_ratio`, `meraki_exporter_collection_errors_expired_total`
and `meraki_exporter_expiration_tracked_metrics`. The recorded series
`meraki:collector_errors:rate5m` and `meraki:collector_duration_seconds:p95` carry the new label
too. Check your own `by (...)` and `on(...)` clauses, alert routes and silences.

These also behave differently:

- The duration now covers failed runs as well. A failed run carries `error_type`, and a successful
  one has it empty. Add `error_type=""` to a query that should count successful runs only.
- A run that goes over `collectors.collector_timeout` now also adds one `TimeoutError` to the error
  counter, so `MerakiCollectorErrorsHigh` can fire for it.
- `meraki_exporter_otlp_metrics_last_success_timestamp_seconds` is absent until the first successful
  export. It used to read `0`.

### The collector API call counter counts each call once

`meraki_exporter_collector_api_calls_total` now goes up by one for each Meraki API call, under that
call's own operation name in `endpoint`.

- Its rate drops for operations that were counted twice, such as
  `getOrganizationSummaryTopClientsByUsage`, and for per-network appliance calls that were counted
  when they were not due.
- Reading devices or licences from the inventory cache no longer counts. A cache miss counts against
  the collector whose run caused it, so `getOrganizations`, `getOrganizationNetworks` and
  `getOrganizationDevicesAvailabilities` now appear.
- Some calls that were left out or counted under another name now have their own series, such as
  `getOrganizationSamlIdps`.

A paginated or retried call still counts once. `meraki_exporter_api_requests_total` counts every page
and retry, and has not changed. The supplied dashboards and alerts do not read the collector counter.
Check your own queries and thresholds.

### Organisation metrics follow the latest answer

- A device model, application category, licence state, Early Access opt-in or leaderboard row that is
  no longer in Meraki's answer now goes absent at once. It used to keep its last value until it
  expired.
- A usage, count or adaptive policy figure that Meraki leaves out is now absent, also when an earlier
  answer had it. It used to read `0`.
- When one of the three top usage requests fails, the other two leaderboards are still published.
- `meraki_org_top_client_usage_total_bytes` and `meraki_org_webhook_deliveries_count` now leave out
  the networks that the network filter excludes, and so do the webhook delivery log records.
  Deliveries that name no network still count.
- `meraki_org_networks`, `meraki_org_packetcaptures` and `meraki_org_packetcaptures_remaining` now
  expire like every other series.

### API requests are published by operation

The new gauge `meraki_org_api_requests_by_operation` counts the API requests of the last hour by Meraki
operation (`endpoint`) and HTTP status code (`status_code`), for every application that uses the
organisation's API. The exporter already read this log and did not publish it, so it sends no extra
requests. The 20 busiest operations are named and the rest are counted as `other`. A series goes absent
when its operation is no longer in the log, or no longer among the 20.

### Early Access opt-ins follow the scheduler

The Early Access request used to be sent on every organisation run, in every collection profile. It now
has the endpoint group `org_early_access`, with an interval of 900 seconds and the priority of
configuration data. The `availability` and `standard` profiles no longer collect it, so
`meraki_org_has_beta_api` and the supplied alert `MerakiOrgHasBetaAPIRiskFlag` need the `full` profile.

### Organisation failures are reported

An endpoint that answers 402 or 404 no longer adds to `io_m7kni_exporter_collector_errors_total` or
sets `meraki_exporter_org_collection_status` to `0`. The counter now also covers a failed API usage or
client overview request, and a configuration template or adaptive policy answer that cannot be read.

A failed licence request used to look like a success. It now counts as an error and sets the status to
`0`. A run in which every request was refused used to move the last success time, and now fails. An
organisation without the licensing model (400, 402 or 404) is still left out quietly.

### Meraki Insight series follow the documented buckets

- Application health now comes from the most recent complete five-minute bucket. The bucket that is
  still filling is ignored. A reading that the bucket does not have goes absent at once.
- A renamed application keeps one info series, with its new name.
- An organisation without an Insight licence adds no collector errors.
- A run that cannot read any application list now fails, and health that could not be read is tried
  again early.

## Changes after 3.0.0

### Switch port collection with a custom SDK

If you use a Meraki SDK without the organisation-wide switch port status or usage endpoints,
install the exporter's pinned SDK dependency. The exporter no longer automatically falls back to
per-switch requests when those endpoints are unavailable, so the affected port metrics fail to
refresh. You can instead select per-switch collection, which increases API requests; see
[Scaling Guide](scaling-guide.md#cutting-api-demand).

### Tagged image build information

Tagged images now report the release version without its leading `v` and the commit checked out
for that tag in their build information. Image tags themselves are unchanged. Queries matching the
previous version label with its `v` prefix need to use the version without it for new images.

### Per-collector cardinality setting removed

The former `monitoring.max_cardinality_per_collector` setting never enforced a cap and has been
removed. Its environment variable is ignored with a startup warning; the old Helm key is ignored.
Configure `MERAKI_EXPORTER_CARDINALITY__MAX_SERIES_PER_FAMILY` and
`MERAKI_EXPORTER_CARDINALITY__ACTION` instead. The replacement threshold is per metric family,
not per collector, and the old value is not migrated automatically. `warn` preserves series;
`drop` sheds the oldest tracked series. The cardinality counter rises in both modes.

### Built-in API documentation removed

The built-in `/docs`, `/redoc`, `/openapi.json` and `/docs/oauth2-redirect` routes are no longer
served, regardless of UI or token settings. Use the published documentation instead.

### Batch fan-outs are capped at `api.concurrency_limit`

The batch fan-outs in the device, network health, alerts, clients and config collectors now honour
`api.concurrency_limit`. Earlier releases started a whole batch (`api.device_batch_size`, 20 by
default, or `api.network_batch_size`, 30 by default) at once and ignored the setting there, so
lowering it only reduced how many collectors were admitted. At the shipped default of 5, up to 5
items of a batch are now in flight instead of up to 20 or 30. The client-side rate limiter still
paces request starts, so at normal latency throughput is about the same, but a large fan-out takes
longer when calls are slow. A deployment that relied on 20 or 30 items in flight should raise
`api.concurrency_limit` together with `api.executor_workers`, because collector admission is
`api.executor_workers // api.concurrency_limit`.

### Paginated fetches are paced and counted per page

A paginated Meraki API fetch is now one request per page everywhere the exporter accounts for it.
Each page takes its own rate-limiter token and counts as one attempt in
`meraki_exporter_api_requests_total` and `meraki_exporter_api_request_attempts_total`. Earlier
releases counted a whole paginated fetch as one attempt, however many pages it had, so both counters
now rise faster for the same work, most on large organisations. The new numbers match the requests
Meraki counts against the organisation's rate limit. No metric or label is renamed.

A 429 on one page now retries only that page and keeps the pages already fetched; earlier releases
restarted the fetch from page 1. Review any alert or panel that compares these counters with a fixed
request budget or with values recorded before the upgrade.

### Fixed scheduler mode no longer sheds groups

`scheduler.mode=fixed` now runs every registered endpoint group at its declared floor or pin. It no
longer sheds priority 3 and 4 groups when demand exceeds the budget target, and their series no
longer expire for that reason. `meraki_exporter_scheduler_over_budget` still reports the condition.
A fixed-mode deployment that is over budget now sends more requests and relies on the rate limiter
to pace them. Adaptive mode is unchanged.

### A device with no availability row is no longer reported offline

When the organisation availability response has no row for a device in the inventory, or its row
has no status, the exporter used to write `meraki_device_up` 0 and
`meraki_device_status_info{status="offline"}` for it. It now skips that device for the cycle: the
two series keep their last value and expire at their TTL. An empty or partial response therefore no
longer reads as every missing device going down at once. A device with an explicit `online`,
`alerting`, `offline` or `dormant` row is reported exactly as before. A device the API stops
listing now goes absent instead of reading 0, so an alert written only as `meraki_device_up == 0`
does not fire for it. If that case matters, alert on absence as well, for example with `absent()`
or a staleness rule.

### Network PoE totals need a reading

`meraki_ms_poe_network_total_energy_joules` used to read `0` for every network with a switch when
the port usage request failed or port metrics were switched off. The series is now absent until at
least one switch in the network has an energy reading. The total includes only switches with a
reading, so it can be incomplete if a switch could not be read. It is withheld when a switch answers
without the reading of a port that draws power.

### Failed SAML and change log requests no longer read as 0

`meraki_org_saml_enabled`, `meraki_org_saml_idps` and `meraki_org_configuration_changes_count` used
to read `0` when Meraki answered their request with a 400 or 404. A failed request now leaves the
affected series absent if it has never been collected, or at its last value until it expires. The
failure is counted in `io_m7kni_exporter_collector_errors_total`. When the SAML settings request
succeeds but the identity provider request fails, the enabled series is still refreshed. Login
security and change log series also expire when their requests keep failing, instead of holding the
last value until a restart.

### More failures reach the collector error counter

`io_m7kni_exporter_collector_errors_total` now also counts failed wireless, switch and device memory
requests that were only logged before. An endpoint that answers 402 or 404 adds nothing here, so
`error_type="api_not_available"` no longer appears. An alert answer the exporter cannot read counts
as `unknown` and counts against the health of the organisation. The
collector error alert can fire for failures it used to miss. The same now holds for the wireless
power mode, RF profile, wireless controller, packet loss, signal quality and client log requests.

### Wireless series without a reading are absent

A field that Meraki leaves out or sends as null used to be read as `0`, or stopped every later access
point in the same response. The series is now absent and the other access points are still read. This
affects the client count, the connection steps, the AC and PoE flags, the SSID usage figures and the
lost packet totals.

### Wireless link aggregation comes from the access point

`meraki_mr_aggregation_enabled` was always `0` and `meraki_mr_aggregation_speed_mbps` was never
published, because the exporter looked for the setting on each port. Both now follow the access
point's own `aggregation` field. They are absent for Catalyst access points, which send no value.

### Lost packet totals return to 0

`meraki_mr_packets_lost_count` and `meraki_mr_network_packets_lost_count` used to keep their last
value after the loss stopped. They now read `0` for a window without loss.

### A changed wireless state replaces the old series

`meraki_mr_power_info`, `meraki_mr_port_poe_info`, `meraki_mr_port_link_negotiation_info`,
`meraki_mr_power_mode`, `meraki_mr_rf_profile_info` and `meraki_mr_wireless_controller_info` used to
show the old and the new state together until the old series expired. The old series now goes in the
same pass. The same holds for `meraki_mg_uplink_status_info`, `meraki_mg_serving_cell_info`,
`meraki_mg_esim_info`, `meraki_mg_esim_active` and `meraki_mg_ha_role`.

### A switch state that ended leaves at once

These series used to stay at `1` for up to their lifetime after the state had ended, or beside the
series of the new state. They now go in the pass that no longer reports the state:

- `meraki_ms_port_error_active`, `meraki_ms_port_warning_active`, `meraki_ms_port_8021x_active` and
  `meraki_ms_port_neighbor_present`
- `meraki_ms_power_supply_status`
- `meraki_ms_link_aggregation_member`, `meraki_ms_stack_members` and
  `meraki_ms_stack_member_status`

### A missing switch reading is not a zero

A port count, packet counter, client count or energy reading that Meraki leaves out or sends as null
has no series. It used to be `0`, or it stopped the rest of that switch, organisation or network from
being read. This covers `meraki_ms_ports_*`, `meraki_ms_port_packets_*` and, when switches are read one
by one, `meraki_ms_port_client_count` and `meraki_ms_poe_port_energy_joules`.

When a port that draws power has no energy reading, the total of its switch and of its network is
unknown. `meraki_ms_poe_total_energy_joules`, `meraki_ms_power_usage_watts` and
`meraki_ms_poe_network_total_energy_joules` then keep their last value for its lifetime, and are absent
after that.

### No switch request for an organisation without switches

The port overview and the PoE draw history are requested only where there is a switch. An organisation
without one no longer has `meraki_ms_ports_active` and `meraki_ms_ports_inactive` at `0`.

### Client metrics follow the documented responses

- `meraki_client_usage_total_bytes` is what the client sent and received when Meraki sends no total. It
  used to be `0` in that case.
- A client count by SSID, VLAN or capability goes when its last client has gone. It used to keep its
  last value until its lifetime passed, and still does when a client limit cut the list.
- One null field no longer drops every client of the network. The reading that is null has no series,
  and neither has a field that the organisation's client overview leaves out.
- A refused client request counts under its own `error_type`. Every one used to be `api_client_error`.
- When every application or signal quality request of a network fails, they are tried again after the
  next client list.

### Cellular gateway series follow the documented responses

`meraki_mg_cellular_bands` and `meraki_mg_serving_cell_info` were never published, because the exporter read
fields that Meraki does not send. Both now appear for every cellular gateway that reports them. The
`provider` label of `meraki_mg_esim_info` now carries the provider of the activated profile.
`meraki_mg_uplink_roaming` and `meraki_mg_esim_active` used to read `0` when Meraki did not say, and
are now absent in that case. A failed band or cell request now counts as a failure of the
`mg_cellular_config` endpoint group and is tried again sooner.

### Air Marshal threat types are counted

`meraki_mr_air_marshal_bssids_by_threat_type_count` was always `0`. It now follows the threat types
Meraki reports. A BSSID whose SSID has two types is counted under both, so do not add them up.

### Network health errors follow the HTTP status

A network health request that is refused with a 402 no longer counts as a collector error. A failed
channel utilisation request, and a refusal such as a 403 whose text happened to mention 400 or 404,
now do.

### Sensor failures are reported

A failed sensor readings request no longer stops the gateway connection request, so
`meraki_mt_gateway_rssi` stays current. A sensor alert run in which every request failed used to
count as a success. It now counts as a failed run, and an endpoint group whose requests all failed
is tried again sooner. `meraki_mt_water_detected` used to read `0` when a reading carried no value,
and now keeps its last value until it expires.

### Appliance and camera states replace the old series

`meraki_mx_uplink_info`, `meraki_mx_ha_mode`, `meraki_mx_vpn_site_to_site_mode`, `meraki_mx_ids_mode`,
`meraki_mx_ids_ruleset`, `meraki_mv_zone_info`, `meraki_mv_quality_retention_info` and
`meraki_mv_onboarding_status` used to show the old and the new state together until the old series
expired. The old series now goes in the same pass, and so does the name of a removed camera zone.

### Appliance and camera series without a reading are absent

A field that Meraki leaves out used to be read as `0`. The series is now absent. This affects
`meraki_mx_vpn_peer_status`, `meraki_mx_ha_enabled`, `meraki_mx_malware_protection_enabled`,
`meraki_mv_people_count`, `meraki_mv_sense_enabled` and the motion retention, audio recording and
restricted bandwidth flags of a camera. `meraki_mx_firewall_default_policy` is absent when the rule
list does not end with the default rule. It used to show the policy of the last user rule. The
documented camera onboarding status `pending onboarding` is no longer reported as `other`.

### Appliance requests fail one by one

A failed appliance request no longer stops the other requests of its group. A failed layer 3 rule
request, for example, leaves the layer 7 rule count current. Each failed request adds one to
`io_m7kni_exporter_collector_errors_total`, so several failures in one group now add more than one.
A site-to-site VPN settings run in which every request failed now counts as a failure of the
`mx_vpn_config` endpoint group.

`meraki_exporter_scheduler_group_success_timestamp_seconds` now has a series for `mx_performance`,
`mx_dhcp_subnets`, `mx_firewall_config`, `mx_security_config`, `mx_nat_config`, `mx_vlan_config` and
`mx_appliance_settings`. The stale endpoint group alert can now fire for these groups.

## Changes after 2.3.0

Device-down alerts no longer fire for devices Meraki reports as dormant or alerting. To alert on
alerting devices, add a separate rule using `meraki_device_status_info{status="alerting"}`. The
rules match status and up series by job, instance, organization and serial, so a relay must preserve
matching job and instance labels for both metrics. The poll rule needs an offline status; the
webhook rule can still fire before the next status poll, including when status is missing. The
Grafana mirror selects only the `meraki_dashboard` job; the chart and example retain their existing
unscoped job selectors.

The following previously accepted configurations now prevent startup:

- Set `MERAKI_EXPORTER_API__MAX_RETRIES` to at least 1. A value of 1 makes a single SDK attempt.
- Remove any zero legacy interval pin or give it a positive value.
- When the webhook receiver requires a secret, set `MERAKI_EXPORTER_WEBHOOKS__SHARED_SECRET`.

`prometheusRule.job` now defaults to the release's Service name and is matched as a regular
expression. If a static scrape configuration uses another job name and relied on the old default
`meraki-dashboard-exporter`, set `prometheusRule.job` to match that job.

### Helm chart Ingress routes only the webhook receiver

The chart's default `ingress.hosts` rule now routes `/api/webhooks/meraki` (`Prefix`) instead of
`/`. Enabling the Ingress for webhook delivery no longer publishes the unauthenticated web UI,
`/status`, `/config`, `/clients` or `/metrics` on the Ingress host. A values file that sets its own
`ingress.hosts` list is unaffected, because Helm replaces the list whole. If you relied on the old
default to reach other pages through the Ingress, list those paths explicitly. `server.api_token`
gates `/status`, `/config`, `/clients` and the cardinality pages, but `/` and `/metrics` stay open
(see [Security](security.md#endpoint-exposure-threat-model)).

### Organisation usage gauges were about 1000 times too small

The organisation summary and overview endpoints report usage in megabytes, but six gauges converted
it as kilobytes. These now read about 1050 times higher (the megabyte change below included), and
match the Meraki dashboard:

- `meraki_org_top_client_usage_total_bytes`, `meraki_org_top_ssid_usage_total_bytes` and
  `meraki_org_top_manufacturer_usage_total_bytes`
- `meraki_org_usage_total_bytes`, `meraki_org_usage_downstream_bytes` and
  `meraki_org_usage_upstream_bytes`

Rescale any dashboard, alert threshold or recorded history that used the old values.

### Webhook `alert_type` label values are now vendor alert type ids

The webhook receiver now classifies each delivery on `alertTypeId`, the vendor's stable id, and
falls back to `alertType` only when the id is absent or empty. The `alert_type` label on the six
`meraki_webhook_*` counters and the duration histogram, and `events_by_type` on `/status`, now
carry vendor ids such as `stopped_reporting`, `motion_alert` and `port_disconnected`. Earlier
releases mostly recorded `other`, because real deliveries put display text in `alertType`. Values
such as `device_down`, `motion_detected` and `port_down` no longer occur, and an id outside the
vendor catalogue buckets to `other`. No metric or label name changes. If you query these series
by `alert_type`, update the matcher. No bundled dashboard selects a `meraki_webhook_*` series.

### Usage gauges use Meraki's binary kilobyte and megabyte

Meraki reports usage in binary units: its kilobyte is 1024 bytes and its megabyte is 1024 kilobytes.
The exporter converted with 1000 and 1,000,000, so every usage gauge in bytes read low against the
dashboard. They now match it:

- From kilobytes, 2.4% higher: `meraki_client_usage_*_bytes`, `meraki_client_application_usage_*_bytes`,
  `meraki_ms_port_usage_bytes` and `meraki_mx_vpn_usage_*_bytes`.
- From megabytes, 4.9% higher: `meraki_mr_ssid_usage_*_bytes`, `meraki_org_application_usage_*_bytes`,
  and the six organisation gauges above.

Thresholds set close to a boundary may need a small nudge. Rates (`*_bytes_per_second`) and device
memory are unchanged.

### VPN usage covers 20 minutes

`meraki_mx_vpn_usage_sent_bytes` and `meraki_mx_vpn_usage_recv_bytes` now cover the last 20 minutes,
not 15. Meraki builds these figures from 20-minute aggregates and may report 0 for a shorter window.
The same request supplies the VPN latency, loss, jitter and MOS averages, so they cover 20 minutes
too. Expect usage values about a third higher for steady traffic, and adjust any threshold on them.

## Changes at 2.0

### Configuration compatibility changes

Review these settings before deploying 2.0; several configurations accepted by 1.0.2 are now
refused or behave differently:

- `meraki.api_base_url` must use HTTPS. Local HTTP mock endpoints and plaintext proxies are no
  longer accepted.
- A base URL outside the built-in Meraki regional URL set requires
  `meraki.allow_custom_api_base_url=true`. Corporate proxies and egress gateways must opt in and
  must still expose an HTTPS URL.
- `collectors.collector_timeout` must be at least `api.per_fetch_deadline_seconds`; values from
  30 through 119 seconds therefore fail with the shipped 120-second fetch deadline.
- Disabling every collector is refused. This also means a webhook-receiver-only deployment must
  leave at least one collector enabled.
- An active `network_filter` that resolves successfully to no networks is refused.
- Enabling the webhook receiver with `webhooks.require_secret=false` is refused unless
  `webhooks.allow_insecure=true` explicitly acknowledges the unauthenticated configuration. The
  recommended action is to configure `webhooks.shared_secret` and keep secret validation enabled.
- `api.rate_limit_burst` now defaults to 10 instead of 20.
- The effective global collector concurrency may be lower than
  `collectors.max_concurrent_collectors` because it is bounded by SDK executor capacity. With the
  shipped `api.executor_workers=10` and `api.concurrency_limit=5`, the effective cap is 2.
- The two control POST endpoints require `server.api_token`, as detailed below.

In adaptive scheduler mode, an unset collection profile continues to collect the full endpoint-group
surface while the solved `full` plan fits the effective API-budget target. Above that
shape-aware threshold, startup refuses to proceed until
`MERAKI_EXPORTER_COLLECTORS__PROFILE` is set explicitly to `availability` (priority 1), `standard`
(priorities 1–3), or `full` (all priorities). The error reports the estimated demand and budget
target. The selected profile is then solved honestly: if it still exceeds budget, priorities 1 and 2
keep their volatility floors while lower-priority groups are shed, and
`meraki_exporter_scheduler_over_budget` remains alertable. Fixed scheduler mode never applies this
adaptive profile-selection gate.

The API client also strips its `Authorization` header on every cross-origin redirect, including
when a custom API base URL was explicitly allowed. Proxies must complete authenticated redirects
without forwarding the Meraki credential to a different origin.

### Control API now requires an API token (BREAKING)

The manual **Run Now** and **Clear DNS Cache** controls, and their POST endpoints
(`/api/collectors/trigger` and `/api/clients/clear-dns-cache`), now fail closed when
`server.api_token` is unset. Tokenless requests return HTTP 401 and the UI controls are disabled
with a configuration tooltip. Configure `MERAKI_EXPORTER_SERVER__API_TOKEN` and have API clients
or the authenticating reverse proxy supply `Authorization: Bearer <token>`. There is no
unauthenticated compatibility flag. `/metrics`, `/health`, and `/ready` are unchanged.

### Startup configuration validation

The exporter now adds six deterministic configuration refusals before serving: a non-HTTPS API base
URL, a custom API base URL without the explicit opt-in, an active Network Filter that successfully
resolves to zero networks, no effective enabled collectors, a
`MERAKI_EXPORTER_COLLECTORS__COLLECTOR_TIMEOUT` lower than
`MERAKI_EXPORTER_API__PER_FETCH_DEADLINE_SECONDS`, or an invalid profile value. Each error names the
setting to correct.
Temporary Meraki API failures during startup verification do not abort the process; collection
loops continue and retry when the API recovers.

### Network filtering and collected series

`NetworkFilter` is now applied before switch port and power data is emitted. If a switch's network
is excluded, its `meraki_ms_port_*` and `meraki_ms_power_*` series disappear after upgrading; this
is the intended correction. Update alerts or dashboards that previously depended on those leaked
series, or include the network in the filter. Network inventory, device collection, and endpoint
group cost calculations now use the same filtered network set.

### Self-observability metric semantics

- `meraki_exporter_api_requests_total{endpoint,method,status_code}` counts outbound SDK request
  **attempts**, including retries. `method` is derived from the SDK operation. `status_code` contains
  HTTP status values only; calls that fail without an HTTP response are represented by
  `meraki_exporter_api_request_attempts_total{operation,status="exception"}` instead of placing an
  exception name in `status_code`. A facade-owned 429 retry increments
  `meraki_exporter_api_retry_total` once per retry.
- Endpoint-group last-success and scheduler-run state advance only after the owning endpoint group
  succeeds. A group with no applicable work is neither a success nor an endpoint failure, while an
  attempted group with no explicit success remains fail-closed. This can make old false-success
  timestamps stop advancing.
- The shared task-admission metrics `meraki_exporter_tasks_active`,
  `meraki_exporter_tasks_pending`, `meraki_exporter_task_queue_wait_seconds`, and
  `meraki_exporter_task_expired_before_start_total` use bounded `phase` values:
  `collector_admission` for whole collector runs and `task_group` for bounded child work. They
  describe exporter scheduling pressure, not Meraki endpoint failures.
- Reverse-DNS timeouts increment `meraki_exporter_client_dns_lookups_timeout_total`; other resolver
  failures increment `meraki_exporter_client_dns_lookups_failed_total`, never both for one lookup.
  `meraki_exporter_client_dns_queue_depth` is the peak producer backlog from the most recently
  started completed batch, with overlapping older batches prevented from overwriting newer data.

`meraki_exporter_cardinality_product_series` now counts only `meraki_*` product-data samples.
Exporter instrumentation and Python/process runtime samples move to the new
`meraki_exporter_cardinality_exporter_series` bucket; the cardinality monitor's own samples remain
in `meraki_exporter_cardinality_self_series`. The three buckets still reconcile exactly to
`meraki_exporter_cardinality_exposed_series` and the compatibility alias
`meraki_exporter_total_series`.

Webhook metrics now separate authenticated deliveries from unique accepted alerts:
`meraki_webhook_delivery_attempts_total` includes Meraki retries,
`meraki_webhook_unique_alerts_total` counts first acceptance, and
`meraki_webhook_replays_rejected_total` counts TTL-cache duplicates. Deliveries outside the
configured freshness window are acknowledged without applying device state and increment
`meraki_webhook_stale_rejected_total`. The bounded replay cache is per process, so deduplication is
not shared between replicas or retained across restarts.

## Breaking changes at 1.0

The 1.0 release carries a **one-time, pre-1.0 breaking sweep**. This churn is explicitly
permitted by, and described in, the [Metric Stability & Deprecation
Policy](stability.md#one-time-pre-10-sweep) - it happens exactly once so that the disruptive
renames land before the compatibility promise takes effect, rather than trickling out afterwards.

### Metric name and unit renames

Metric names were corrected so that suffixes and units are consistent and base-SI:

- `_total` suffixes now denote **only** true monotonic counters. Windowed and snapshot gauges
  that previously carried `_total` were renamed to `_count` or bare-plural forms, with any
  measurement window documented in the metric's `# HELP`.
- Non-base units were converted to base-SI (`bytes`, `seconds`, `joules`). The only retained
  non-base units are the documented exceptions that carry their unit in the name: device memory
  in KiB (binary `×1024`), link speed as `_mbps`, and the radio-native `_mhz` / `_dbm` units.
- `_percent` and other unit suffixes were standardised.

The authoritative, per-metric list of current names, labels, and units is the generated
[Complete Metrics Reference](metrics/metrics.md). Diff your dashboard and alert queries against
it after upgrading.

### Mutable name labels moved to `_info` join metrics

Mutable, human-readable **name** labels - `org_name`, `network_name`, device `name`,
`port_name`, `description`, `hostname`, and similar - were **dropped from numeric metric
series** and moved onto id-keyed `*_info` join metrics. Per-client series were reduced to
ID-only.

This was done because a rename (of an org, network, or port) would otherwise change the label
set of every affected series, starting a *new* Prometheus time series and orphaning the old one -
breaking `rate()` / `increase()` continuity. Keying numeric series by the stable **ID** and
carrying the mutable name on a separate `_info` metric means a rename touches exactly one info
series instead of the whole fleet.

**What you must change:** any query or dashboard panel that selected or displayed a name label
directly off a numeric series. Join to the info metric on the ID to pull the name back in:

```promql
meraki_device_up
  * on (serial) group_left (name)
  meraki_device_status_info
```

The same pattern applies to organizations (`on (org_id) group_left (org_name) meraki_org_info`)
and to clients (join to `meraki_client_info`). The info carriers are `meraki_org_info`,
`meraki_device_status_info`, `meraki_network_info`, `meraki_ms_port_info`, `meraki_mv_zone_info`,
and `meraki_client_info`. Full detail is in the stability policy's [Name labels are not part of
numeric series](stability.md#name-labels-are-not-part-of-numeric-series) section.

### Single-org deployment contract (BREAKING)

**From 1.0, each exporter instance polls exactly one Meraki organization (1 poller = 1 org).**
This is a deliberate breaking change: it makes each instance's rate-limit budget, inventory cache,
and metric cardinality well-defined and scoped to a single organization, so per-instance capacity
can be reasoned about.

How the organization is resolved at startup:

- **`MERAKI_EXPORTER_MERAKI__ORG_ID` set** - the exporter polls that organization. This is the
  recommended production configuration.
- **`org_id` unset and the API key sees exactly one organization** - that organization is
  **auto-selected** and the exporter starts normally, so a single-org key needs no `org_id`.
- **`org_id` unset and the API key sees several organizations** - the exporter **fails fast at
  startup** (it aborts before serving) with an error listing the visible organizations and telling
  you to set `MERAKI_EXPORTER_MERAKI__ORG_ID` to one of them.

**What changed:** previously an unset `org_id` caused the exporter to discover and poll *every*
organization the API key could see. That multi-org polling behaviour is gone. If you relied on a
single instance covering multiple organizations, split it into **one instance per organization**
(shard by org). See the [Scaling Guide](scaling-guide.md) for shard-by-org / HA recipes and the
Helm chart's multi-instance example (`charts/meraki-dashboard-exporter`) for running one release
per organization, and the [Configuration](config.md) reference for the `org_id` key.

## Where breaking changes are announced

Breaking metric and configuration changes are announced in the [Changelog](changelog.md), which
is generated from Conventional Commits by release-please (see the [Release
Process](https://github.com/rknightion/meraki-dashboard-exporter/blob/main/contributing/release-process.md)).

The configuration refusals that arrived in 2.0.0 are listed under [Changes at 2.0](#changes-at-20)
on this page; the 2.0.0 changelog entry does not carry them.

The conventions the project follows so you can spot them:

- **Breaking changes** are flagged with a `!` in the commit type (e.g. `feat(metrics)!: ...`) or
  a `BREAKING CHANGE:` footer. These surface as a dedicated breaking-changes section in the
  changelog for that release and drive the semantic-version bump.
- **Metric deprecations and removals** are called out in the changelog and follow the
  dual-publish deprecation window described in the [Metric Stability & Deprecation
  Policy](stability.md#post-10-rename-deprecation-process): a Stable metric is emitted under both
  the old and new name for at least one full minor release before the old name is removed in a
  new major version, and the old metric's `# HELP` is prefixed with a `DEPRECATED:` note naming
  the replacement.

Always read the changelog entry for the version you are moving to before upgrading production.
