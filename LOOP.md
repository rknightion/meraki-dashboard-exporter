# Loop: meraki-dashboard-exporter
tier: guarded
gate: just check && just groma-check
ci-required: actionlint / Run actionlint, ci-success, dependency-review / Dependency review, zizmor / Run zizmor
release-on-push: yes
deploy-on-push: no
grafana-stack: none
tracker: github
landing: pr

Public repository: no email, handle, org or account ID, device serial, MAC, host name or credential
value in any issue, pull request or tracked file. Run `just` with stdin from `/dev/null`.

The tracker working model is `~/repos/agent-docs/docs/github-tracker.md` (maintainers only).

## Focused red proof

Dispatch the pushed comparator and fix SHAs in parallel with the same selector. Check that the
selected test fails as expected on the comparator and passes on the fix. Required PR checks still apply.

```sh
gh workflow run red-proof.yml --repo rknightion/meraki-dashboard-exporter -f ref="$sha" -f package=tests/unit/test_version.py -f run_pattern='test_get_version_uses_baked_env_fallback'
```

## Queue

- A queue row names the issue as `#N`. A legacy board id (`MDE-0001`) resolves with `just issue <ID>`;
  `.github/tracker/id-map.json` is the map.
- An issue filed from outside enters the queue only through triage; the Renovate dashboard is never
  queued.

## Credentials

- A Meraki API key sits in the gitignored `.env` for live-API verification. Never log, echo or
  widen an error path that could carry it.
- `[confirm]` recipes push a multi-arch image to ghcr.io or prune the machine-wide buildx cache:
  stop, never pass `--yes` or `JUST_YES=1`.

## Traps

- `just check` is CI's `test` job only. A change to the `Dockerfile`, entrypoint or image runtime
  shape is gated by `docker-build-test`, which hosted CI runs (`image-verify` requires `Config.User` to be
  `exporter`; `image-structure` needs `container-structure-test` or its container equivalent;
  `smoke` needs `/health` and `/metrics` to return 200). A green `just check` means nothing there.
- The publish Trivy gate runs only in `publish.yml` and fails on any HIGH or CRITICAL that has an
  available fix and is not accepted in `.trivyignore.yaml`. Findings with no fix do not block. A release can exist with no artifact behind it, and exceptions silently
  stop applying when the base image's distro changes.
- Generated artifacts are committed and overwritten silently: run `just gen` when metrics, config,
  endpoints, collectors, the settings schema or the chart config change.
- The vendored OpenAPI spec is wrong for some endpoints: verify response shapes against the live API.
- Never add a client-keyed or otherwise unbounded labelled Prometheus metric; per-client signals go
  to the data-log emitter.
- Every network fetch goes through `OrganizationInventory.get_networks(org_id)`, the one enforcement
  point for the configured `NetworkFilter`. The only bypass is `DiscoveryService`; add no
  other. Every collector is built with the inventory, so it needs no fallback for a missing one.
  Reach the API only through the instrumented facade (AIMD is the sole pacer).
- No raw `asyncio.gather` in a collector: use `ManagedTaskGroup` or `process_in_batches_with_errors`.
  Metric and label names come from the enums in `core/constants/metrics_constants.py` and `LabelName`;
  emit through `parent._set_metric()`; pass `expect=list` or `expect=dict` to the facade, which validates the response.
- Model every Meraki field as optional (nulls arrive), and treat a 404/402 on a license-gated endpoint
  as "not licensed", never a failure streak.
- A metric or label rename is not done until `grafana/dashboards/*.json` and `grafana/alerts/` are
  updated and checked against a live scrape: an orphaned panel renders "No data" and nothing fails.
- Never hand-edit a generated artefact; `generate_helm_config.py` skips `SecretStr` fields on purpose.
- An in-repo `CLAUDE.md` is a claim to verify against the tree, not ground truth.
- Every change lands by pull request, so a closing keyword is only ever in a pull request body.
  `Closes #N` closes an issue and needs the acceptance evidence table. Cite a contributor's issue
  that is not being closed as `Refs #N`, and never put a closing keyword in a commit message.

## Mutexes

- Single-owner files, serialised: `core/metrics.py`, `core/constants/metrics_constants.py`,
  `core/collector.py`, `core/metric_expiration.py`, `core/config_models.py` (`.env.example`,
  `docs/config.md` and the Helm knob blocks are generated from it), `collectors/manager.py`,
  `collectors/device.py`, `collectors/organization.py`, `collectors/network_health.py` and `app.py`.
  A new enum goes into its seam first.
- The live Meraki organisation (read-only GETs only, its rate-limit budget shared), the soak host
  (read-only, root only, named only in ignored local config) and the Grafana stack: root only, one
  at a time.
- A push to `main` redeploys the soak host (watchtower on `:main`), which resets its counters:
  snapshot or pin a digest before relying on them.
- `rknightion/.github`: read-only unless the owner grants authority.
