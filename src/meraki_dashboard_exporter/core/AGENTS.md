# Core infrastructure

- Build label dicts through `create_labels()` (`metrics.py`): it validates every key against
  `LabelName` and coalesces a `None` value to `""` instead of dropping the key. A dropped key makes
  `Gauge.labels()` raise for a missing labelname and silently loses the series.
- Declare metrics with `parent._create_gauge(<MetricName enum>, ..., labelnames=[LabelName.X.value,
  ...])` in the collector's `_initialize_metrics()`.
- Metric prefixes: `meraki_*` for Meraki device and network data; for the exporter's own
  instrumentation (`CollectorMetricName`) `io_m7kni_exporter_*` for the names every exporter shares,
  `otel_sdk_exporter_*` for OTLP delivery, and `meraki_exporter_*` for the rest.
- `constants/semconv.py` is generated from `telemetry/registry` by `just semconv` (needs Docker).
  Define a new metric or label there first, then point an enum member at the generated constant.
  `tests/unit/test_telemetry_registry.py` fails when a registered instrument differs from the
  registry in name, type, help text or labels.
- `ConfigMetricName` is deliberately an empty enum. Configuration-change metrics live under
  `OrgMetricName`; it does not need populating.
- `CollectorProtocol` is not in the module its name suggests: it is in `collector.py`.
- `OrgRateLimiter` also runs AIMD on top of the token bucket: a 429 or response-body rate-limit error
  applies the configured multiplicative decrease to the effective budget, floored (0.5 rps at most) and
  at most once per 30s cooldown, and
  `effective_rate_per_second()` feeds straight into the scheduler's next solve. A throttled org's
  cadence therefore changes with no config change.
- `OrgHealthTracker` (`org_health.py`) backs an org off after 5 consecutive failures, for 60s
  doubling to a 3600s cap, while healthy orgs keep collecting. An org that vanishes from output for
  minutes at a time is that backoff, not a collector bug.
- Cardinality endpoints are top-level routes, not nested under `/status` (see `setup_cardinality_endpoint`).
- `constants/config_constants.py` holds only the `MERAKI_API_BASE_URL*` constants, which back the
  regional-origin allowlist. Runtime config comes from `Settings` / `APISettings`.
- A new enum member goes in the matching domain file under `constants/` and gets re-exported from
  `constants/__init__.py`'s `__all__`. Do not add another top-level constants module.

## Deeper references

- `docs/observability/scheduler.md` - read before changing how the solver derives intervals or how a
  collector declares its endpoint groups.
