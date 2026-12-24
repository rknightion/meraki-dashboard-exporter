# Test suite

- Write new collector tests on `CollectorBehaviourTest` (`helpers/fake_dashboard.py`). Answer
  documented Meraki operations with `dashboard.reply(operation, body, **path)`, run
  `collector.collect()` and read `published.value(metric, **labels)`. The real SDK client, facade and
  inventory run, and the test fails on a request that `spec/meraki-openapi.json.gz` does not describe
  or a metric that `docs/metrics/metrics.md` does not list. Take each expected value from one of those
  two sources, never from the collector.
- `just mutate <family>` counts the deliberate breaks that a family's tests notice.
- The rest of this page describes the older helpers, which mock the SDK.
- Collector tests inherit `BaseCollectorTest` (`helpers/base.py`), which supplies `settings`,
  `isolated_registry`, `mock_api_builder`, `mock_api`, `rate_limiter`, `collector`, `metrics`,
  `metric_snapshot` and `inventory`. `inventory` is a real `OrganizationInventory` backed by the
  mock API, so assert network reads through it rather than patching `NetworkFilter` out or stubbing
  `getOrganizationNetworks`.
- `AsyncCollectorTestMixin` (same module) adds `collect_with_timeout(collector, timeout=5.0)` and
  `collect_multiple_times(collector, count=3, interval=0.1)`. Mix it in rather than hand-rolling an
  `asyncio.wait_for` around `collector.collect()`.
- Build data with the factories in `helpers/factories.py` and responses with `MockAPIBuilder`
  (`helpers/mock_api.py`). `OrganizationFactory.create()` takes `org_id=`, not `id=`, and
  `DeviceFactory.create(device_type=...)` derives `model` when you do not pass one.
- `with_error(method_name, error, **kwargs)` takes an `Exception` instance or an `int` HTTP status
  code (an int becomes `HTTPError(f"HTTP {code}", code)`). There is no `exception_type=` or
  `message=` kwarg form. Extra kwargs scope the error to a matching call, as with
  `with_custom_response`.

**Use a generic message such as `"Connection error"` unless testing throttles.** The facade
retries SDK errors matching `RATE_LIMIT_PATTERNS`. The outer `with_error_handling` decorator
classifies errors without replaying the operation. For retry tests use `with_error(method, 429)`
and patch `asyncio.sleep` to check actual waits. The autouse `fast_test_settings` fixture sets
`MERAKI_EXPORTER_API__MAX_RETRIES=1`, disables smoothing and normally removes facade backoff.
Use `real_facade_backoff` when the delay itself is under test.

## Autouse fixtures worth knowing about

- `default_facade_limiter_for_tests` (`conftest.py`) patches `MerakiApiFacade.__init__` to inject an
  immediate no-delay limiter, so a test that does not build the production owner graph still runs.
  Mark a test `strict_facade_limiter` to opt out and exercise the real fail-closed pacing contract.
  An explicitly supplied limiter double always wins.
- `clean_prometheus_registry` unregisters everything from the global `REGISTRY` before and after
  every test. Assert against the `isolated_registry` fixture, not the global one.
- `force_debug_log_capture` is required to see `logger.debug` in `structlog.testing.capture_logs()`:
  another test's `setup_logging` leaves an INFO-filtering bound logger configured globally, which
  drops debug events before capture sees them.
- `reset_client_auth_state` clears the `AsyncMerakiClient` auth-outcome latch around every test.

## Corpus boundary

Synthetic fleet shapes live in `fixtures/` (`fleet.py` shapes, `fleet_measurement.py` for the
full-runtime measurement entrypoint). Retained real Meraki responses belong only in the fail-closed
`harness/` corpus with its manifest and sanitizer, never in `fixtures/`. Tests never call the live
API; the harness replay server stands in.

A new fetcher needs a test that feeds the SDK exhausted-retry shape (a dict with an `errors` key)
and asserts `validate_response_format` raises `RetryableAPIError` or `DataValidationError`.
