---
title: Troubleshooting
description: Symptom-driven checks and fixes for common Meraki Dashboard Exporter problems - auth errors, empty metrics, readiness, backoff, rate limits, cardinality, and webhooks.
tags:
  - troubleshooting
  - operations
kind: guide
reader: operator
---

# Troubleshooting

A symptom -> check -> fix decision tree for the most common problems operators hit in
production. Each check references a real endpoint, log line, or metric so you can confirm the
diagnosis before applying the fix. For the full endpoint list see [HTTP
Endpoints](reference/endpoints.md); for every config key see [Configuration](config.md).

Start here for a quick overall picture, before diving into a specific symptom below:

```bash
curl -s http://<host>:9099/health   # liveness: process is not wedged
curl -s http://<host>:9099/ready    # readiness: every priority<=3 collector has completed once
curl -s http://<host>:9099/status   # self-health dashboard: auth, backoff, staleness, rate limits
curl -s http://<host>:9099/config   # redacted effective configuration
```

## 401/403 errors (bad API key or org API access disabled)

**Symptom:** the exporter starts, but collectors fail immediately and no metrics ever populate,
or `/status` shows `authenticated: false`.

**Check:**

- `curl -s 'http://<host>:9099/status?format=json' | jq '.api_health.authenticated'` - this reflects
  inventory requests: it is `true` after a response without an API error, `false` after an HTTP
  401, and `null` if neither has been observed. An error in a response body does not set it to `true`.
- Run an offline config check plus a live auth probe:
  ```bash
  PYTHONPATH=src uv run --locked python -m meraki_dashboard_exporter --check --probe
  ```
  This calls `getOrganizations` once and prints `Auth probe: OK` or `Auth probe: FAILED`
  (non-zero exit on failure) without starting the scheduler.
- Errors surfaced from collectors are categorized by HTTP status: `401`/`403`/`400`/`405`/`406`
  all bucket to the same client-error category (see `core/error_handling.py`'s
  `categorize_error`), so a 403 (e.g. "organization API access is not enabled" for a given org)
  looks the same in logs as a bad key - check the log line's `error` field for the actual message
  and status code.

**Fix:**

- Confirm `MERAKI_EXPORTER_MERAKI__API_KEY` is set and correct (regenerate it in the Meraki
  Dashboard under **Organization > Settings > Dashboard API access** if unsure).
- Confirm the organization has API access **enabled** (same Dashboard settings page) - a valid key
  against an org with API access disabled returns 403 for that org specifically, while other orgs
  visible to the same key may still work.
- If you scope to a single org via `MERAKI_EXPORTER_MERAKI__ORG_ID`, confirm that ID is one the key
  can actually see (`--check --probe` will fail if not).

## NetworkFilter resolves to zero networks

**Symptom:** the exporter runs, but a network (or every network) you expect never shows up in
metrics.

**Check:**

- Log line, one per affected organization: `"Network filter resolved to zero networks for
  organization"` (with `org_id`, `org_name`, `total_networks_in_org`, and `configured_filter`
  fields) - emitted by `CollectorManager._validate_network_filter()` at startup.
- The **Network Filter** section of `/status` shows active rules and per-organisation total and
  included counts. When the filter is active, it marks organisations with zero included networks
  and warns when all recorded organisations have zero included networks. The same state is available in
  `curl -s 'http://<host>:9099/status?format=json' | jq '.network_filter'`.

**Important nuance:** this only **fails startup** (raises and exits) if the filter resolves to
**zero networks across every configured organization** - a multi-org deployment where the filter
legitimately excludes all networks in one org but matches networks in another will log the ERROR
per-org and keep running, not crash. If you expected a hard failure and didn't get one, check
whether another org in scope still resolved networks.

**Fix:**

- Review the `MERAKI_EXPORTER_NETWORK_FILTER__*` settings (`include_names`/`exclude_names`,
  `include_ids`/`exclude_ids`, `include_tags`/`exclude_tags`) in [Configuration](config.md) - a
  typo'd network name glob or tag is the most common cause.
- The logged `total_networks_in_org` (the **unfiltered** count) vs. the resolved count tells you
  whether the org has any networks at all, or whether the filter is the problem.

## Empty `/metrics`

**Symptom:** `curl http://<host>:9099/metrics` returns 200 but with few or no `meraki_*` series.

**Check, in order:**

1. `/health` - if this returns 503, the liveness dead-man switch has tripped (no collector has
   succeeded within the configured staleness threshold); check logs for the `"Liveness dead-man
   switch tripped"` line and its `reason` field.
2. `/ready` - if this returns 503, not every collector owning an enabled priority-<=3 endpoint
   group has completed a first successful run yet (see the readiness-gating section below) -
   this is expected for the first ~60-300s after startup, not necessarily a problem.
3. `/status` - check `collectors[].total_runs` and `collectors[].total_failures` per collector,
   and `api_health.authenticated`.
