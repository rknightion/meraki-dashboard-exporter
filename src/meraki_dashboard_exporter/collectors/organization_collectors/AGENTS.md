# Organization collectors

Eight org-scoped sub-collector domains under `OrganizationCollector` (`../organization.py`).
`BaseOrganizationCollector` (`base.py`) adds `self.inventory = parent.inventory` on top of the shared
`parent`/`api`/`settings` wiring. It is always set. Its `_handle_unavailable_endpoint` context
manager binds `LogContext(org_id=..., org_name=...)` and suppresses `API_NOT_AVAILABLE` (402/404)
errors with a debug log on the sub-collector's logger while re-raising other errors for
`@with_error_handling` or `OrganizationCollector`'s `run_step` to classify, track and log.

## Not every org metric has a file here

Networks-total, devices-total, devices-by-model, packet captures and application usage are collected
directly inside the coordinator (`_collect_network_metrics`, `_collect_device_metrics`,
`_collect_device_counts_by_model`, `_collect_packet_capture_metrics`,
`_collect_application_usage_metrics`). Point-in-time device availability stays on the coordinator as
`_collect_device_availability_metrics`; only the *change-history* variant moved here as
`device_availability_history.py`. Do not assume an org metric is missing because no module here owns
it.

## Availability history sizes its own window

`device_availability_history.py` passes
`timespan=int(self.parent._group_interval(EndpointGroupName.ORG_AVAILABILITY_HISTORY))`, the live
solved interval of its own endpoint group, not a hardcoded 300s. Replacing it with a constant makes
the change-history window disagree with the cadence the scheduler actually chose, double-counting or
dropping transitions. The value in force is readable as
`meraki_exporter_scheduler_interval_seconds{group="org_availability_history"}`.

## Which sub-collectors filter response rows

`firmware.py`, `device_availability_history.py`, `webhooks.py` and the client leaderboard in
`top_usage.py` resolve `self.inventory.get_allowed_network_ids(org_id)` and skip rows whose network id
falls outside it. The rest return org-scoped aggregates with no per-network breakdown, so the
allow-list has nothing to apply to. Adding a sub-collector whose
response carries network-keyed rows means adding the filter.

## Inventory caching reaches licences too

`LicenseCollector` reads `self.inventory.get_licenses_overview(org_id)` and
`self.inventory.get_licenses(org_id)` (30-minute TTL, licence data rarely changes).

## Licensing model branch (license.py)

`collect()` fetches the overview first. If `overview["licensedDeviceCounts"]` is present the org is
on **co-termination** licensing and `_process_licensing_overview` emits one
`_licenses_total`/`_licenses_expiring` pair per device type, all sharing one expiration date.
If the overview has `states` instead, those counts are published with `license_type="All"` and no
list is fetched, because a subscription organization answers 400 to the list. Only an overview with
neither fetches the full `getOrganizationLicenses` list with `total_pages="all"`, counts by
`(licenseType, state)` and flags licences inside the configured warning window individually. The
inventory answers `None` when an organization does not support a licence request (400, 402 or 404)
and raises on any other failure. `_parse_meraki_date` handles both ISO and Meraki's human-readable
`"Mar 13, 2027 UTC"` form.

## Stale-zero guard (client_overview.py)

`getOrganizationClientsOverview` sometimes returns client count and every usage field at zero. On
that response `ClientOverviewCollector` logs a warning and re-emits the last cached non-zero values
instead of writing zeros. The replay is bounded: after `_MAX_CONSECUTIVE_ZERO_REPLAYS` (3)
consecutive zero cycles, or once the cache is older than `_MAX_CACHE_AGE_SECONDS` (900), a genuinely
zero org emits real zeros. Metrics that look "stuck" here are the guard working.

`client_overview.py` passes `expect=dict` to the facade so an SDK
exhausted-retry error shape raises instead of poisoning that cache with zeros.

## Rows that leave an answer

Publish each gauge of a successful answer with
`parent._publish_readings(gauge, (org_id,), [(labels, value), ...], ttl_seconds=ttl)`, with `None` for a
figure that Meraki left out. A series without a reading in the answer then goes at once instead of
keeping its last value until it expires. `parent._expire_absent_series` is the part that only drops.

## Fixed request parameters

- `getOrganizationClientsOverview` and `getOrganizationApiRequestsOverview`: `timespan=3600`.
- `getOrganizationLicenses`: `total_pages="all"` or the per-device licence list is truncated.
