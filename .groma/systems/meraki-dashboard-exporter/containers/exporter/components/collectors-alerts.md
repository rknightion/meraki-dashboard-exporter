---
type: C4 Component
title: Alerts
status: stable
groma:
  id: collectors-alerts
  parent: exporter
  code:
    - scanner: python
      file: src/meraki_dashboard_exporter/collectors/alerts.py
  technology: Python
description: Assurance alerts and sensor alert overviews
---

`AlertsCollector` reads organization assurance alerts and per-network sensor alert overviews.

## Relationships

| Source | Target | Description | Technology |
| --- | --- | --- | --- |
| [src/meraki_dashboard_exporter/collectors/alerts.py](../../../../../../src/meraki_dashboard_exporter/collectors/alerts.py) | [src/meraki_dashboard_exporter/core/api_facade.py](../../../../../../src/meraki_dashboard_exporter/core/api_facade.py) | Calls Meraki API | facade_for().call |