4. Confirm the scrape target is hitting `/metrics` (not `/` or `/status`) and that no reverse proxy
   is stripping the response body.

**Fix:** almost always one of - not enough time has passed since startup (wait for `/ready`), the
401/403 case above, or every organization is currently backed off (see below).

## Readiness gating: `/ready` excludes config-only (priority-4) collectors

**Symptom:** `/ready` returns 200 well before configuration/inventory metrics (e.g. licensing,
firmware) appear in `/metrics`, or a Kubernetes rollout proceeds past the readiness gate while
that slower-cadence data is still empty.

**This is expected behaviour, not a bug.** Per `app.py`'s `/ready` handler:

> Returns 503 until every collector owning an enabled priority-<=3 endpoint group has completed a
> successful run. Config-only collectors (all priority-4 groups, e.g. `ConfigCollector`) are
> excluded so readiness probes aren't blocked waiting on their slower-cadence data.

Endpoint-group priority (1 = up-ness/alerts, 2 = sensor, 3 = performance/health, 4 =
config/inventory) is unrelated to a fixed schedule — group cadence is solved per-deployment by
the adaptive scheduler (see [Scheduler Architecture](observability/scheduler.md)). If you need to
confirm a priority-4 collector's data has landed too, don't rely on `/ready` for that - instead
poll `/status` and check that collector's `total_runs > 0` and `last_success_time`, or check its
`meraki_exporter_collector_cadence_seconds` and allow roughly that long after startup before
expecting its series in `/metrics`.

## Per-org backoff (repeated collection skips for one organization)

**Symptom:** some of your organisation's metrics stop updating or were never populated.

**Check:**

- Log lines: `"Organization entering backoff"` (fields: `org_id`, `org_name`, `source`,
  `consecutive_failures`, `backoff_seconds`) and, on recovery, `"Organization failure domain recovered from backoff"`.
- At debug level, `"Skipping organization in backoff"` identifies a skipped organisation with
  `org_id`.
- `meraki_exporter_org_collection_status{org_id="..."}` - 1 when the last organisation collection
  succeeded, 0 when it failed or was skipped because of organisation-domain or global backoff.

**How it works:** the organisation, device and network health collectors track failures in separate
domains. Their own collection is skipped during backoff for that domain or global backoff. The
clients, alerts and MT sensor alerts collectors skip collection during backoff in any domain. The
configuration, Insight and MT sensor collectors skip collection during global backoff. Global
backoff can follow authentication failures or connectivity failures in multiple domains. Backoff
grows exponentially and expires automatically; a successful collection clears its domain's backoff.

An unexpected error while processing devices fails the collection cycle if no organisation
completes. It does not put the device domain into backoff when the device fetch answered, so
check collector errors and logs even if organisation backoff is clear.

**Fix:** the underlying cause is almost always a real per-org API failure (auth, org-specific 403,
persistent 5xx from Meraki) - fix that and the org recovers automatically on its next successful
collection. A manual `POST /api/collectors/trigger` opens the scheduler gates but does not bypass
organisation backoff. Wait for backoff to expire before triggering a retry.

## 429 storms (rate limiting)

**Symptom:** logs show repeated rate-limit waits or throttle events; collection slows down or some
endpoint groups stop completing within their solved interval.

**Check:**

