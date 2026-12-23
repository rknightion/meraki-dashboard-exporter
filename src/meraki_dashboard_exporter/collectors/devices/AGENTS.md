# Device collectors

## Two sub-collector shapes

- Per-device-type collectors extend `BaseDeviceCollector` (`base.py`) and expose
  `async collect(device)`, which `DeviceCollector` calls once per device.
- Metric-domain sub-collectors that a device-type collector composes internally (`mx_firewall.py`,
  `mx_vpn.py`, `ms_stack.py`, and the `mr/` submodules) do not extend `BaseDeviceCollector`. They
  take a `parent` in `__init__`, mostly mix in `SubCollectorMixin`, and expose their own
  `collect`/`collect_for_network`/`collect_*` methods called directly by the owning coordinator.
  There is no uniform interface across them, so do not assume one when wiring a new call site.

## Gauges

Create through `self.parent._create_gauge()`, never a direct `Gauge()`. Set through
`self.parent._set_metric()` so expiration tracking works.

`_set_metric` buckets a series under the calling collector's own class name, and because device
sub-collectors delegate to the parent, every device series is tracked as `DeviceCollector`.

## Ownership is not what the filename suggests

`DeviceCollector.__init__` instantiates the MX org-wide sub-collectors directly
(`mx_ha_collector`, `mx_uplink_usage_collector`, `mx_uplink_health_collector`) alongside
`ms_stack_collector` and `ms_power_collector`. They are not owned by `mx.py` or `ms.py` despite the
filenames, so a change to the MX coordinator does not reach them.

## Never clear a shared gauge's label series

An org-wide sub-collector method runs once per org, concurrently across orgs, against one shared
gauge instance. Clearing the gauge's series there wipes every other org's series mid-cycle. A gauge
whose labels carry a state is set through `StateSeries` (`../subcollector_mixin.py`), which drops the
one series the new state replaces. Other stale series are removed by the metric expiration manager
via `parent._set_metric` tracking.

## Device family quirks

- **MS**: port status and port usage come from org-wide endpoints. A failed org-wide call is never
  answered with a call per switch. `MSCollector.collect` reads `getDeviceSwitchPortsStatuses` switch
  by switch only when `ms_port_status_use_org_endpoint` is false. PoE budget is not exposed by the API at all; the gauge
  exists but stays unpopulated and would need a per-model lookup table.
- **MS stacks**: PSU, fan and temperature hardware health is deliberately deferred pending Meraki
  API investigation, not missing by accident.
- **MX**: `mx_vpn.py` merges Meraki and third-party peers out of one org-level response. A
  third-party peer carries no `networkId` and is keyed by its public IP instead, so a path that
  assumes `networkId` is present drops or mislabels them.
- **MX performance score**: `mx.py` records each physical MX's request attempt before calling
  `getDeviceAppliancePerformance`. Errors, including an unsupported-feature response, must remain
  gated by the scheduler-solved `mx_performance` interval (floor 1800s), or they retry every device
  collection cycle. A warm-spare unit answers 400 "Feature not supported", so `mx.py` skips the
  serials whose `highAvailability.role` is `spare` in `getOrganizationApplianceUplinkStatuses`.
  That role is the configured designation and does not follow the active unit: during a failover
  the designated spare stays `spare` and the endpoint still answers 400 for it while it is master.
  Do not make the skip track the active unit, or the failing calls come back.
- **MX VLAN/static-route config**: `mx_firewall.py` records each network's attempt before calling
  `getNetworkApplianceVlans` and `getNetworkApplianceStaticRoutes`. Both answer 400 for a network
  outside routed (NAT) mode, so a failure must stay gated by the `mx_vlan_config` interval too.
  Neither is requested when `getNetworkApplianceSettings` reports `deploymentMode: passthrough`;
  that mode is read per network once per `mx_appliance_settings` interval (floor 24h).
- **MX config spreading**: the four `mx_*_config` throttles backdate a network's first stamp by a
  stable fraction of the interval (`_collected_at`), so the networks first collected together do
  not fall due together every interval. Recording plain `time.time()` there brings the burst back.
- **MX malware (AMP)**: `getNetworkApplianceSecurityMalware` answers 400 "Advanced Malware
  Protection (AMP) is not supported by this network" for a passthrough vMX, also with IDS/IPS
  and traffic analysis enabled. Only skip AMP for vMX-only networks. Check
  the cached `deploymentMode`; content filtering and IDS/IPS are still collected.
- **MT**: `MTCollector` runs under two parents, `DeviceCollector` and `MTSensorCollector`
  (`../mt_sensor.py`), so a change to `mt.py` lands in two collectors.
  Responses can carry both `temperature` and `rawTemperature`. Only `temperature` is used;
  `rawTemperature` is undocumented and deliberately skipped.
- **MG**: per-device `collect()` is a no-op by design. The real cellular metrics come from the
  org-wide `collect_uplink_statuses()`, so do not add a per-device cellular fetch on the assumption
  one is missing.
- **MG and MV**: response contracts for surfaces the available hardware cannot exercise are modelled
  deliberately lenient and marked unverified in the source. Verify against the live API before
  tightening one.
