# Meraki API client

- **Every Dashboard SDK operation goes through `core.api_facade.facade_for(owner).call(operation,
  fn, *args, org_id=..., **kwargs)`.** The facade is the only seam that may cross into the
  synchronous SDK: it acquires the per-org limiter, runs the call on the loop default executor
  (`app.py` installs `AsyncMerakiClient.executor` as it), bounds the whole logical fetch - every
  `total_pages="all"` page included - by `APISettings.per_fetch_deadline_seconds`, meters attempts
  and owns 429 retries.
- **A paginated fetch is paced per page** (#999, superseding standing decision D4 for paginated
  calls). When a bound SDK list method is called with `total_pages` other than 1, the facade runs
  the method against a capture session to learn its first URL and query, then requests one page per
  executor hop through the SDK session's `request` and follows the `Link` header. Each page takes
  one limiter token, records one attempt in both request counters and retries a 429 on its own,
  keeping the pages already fetched; the retry budget is per page and the deadline still covers the
  whole fetch, so no worker thread keeps paging after it. The result is the SDK's own shape (a list,
  or a dict with `items` and `meta`). `getNetworkEvents`, iterator-mode sessions and callables
  that are not bound SDK methods (test doubles) keep the single-call path. A collector calling `asyncio.to_thread()` or `run_in_executor()` on an SDK
  method itself bypasses all of that and is forbidden.
- **The facade counts the call.** `call()` adds one to
  `meraki_exporter_collector_api_calls_total` under its operation name. A collector never calls
  `_track_api_call` itself, and `@log_api_call` only logs.
- Rate limiting is two independent layers, neither hardcoded to 5/s:
  - **429 retries have a single owner.** `_create_api_client()` passes `wait_on_rate_limit=False`,
    so the SDK never sleeps on a 429 inside a worker thread; `MerakiApiFacade.call()` honours a
    `Retry-After` capped at `APISettings.retry_after_max_seconds`, otherwise jittered exponential
    backoff, bounded to `1 + APISettings.max_retries` attempts. The SDK kwarg `maximum_retries`
    still bounds its own connection and 5xx retries.
  - **Client-side pre-throttle:** `core/rate_limiter.py::OrgRateLimiter`, a per-org token bucket the
    facade acquires before every attempt. `APISettings.rate_limit_requests_per_second` 10,
    `rate_limit_burst` 10, `rate_limit_shared_fraction` 0.8 (the remaining 20% of the org budget is
    deliberate headroom for other consumers), `rate_limit_jitter_ratio` 0.1, off via
    `rate_limit_enabled`.
- `MerakiSettings.api_key` is a `SecretStr` and `.get_secret_value()` is called exactly once, in
  `_create_api_client()`.
- `api_base_url` is validated against the known regional origins; any other HTTPS origin needs
  `allow_custom_api_base_url=True`.
- The client class is `AsyncMerakiClient`; there is no `MerakiClient`. `app.py` builds one per
  process and hands collectors its raw `.api` handle, so a collector passes the bound SDK method to
  the facade rather than calling it.
- Not every endpoint accepts `total_pages` (memory-usage history does not), and some wrap results in
  `{"items": [...]}`, which `validate_response_format` unwraps by default.

Canonical fetcher shape:

```python
@with_error_handling(operation="Fetch devices", continue_on_error=True)
@log_api_call("getOrganizationDevices")
async def _fetch_devices(self, org_id: str) -> list[Device]:
    raw = await facade_for(self).call(
        "getOrganizationDevices",
        self.api.organizations.getOrganizationDevices,
        org_id,
        org_id=org_id,
        total_pages="all",
    )
    data = validate_response_format(raw, expected_type=list, operation="getOrganizationDevices")
    return [Device.model_validate(d) for d in data]
```