- `meraki_exporter_api_rate_limiter_throttled_total{org_id, endpoint}` - count of client-side
  rate-limiter waits (the exporter proactively throttling itself before hitting Meraki's limit).
- `meraki_exporter_api_rate_limiter_wait_seconds{org_id, endpoint}` - histogram of time spent
  waiting.
- `meraki_exporter_scheduler_throttle_backoffs_total` - counts AIMD backoff events after a
  retried throttle, including a rate-limit error in an HTTP 200 response body. These are separate
  from proactive client-side waits and occur at most once per 30s cooldown window. See
  [AIMD feedback](observability/scheduler.md#the-pieces) for the budget calculation.
- `meraki_exporter_api_retry_total` - counts retries by endpoint and reason. See
  [Comparing API retries across an upgrade](upgrading.md#comparing-api-retries-across-an-upgrade)
  for the rate-limit reasons.
- `meraki_exporter_api_rate_limiter_tokens{org_id}` - estimated remaining tokens in the client-side
  bucket; a value pinned near zero indicates sustained pressure.
- `curl -s 'http://<host>:9099/status?format=json' | jq '.api_health'` surfaces `throttle_events` and
  `per_org_rate_limits` (tokens remaining per org) in one place.

**Fix:** the AIMD controller adjusts the effective rate down on retried throttles and
recovers over time, so transient storms need no operator action. For a sustained problem, reduce
concurrency (`MERAKI_EXPORTER_API__CONCURRENCY_LIMIT*` family) or the number of organizations
polled per instance - see the [Scaling Guide](scaling-guide.md) for the API-budget sizing formula
and shard-by-org recipes.

## Cardinality reports

The cardinality pages show a pending reason while the initial collector run is incomplete; reload
the page manually once collection is ready. The full JSON export at `/cardinality/export/json` or
`/api/metrics/cardinality?format=full` reports `summary.health_status` as `pending` and includes
`summary.pending_reason` while analysis is unavailable. The default summary API instead returns
an `error` and an empty `top_metrics` list. If initial collection fails, the exporter enables
analysis after a fallback delay of `1800s`.

## Cardinality shedding

**Symptom:** a metric family you expect stops growing new label combinations, or logs show a
cardinality warning/error.

**Check:**

- `GET /cardinality` (HTML report) or `GET /api/metrics/cardinality` (JSON) - see
  [Cardinality reports](#cardinality-reports) for startup behaviour.
- Log lines: `"High cardinality metrics detected"` (warning, with a `warning_metrics` list) or
  `"Critical cardinality threshold exceeded"` (error, with a `critical_metrics` list), emitted by
  the periodic `CardinalityMonitor` sweep.

**Fix:** tune the `MERAKI_EXPORTER_CARDINALITY__*` settings in [Configuration](config.md):
`max_series_per_family` (default 50000) is the per-metric-family cap; `action` is `warn` (log only,
keep emitting - the default) or `drop` (stop emitting new series for that family once the cap is
exceeded). `disabled_metrics` (comma-separated family names) turns a family off entirely if you
don't need it. Note that this project's cardinality model bounds numeric series to fleet-shaped
labels by construction (org/network/device/SSID/port/band) - a family blowing through the cap
usually means either an unexpectedly large fleet or a mis-set `NetworkFilter` pulling in far more
networks/devices than intended (see the NetworkFilter section above).

## Registry work returns 503

**Symptom:** `/status`, `/metrics` or a cardinality page or JSON endpoint returns `503` with
`Registry work is temporarily saturated` and `Retry-After: 1`. For `/status` and the cardinality
HTML pages, requests explicitly accepting `text/html` receive an HTML error page. The JSON endpoints,
`/status?format=json`, `/metrics` and requests without an accepted `text/html` media type receive
plain text.

**Cause:** both registry workers are busy, for example serving metrics or another cardinality
report. **Fix:** retry after one second and reduce concurrent scrapes or report requests if the
response persists.

## Webhook secret misconfiguration

**Symptom:** either the exporter refuses to start with a webhook-related error, or `POST
/api/webhooks/meraki` returns 401/404 for every delivery.

**Check / fix by outcome:**

- **Exporter won't start**, error mentions `MERAKI_EXPORTER_WEBHOOKS__SHARED_SECRET`: set
  the shared secret when the enabled receiver requires one.
- **Exporter won't start**, error mentions `require_secret=false`: this is
  `enforce_webhook_security()` refusing to boot with an unauthenticated webhook receiver. Either
  set `MERAKI_EXPORTER_WEBHOOKS__REQUIRE_SECRET=true` (recommended - also set
  `MERAKI_EXPORTER_WEBHOOKS__SHARED_SECRET` to match the secret configured in the Meraki Dashboard
  webhook receiver), or explicitly accept the risk with
  `MERAKI_EXPORTER_WEBHOOKS__ALLOW_INSECURE=true`.
- **`404` on the webhook endpoint**: the receiver is disabled - set
  `MERAKI_EXPORTER_WEBHOOKS__ENABLED=true`.
- **`401` on every delivery**: secret mismatch or missing. `record_validation_failure` labels the
  `meraki_webhook_validation_failures_total{validation_error}` counter with `secret_not_configured`
  (receiver has no `shared_secret` set but requires one) or `secret_mismatch` (the payload's
  `sharedSecret` doesn't match). Confirm `MERAKI_EXPORTER_WEBHOOKS__SHARED_SECRET` matches exactly
  what's configured in the Dashboard's webhook receiver setup, byte for byte.
- **`413` on delivery**: payload exceeded `MERAKI_EXPORTER_WEBHOOKS__MAX_PAYLOAD_SIZE` (default
  1048576 bytes / 1 MiB) - raise it if you have unusually large webhook payloads.
- General receiver health: `meraki_webhook_events_received_total{org_id, alert_type}`,
  `meraki_webhook_events_processed_total`, `meraki_webhook_events_failed_total{error_type}`, and
  the **Webhook Receiver** section of `/status` (present only when enabled). The section shows
  received, processed, failed and validation-failure counts, the last event, counts by alert type,
  and whether a secret is required.

## Log aggregation and querying

The exporter's structured logs default to `json`
(`MERAKI_EXPORTER_LOGGING__LOG_FORMAT=json`); set it to `logfmt` only when a logfmt parser is
required. See
[Log Aggregation](deployment-operations.md#log-aggregation) for the Grafana Alloy shipping config
and worked LogQL examples for both formats.
