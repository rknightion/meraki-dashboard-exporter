---
title: Scheduler Architecture
description: How the adaptive, budget-aware endpoint scheduler derives per-collector cadence from organization shape and the Meraki API rate-limit budget
tags:
  - scheduler
  - architecture
  - rate-limiting
kind: explanation
reader: operator
---

# Scheduler Architecture

The exporter has no fixed FAST/MEDIUM/SLOW tier system. Instead, every API fetch a collector
makes is declared as an **endpoint group**, and an adaptive scheduler (`core/scheduler.py`)
solves each group's polling interval from the organization's size, the group's own volatility,
and the configured Meraki API request budget. Each collector then runs its own group-clocked
loop rather than sharing a global tick.

## The pieces

**Endpoint groups.** Each collector declares one or more `EndpointGroup`s: a name, a `priority`
(1 = up-ness/alerts, 2 = sensor data, 3 = performance/health, 4 = configuration/inventory —
lower number is more important), a `floor_seconds` (the natural data-volatility window; the
group is never polled faster than this regardless of budget), a `cost_fn` (estimated API calls
for one execution, as a function of the org's shape — device/network counts by type), and
optionally `gated=False` for pure demand-accounting overhead groups that always run, an
`enabled_fn` for groups that toggle on/off based on org shape or config (e.g. license-gated
features), and a `setting_pin` linking it to a legacy per-endpoint interval knob.

**Organization shape (`OrgShape`).** A sizing snapshot — network/device counts by product type
— computed from the cached inventory. The scheduler resolves against this shape, so a larger
estate naturally produces larger cost estimates and, if the budget is tight, more stretching.

**The solver (`solve_intervals`).** A pure, deterministic function with no I/O or clock:

1. Every group starts at its own `floor_seconds` — there is no tier heartbeat to inherit.
2. Operator `group_interval_overrides` pins are applied exactly (a pin below the floor is
   honoured with a warning log); pinned groups are excluded from stretching.
3. Total demand is `Σ cost_fn(shape) / interval` across *every* group, including ungated
   overhead groups.
4. While demand exceeds `budget_rps × target_utilization`, the solver stretches the
   unpinned, gated group chosen by `(-priority, stretch_factor, name)` — lowest-priority class
   first, then the least-already-stretched group within that class, name as a deterministic
   tiebreak — multiplying its interval by 1.5 each round, capped at
   `min(floor × max_stretch_factor, max_interval_seconds)`. Priority 1 and 2 groups are never
   stretched; they retain their volatility floors. It stops once demand fits, or once every
   eligible priority 3/4 group has hit its cap (logged as `over_budget`).
5. Identical inputs always produce identical output — this is why it can run as a pure function
   in tests without a clock or network.

**The budget.** `requests_per_second × shared_fraction` from `APISettings`, optionally reduced
further by the live AIMD-controlled rate limiter (see below) — `EndpointScheduler` always solves
against the *effective*, AIMD-adjusted budget, not just the static configured one.

**AIMD feedback (`OrgRateLimiter`).** When the exporter retries a throttle, including an HTTP 429
or a rate-limit error in an HTTP 200 response body, the rate limiter applies a multiplicative
decrease (`effective ×= aimd_backoff_multiplier`, floored at `0.5` rps or the configured budget
if lower, with at most one backoff per 30s) to the *effective* client-side budget.
Outside of throttle events it recovers additively at `aimd_recovery_rps_per_minute`. A tightened
effective budget flows straight into the next scheduler resolve, which then stretches more
groups to compensate — this is what makes the scheduler "adaptive" beyond just organization
size.

**Resolving.** `EndpointScheduler.resolve(shape)` recomputes every group's interval, emits
Prometheus gauges (`meraki_exporter_scheduler_interval_seconds{group}`,
`meraki_exporter_scheduler_stretch_factor{group}`,
`meraki_exporter_scheduler_estimated_demand_rps`, `meraki_exporter_scheduler_budget_rps`,
`meraki_exporter_scheduler_effective_budget_rps`,
`meraki_exporter_scheduler_budget_utilization_ratio`), and logs a summary (including which
groups stretched and by how much). It runs
periodically at `scheduler.resolve_interval_seconds` (default 900s, matching the inventory TTL)
so a growing/shrinking estate or a persistent throttle event is picked up without a restart.

## Collection profiles and the startup threshold

Profiles bound the priorities included in the solved plan: `availability` includes priority 1,
`standard` includes priorities 1–3, and `full` includes every group. An explicitly selected profile
is always solved before startup completes; selecting one does not merely silence a warning. If the
selected profile is still over budget, the scheduler sheds due priority 3/4 groups while preserving
priority 1/2 floors and exposes the result through diagnostics and metrics. Shedding applies in
adaptive mode only: fixed mode never sheds, and reports the over-budget condition without dropping
any group.

When no profile is configured, an affordable deployment preserves the full endpoint-group surface.
Before the server lifespan yields, adaptive mode computes the organization shape and solves the
implicit `full` plan as a shape-aware threshold. If that plan exceeds
`effective_budget_rps × target_utilization`, startup fails with the measured demand, budget target,
and the three profile choices rather than guessing which signal classes the operator intended to
keep. Fixed mode never applies this adaptive-only gate. The preflight uses one
`collectors.collector_timeout` wall-clock bound; a timeout or transient inventory failure defers the
decision to normal collection rather than leaving an unbounded startup task.

## Per-collector group-clocked loops

Due organisation sub-collections and wireless connection-stat requests across networks run
concurrently, with each fan-out bounded by `api.concurrency_limit`. The rate limiter still paces
request starts.

Each collector owns a fixed set of endpoint groups and runs its own asyncio loop
(`ExporterApp._collector_loop` in `app.py`):

1. Run the collector once (`CollectorManager.run_collector_once`). Many of the
   collector's fetches are gated by `EndpointScheduler.should_run(group)`, which is due once
   `interval × 0.9` has elapsed since that group's last **success** (a 10% tolerance so wake-time
   jitter can't cause a skipped beat). Some fan-outs also use per-device or per-network gates.
2. Sleep until the earliest-due of the collector's own enabled groups
   (`EndpointScheduler.seconds_until_due`), capped at one scheduler resolve period so a re-solve,
   an AIMD adjustment, or a newly-enabled group is picked up promptly. A spurious early wake is a
   cheap no-op — the gate just says "not due yet" and the loop sleeps again.
3. On the very first steady-state wake after the initial startup collection, the loop delays by
   the collector's `phase_offset_seconds()` — a deterministic (sha256-derived), per-class offset
   bounded by `min(0.5 × cadence, 120s)` — so collectors don't all wake in lockstep. This is
   skipped immediately after a cold start/restart so readiness isn't delayed.

A collector's **cadence** (`MetricCollector.collector_cadence_seconds()`) — the number surfaced
on `/status` and in `meraki_exporter_collector_cadence_seconds{io_m7kni_exporter_collector_name}` — is the smallest
solved interval among its own enabled, gated groups; it falls back to
`scheduler.resolve_interval_seconds` if the collector has no scheduler or no enabled gated
groups. It also drives the fan-out smoothing window and the metric-TTL fallback for that
collector's series.

## Failure-retry spacing

The scheduler keeps one record for each group: when it was last attempted, how that attempt
ended, and when it last succeeded. `should_run` opens an attempt when it returns `True`. The
collector closes it with `mark_ran` when that group's completion rule is met, or
`mark_not_applicable` when there was nothing to fetch. When the run ends, `finish_run` counts any
attempt still open as one failure. This includes a run that hit `collectors.collector_timeout`.

An empty selected network list leaves `clients_list` with nothing to fetch. An empty organisation
list does the same for `config_org`. Neither case records a group failure or a group success;
the next attempt follows the normal interval.

Completion rules depend on the group. For client lists, one successful network request or a 402 or
404 answer is enough. Client application usage and signal quality use the same answer rule for each
network's local interval. For MG cellular configuration, both the band and serving-cell requests
must succeed for an organisation to mark the group as run; a 402 or 404 leaves it unmarked. Another
organisation can still mark the shared group as run. Insight application health requires each
organisation's fan-out to finish and, if any health requests were made, at least one answer. Insight
400, 402 and 404 responses count as answers without data.

For MV analytics, the exporter paces each camera independently. If all three zone, recent
count and quality/retention requests fail for a camera, it retries that camera on a later device
collection. If any request succeeds, including with an empty response, the camera waits for the
group interval before all three requests are attempted again. MV Sense has a separate per-camera
interval and a failed Sense request consumes that interval.

The sensor alert overview group also records success when there are no sensor networks to query.

| How the last attempt ended | When the group is next due |
| --- | --- |
| Succeeded | `interval × 0.9` after the success |
| Nothing to fetch | `interval × 0.9` after the attempt |
| Failed | The smaller of `scheduler.failure_retry_seconds` (default 300s) and the group's own interval, after the attempt |
| Failed in a forced run (startup or a manual trigger) | At the next wake, as if it had not been tried. That scheduled attempt then spaces its own retries |

A 60s group that fails is retried 60s later, not 300s later, so a single failure does not outlast
its series TTL. A 1800s group is retried after 300s. A group's *normal*, successful cadence is never
delayed by this: a 60s-floor group like MT sensor readings still runs roughly every 54s as long as
it keeps succeeding.

A run can also end without reaching a group that is due, for example because the device list could
not be fetched. That group has no attempt to space it, so `finish_run` makes the loop wait the same
failure spacing before it wakes for the group again. Only the wake waits. If another group wakes the
collector sooner, the unreached group runs then.

When a collector checks a group shed by an over-budget plan, the scheduler increments
`meraki_exporter_scheduler_group_skips_total` at most once per interval. If the collector wakes
less often than the group's interval, the counter can miss deferred runs.

## Config knobs

| Setting | Default | Effect |
| --- | --- | --- |
| `MERAKI_EXPORTER_SCHEDULER__MODE` | `adaptive` | `adaptive` (default): solver stretches groups to fit budget. `fixed`: floors/pins only, no stretching, no shedding, no AIMD; `over_budget` is still reported. A transition/debugging fallback, not the normal mode. |
| `MERAKI_EXPORTER_SCHEDULER__TARGET_UTILIZATION` | `0.7` | Fraction of the effective budget the solver plans to; the rest is headroom for bursts. |
| `MERAKI_EXPORTER_SCHEDULER__MAX_STRETCH_FACTOR` | `4.0` | Per-group interval cap as a multiple of its floor. |
| `MERAKI_EXPORTER_SCHEDULER__MAX_INTERVAL_SECONDS` | `3600` | Absolute per-group interval cap, regardless of stretch factor. |
| `MERAKI_EXPORTER_SCHEDULER__RESOLVE_INTERVAL_SECONDS` | `900` | How often the solver recomputes from the current org shape. |
| `MERAKI_EXPORTER_SCHEDULER__FAILURE_RETRY_SECONDS` | `300` | Spacing between retries of a group whose last attempt failed, capped at the group's own interval. |
| `MERAKI_EXPORTER_SCHEDULER__AIMD_ENABLED` | `true` | Whether throttles adjust the effective budget (adaptive mode only). |
| `MERAKI_EXPORTER_SCHEDULER__GROUP_INTERVAL_OVERRIDES` | `{}` | Per-group interval pins, e.g. `{"nh_connection_stats": 900}`. Pinned groups are excluded from solver stretching. |
| `MERAKI_EXPORTER_COLLECTORS__MAX_CONCURRENT_COLLECTORS` | `5` | Global semaphore bounding how many collectors' group-clocked loops may be mid-run concurrently (replaces the old per-tier concurrency knobs). |

See [Configuration](../config.md) for the full list including constraints, and
[Scaling Guide](../scaling-guide.md) for guidance on pinning specific groups or tuning
concurrency for large estates.

## Where to observe it live

- `/status` — the **Endpoint Groups** table lists every group's current solved interval,
  stretch factor, priority, and pin status; also available as JSON via `/status?format=json`.
- `meraki_exporter_scheduler_interval_seconds{group}`,
  `meraki_exporter_scheduler_stretch_factor{group}`,
  `meraki_exporter_scheduler_estimated_demand_rps`, `meraki_exporter_scheduler_budget_rps`,
  `meraki_exporter_scheduler_effective_budget_rps`,
  `meraki_exporter_scheduler_budget_utilization_ratio` — live scheduler gauges.
- `meraki_exporter_collector_cadence_seconds{io_m7kni_exporter_collector_name}` — live effective cadence per collector.
- See [Data Freshness & Alerting Guidance](../data-freshness.md) for how to turn these into
  staleness alert rules.
