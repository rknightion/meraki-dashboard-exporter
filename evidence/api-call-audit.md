# API Call Audit

!!! warning "Internal snapshot - not a supported reference"
    This is a **dated, point-in-time internal snapshot** (last refreshed 2026-05-08) captured
    during an API-call-reduction effort. It is **not** a supported reference and is not kept in
    sync with the code - endpoint lists, line numbers, and counts here drift as collectors change.
    For authoritative, generated data use the [HTTP Endpoints](../docs/reference/endpoints.md) reference
    and the [Collectors Reference](../docs/collectors/reference.md). It is kept outside `docs/`
    and is not published.

**Date:** 2026-04-08 (initial); 2026-05-08 (refresh after inventory routing refactor)
**Purpose:** Map all Meraki API calls to identify reduction opportunities

## Summary

| Metric | Count |
|--------|-------|
| Total unique API endpoints called | 34 |
| Per-org calls | 20 |
| Per-network calls | 10 |
| Per-device calls | 2 |
| Calls via inventory cache (deduplicated) | 6 |
| Calls bypassing inventory (direct) | see "Remaining bypasses" below |
| Potential reductions identified | see Recommendations |

> Note: Most of the bypass cases originally flagged in this audit
> (`NetworkHealthCollector`, `MSCollector.collect_stp_priorities`,
> `MRWirelessCollector._build_ssid_to_network_mapping`, `RFHealthCollector`,
> `MTCollector`, and `OrganizationCollector` device availability) have since been
> routed through the shared `OrganizationInventory` service. The remaining
> known bypasses are documented in the "Remaining bypasses" section.

---

## Per-Org Calls (Efficient)

Per-org calls fetch data for an entire organization in one request, which is the optimal pattern.

| Endpoint | Collector File | Notes |
|----------|---------------|-------|
| `getOrganizations` | `core/discovery.py`, `services/inventory.py` | Collectors read the inventory's cached list |
| `getOrganization` | `core/discovery.py`, `services/inventory.py` | Single-org mode (inventory resolves the real org name here) |
| `getOrganizationNetworks` | `core/discovery.py`, `services/inventory.py` | Collectors read the inventory's cached, filtered list |
| `getOrganizationDevices` | `services/inventory.py` | Collectors read the inventory's cached, filtered list |
| `getOrganizationDevicesAvailabilities` | `services/inventory.py` | Collectors read the inventory's cached, filtered list |
| `getOrganizationDevicesOverviewByModel` | `collectors/organization.py:479` | Per-org, org-level summary |
| `getOrganizationDevicesSystemMemoryUsageHistoryByInterval` | `collectors/devices/base.py:107` | Per-org memory history |
| `getOrganizationDevicesPacketCaptureCaptures` | `collectors/organization.py:627` | Per-org |
| `getOrganizationSwitchPortsStatusesBySwitch` | `collectors/devices/ms.py:429` | Org-level; preferred over per-device |
| `getOrganizationSwitchPortsOverview` | `collectors/devices/ms.py:966` | Per-org overview |
| `getOrganizationWirelessDevicesEthernetStatuses` | `collectors/devices/mr/performance.py:455` | Per-org |
| `getOrganizationWirelessDevicesPacketLossByNetwork` | `collectors/devices/mr/performance.py:797` | Per-org, grouped by network |
| `getOrganizationWirelessDevicesSystemCpuLoadHistory` | `collectors/devices/mr/performance.py:904` | Per-org, batched by serials |
| `getOrganizationWirelessSsidsStatusesByDevice` | `collectors/devices/mr/wireless.py:198` | Per-org |
| `getOrganizationWirelessClientsOverviewByDevice` | `collectors/devices/mr/clients.py:208` | Per-org |
| `getOrganizationSummaryTopSsidsByUsage` | `collectors/devices/mr/wireless.py:365` | Per-org |
| `getOrganizationSummaryTopApplicationsCategoriesByUsage` | `collectors/organization.py:744` | Per-org |
| `getOrganizationApplianceUplinkStatuses` | `collectors/devices/mx.py:120` | Per-org |
| `getOrganizationApplianceVpnStatuses` | `collectors/devices/mx_vpn.py:129` | Per-org |
| `getOrganizationAssuranceAlerts` | `collectors/alerts.py:286` | Per-org |
| `getOrganizationApiRequestsOverview` | `collectors/organization_collectors/api_usage.py:40` | Per-org |
| `getOrganizationClientsOverview` | `collectors/organization_collectors/client_overview.py:46` | Per-org |
| `getOrganizationLicensesOverview` | `collectors/organization_collectors/license.py:50`, `services/inventory.py:784` | Partially cached via inventory |
| `getOrganizationLicenses` | `collectors/organization_collectors/license.py:71` | Per-org; only when `getOrganizationLicensesOverview` fails |
| `getOrganizationLoginSecurity` | `collectors/config.py:247`, `services/inventory.py:865` | Partially cached via inventory |
| `getOrganizationConfigurationChanges` | `collectors/config.py:346` | Per-org |

---

## Per-Network Calls (May Have Org-Wide Equivalents)

Per-network calls iterate over all networks and make one API request per network. Some endpoints have no org-wide alternative; others could potentially be consolidated.

