# Network health collectors

Eight network-level wireless domains under one `NetworkHealthCollector` coordinator
(`../network_health.py`). `base.py` supplies the shared `parent`/`api`/`settings` wiring and defines
no metrics of its own.

## Never emit a value on an unavailable or rate-limited fetch

Skipping emission is deliberate (F-015): a transient 429 or a temporarily-unavailable endpoint must
not manufacture a confident "0 clients" reading that a presence or asset-tracking alert reads as a
real drop to zero. Let the series keep its prior value and expire naturally. Do not "fix" a
sub-collector by having it write a zero on the error path.

## Wireless-only filtering happens once, upstream

`NetworkHealthCollector._collect_org_network_health` narrows the org's networks to those with
`ProductType.WIRELESS` before dispatching to any sub-collector. Individual `collect()` methods do not
re-check product types, and adding a redundant per-collector check gives you a second filter that can
silently diverge from the first.

## RFHealthCollector is the shape exception

Seven sub-collectors implement `async collect(self, network)` and are called per-network from the
bundle. `RFHealthCollector` implements `collect_org(org_id, org_name, networks)` instead, because its
channel-utilization fetch is org-wide. It also resolves serial-to-model labels from
`self.parent.inventory.get_devices(org_id)` and returns an empty mapping when `inventory` is `None` -
there is no direct-API fallback.

## Error handling is not uniform

Five sub-collectors (`bluetooth`, `connection_stats`, `data_rates`, `rf_health`, `ssid_performance`)
catch broadly and inspect `str(e)` for `"400"`, `"404"`, `"Bad Request"` or `"rate limit"`
(case-insensitive) to separate "endpoint not available for this network" (logged at `debug`,
collection continues) from a real failure (`logger.exception`). `latency_stats` and `air_marshal`
instead wrap their fetchers in `@with_error_handling(continue_on_error=True, ...)` and let the shared
decorator categorise. `mesh` also catches broadly, but its `_classify_fetch_error` reads the
structured HTTP status first (`error.status`, then `error.response.status_code`), as
`core/error_handling.py` does. It matches whole-word `400`, `404`, `429`, `Bad Request` or
`rate limit` in `str(e)` only when there is no status, because the SDK puts the response body in
that text and a 400 or 500 can mention `404` (#1282). Match the file you are in rather than
unifying the three as a drive-by.

`mesh` also remembers a network whose status was a genuine 404 ("No MR repeaters found on this
network") and asks it again only after `NO_REPEATERS_RECHECK_SECONDS` (24h): nearly every wireless
network has no repeater, and the `nh_mesh` floor alone re-asked each one every hour. Nothing else is
remembered: a 400 is retried on the next pass, a 429 is re-raised, and any other status is logged as
a failure and re-raised.

## Fixed request parameters

Connection stats must use a timespan of at least 1800 (shorter windows are unreliable). Channel utilization takes `interval`, not `resolution`.

## Two metric-name enums

`_network_connection_stats` comes from `NetworkMetricName`; every other gauge on this coordinator
comes from `NetworkHealthMetricName`. Check both when hunting for a network-health metric name.
