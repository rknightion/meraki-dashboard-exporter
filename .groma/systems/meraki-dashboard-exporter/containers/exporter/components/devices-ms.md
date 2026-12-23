---
type: C4 Component
title: MS switches
status: stable
groma:
  id: devices-ms
  parent: exporter
  code:
    - scanner: python
      file: src/meraki_dashboard_exporter/collectors/devices/ms.py
    - scanner: python
      file: src/meraki_dashboard_exporter/collectors/devices/ms_power.py
    - scanner: python
      file: src/meraki_dashboard_exporter/collectors/devices/ms_stack.py
  technology: Python
description: Switch ports, power supplies and stacks
---

`MSCollector` reads port status, usage and packet statistics, link aggregation, STP and DHCP security. Port status and usage come from org-level endpoints, and port status is read switch by switch only when `ms_port_status_use_org_endpoint` is false. `ms_power.py` and `ms_stack.py` cover power-supply status and stack health and are instantiated by the device collector.

## Relationships

| Source | Target | Description | Technology |
| --- | --- | --- | --- |
| [src/meraki_dashboard_exporter/collectors/devices/ms.py](../../../../../../src/meraki_dashboard_exporter/collectors/devices/ms.py) | [src/meraki_dashboard_exporter/core/api_facade.py](../../../../../../src/meraki_dashboard_exporter/core/api_facade.py) | Calls Meraki API | facade_for().call |