| Endpoint | Collector File | Org-Wide Equivalent | Notes |
|----------|---------------|-------------------|-------|
| `getNetworkClients` | `collectors/clients.py:428` | None | Network-scoped only; one call per network |
| `getNetworkClientsApplicationUsage` | `collectors/clients.py:901` | None | Network-scoped only; one call per network |
| `getNetworkWirelessSignalQualityHistory` | `collectors/clients.py:1037` | None | Per client within a network |
| `getNetworkWirelessConnectionStats` | `collectors/network_health_collectors/connection_stats.py:45` | None | Per-network wireless only |
| `getNetworkWirelessDataRateHistory` | `collectors/network_health_collectors/data_rates.py:39` | None | Per-network wireless only |
| `getNetworkWirelessFailedConnections` | `collectors/network_health_collectors/ssid_performance.py:45` | None | Per-network wireless only |
| `getNetworkWirelessDevicesConnectionStats` | `collectors/devices/mr/clients.py:140` | None | Per-network; one call covers all MR devices in network |
| `getNetworkWirelessSsids` | `collectors/devices/mr/wireless.py:315` | `getOrganizationWirelessSsidsStatusesByDevice` | Per-network; used to build SSID-to-network mapping |
| `getNetworkSwitchStp` | `collectors/devices/ms.py:775` | None | Per-network; STP is network-scoped |
| `getNetworkNetworkHealthChannelUtilization` | `collectors/network_health_collectors/rf_health.py:75` | None | Per-network wireless only |
| `getNetworkBluetoothClients` | `collectors/network_health_collectors/bluetooth.py:39` | None | Per-network |
| `getNetworkSwitchStacks` | `collectors/devices/ms_stack.py:106` | None | Per-network switch only |
| `getNetworkSensorAlertsOverviewByMetric` | `collectors/alerts.py:477` | None | Per-network sensor only |
| `getNetworkHealthAlerts` | `collectors/alerts.py:553` | None | Per-network |
| `getNetworkApplianceFirewallL3FirewallRules` | `collectors/devices/mx_firewall.py:120` | None | Per-network appliance |
| `getNetworkApplianceFirewallL7FirewallRules` | `collectors/devices/mx_firewall.py:147` | None | Per-network appliance |

---

## Per-Device Calls (Highest Reduction Potential)

Per-device calls make one API request per device, which creates high API call volume at scale. All current per-device calls have org-level alternatives already being used or available.

| Endpoint | Collector File | Can Replace With | Estimated Savings |
|----------|---------------|-----------------|---------|
| `getDeviceSwitchPortsStatuses` | `collectors/devices/ms.py` | `getOrganizationSwitchPortsStatusesBySwitch` | ~N calls → 1 call (N = number of MS devices) |
| `getDeviceSwitchPortsStatusesPackets` | `collectors/devices/ms.py:852` | No org-level equivalent currently | Cannot reduce |

**Note:** `getDeviceSwitchPortsStatuses` already has a preferred org-level alternative (`getOrganizationSwitchPortsStatusesBySwitch`) implemented in `collect_port_statuses_by_switch()`. The per-device call is only used when `MERAKI_EXPORTER_API__MS_PORT_STATUS_USE_ORG_ENDPOINT` is `false`. This is a setting, not a reduction opportunity.

---

## Inventory Cache Coverage

The `OrganizationInventory` service (`services/inventory.py`) caches the following endpoints with TTL-based invalidation:

| Cached Endpoint | TTL | Collectors Using Cache |
|----------------|-----|----------------------|
| `getOrganizations` | 15 min (MEDIUM) | `alerts.py`, `config.py`, `device.py`, `organization.py`, `network_health.py` |
| `getOrganizationNetworks` | 15 min (MEDIUM) | `alerts.py`, `device.py` |
| `getOrganizationDevices` | 15 min (MEDIUM) | `device.py` |
| `getOrganizationDevicesAvailabilities` | 1 min (dynamic) | `device.py`, `organization.py` |
| `getOrganizationLicensesOverview` | 30 min (SLOW) | `organization_collectors/license.py` |
| `getOrganizationLoginSecurity` | 60 min (CONFIG) | `config.py` |

---

## Remaining bypasses

One caller fetches these lists outside the shared `OrganizationInventory` cache:
`core/discovery.py` reads the organisations and their networks once at startup. That
is intentional, because it reports what the API key can see before the network filter applies. Every
collector is built with the inventory and has no direct fetch of its own.

---

## Recommendations

The original recommendations have been implemented: `NetworkHealthCollector`, `MSCollector` STP,
`MRWirelessCollector` SSID mapping, `RFHealthCollector`, `MTCollector` and the
`OrganizationCollector` availability path all use the shared inventory.

---

## API Call Volume Estimate Per Collection Cycle

Assuming: 1 org, 20 networks (10 wireless), 50 MS switches, 30 MR APs.

| Category | Calls (post-refactor) | Notes |
|----------|----------------------|-------|
| Per-org inventory (cached) | ~6 | Shared via `OrganizationInventory` |
| Per-org non-cached | ~20 | One-shot org-level endpoints |
| Per-network network health calls | 50 | No org-wide equivalent |
| Per-device calls (MS ports) | 0* | Org-level path preferred |
| **Total direct API calls** | **~76** | |

\* Per-device calls for MS port statuses are only made when `MERAKI_EXPORTER_API__MS_PORT_STATUS_USE_ORG_ENDPOINT` is `false`.

The ~15% reduction projected by the original audit has largely been realised
via the inventory-routing refactor.
