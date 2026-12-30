set shell := ["bash", "-euo", "pipefail", "-c"]

# Docker BuildKit defaults for image recipes.
export DOCKER_BUILDKIT := "1"
export COMPOSE_DOCKER_CLI_BUILD := "1"

image_name := "meraki-dashboard-exporter"
registry := "ghcr.io/rknightion"
py_version := "3.15"
# renovate: datasource=npm depName=groma.md
groma_version := "1.0.0"
# renovate: datasource=pypi depName=mutmut
mutmut_version := "3.10.0"
# renovate: datasource=docker depName=otel/weaver
weaver_version := "v0.30.0@sha256:1a9837faa7794f8a69f2bfe1f79be5cf5bd0055a07d4b38b8b4ec4cb961070e2"
weaver := 'docker run --rm -u "$(id -u):$(id -g)" -e HOME=/tmp -v "' + justfile_directory() + '/telemetry:/telemetry:ro" -w /telemetry'

# Weaver uses the same clone error heading for bad refs and transport failures,
# and can wrap the heading and cause onto different lines. Retry only the latter.
weaver_retry := '''
weaver_retry() (
    log=$(mktemp)
    trap 'rm -f "$log"' EXIT
    for attempt in 1 2 3; do
        if "$@" > "$log" 2>&1; then
            cat "$log"
            exit
        else
            status=$?
        fi
        cat "$log" >&2
        if [ "$attempt" -eq 3 ] ||
            ! grep -Fq 'Git error occurred while cloning' "$log" ||
            ! grep -Eq 'An I/?O error occurred when talking to the server' "$log"; then
            exit "$status"
        fi
        printf 'Weaver registry clone failed (attempt %s/3); retrying in %ss\n' "$attempt" "$attempt" >&2
        sleep "$attempt"
    done
)
'''
semconv_file := "src/meraki_dashboard_exporter/core/constants/semconv.py"
meraki_spec_url := "https://raw.githubusercontent.com/meraki/openapi/master/openapi/spec3.json"

# Every path a scripts/generate_*.py writes. `docs-check` diffs exactly these.
generated := "docs/config.md docs/metrics/metrics.md docs/collectors/reference.md docs/reference/endpoints.md docs/scaling-guide.md .env.example charts/meraki-dashboard-exporter/values.yaml charts/meraki-dashboard-exporter/templates/configmap.yaml charts/meraki-dashboard-exporter/templates/_validation.tpl"

version := `sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml 2>/dev/null || echo 0.0.0`

# show the task surface
default:
    @just --list

# install the pinned Python and the locked dev dependencies into .venv
setup:
    uv python install {{ py_version }}
    uv sync --all-extras --locked --python {{ py_version }}

# format Python sources and this justfile in place
[group('check')]
fmt:
    uv run --locked ruff format .
    just --fmt

# verify Python and justfile formatting; never writes
[group('check')]
[no-exit-message]
fmt-check:
    uv run --locked ruff format --check .
    just --fmt --check

# lint with Ruff and check collector conventions; never writes
[group('check')]
[no-exit-message]
lint:
    uv run --locked ruff check --no-fix .
    uv run --locked ast-grep scan

# lint with ruff and apply its safe autofixes
[group('check')]
lint-fix:
    uv run --locked ruff check --fix .

# type-check the project with ty
[group('check')]
[no-exit-message]
typecheck:
    uv run --locked ty check .

# run the PR test suite in parallel; a filter narrows it with -k and drops the coverage floor
[group('check')]
[no-exit-message]
test filter="":
    uv run --locked ast-grep test
    uv run --locked pytest {{ if filter == "" { "-n logical --maxprocesses=4 --cov=meraki_dashboard_exporter --cov-report=xml --cov-fail-under=90" } else { "-k " + quote(filter) } }}

# offline Meraki model-conformance check against the vendored spec
[group('check')]
[no-exit-message]
api-conformance:
    PYTHONPATH=src:tools uv run --locked python -m apidrift --baseline spec/meraki-openapi.json.gz --live spec/meraki-openapi.json.gz --ignore spec/apidrift-ignore.txt --src src --conformance-only --format md

# full drift check against the live Meraki spec; fetches over the network
[group('check')]
[no-exit-message]
api-drift:
    PYTHONPATH=src:tools uv run --locked python -m apidrift --baseline spec/meraki-openapi.json.gz --live-url "{{ meraki_spec_url }}" --ignore spec/apidrift-ignore.txt --src src --format md

# suggest source operations for unmapped Pydantic models (review aid)
[group('check')]
api-suggest:
    PYTHONPATH=src:tools uv run --locked python -m apidrift --baseline spec/meraki-openapi.json.gz --live spec/meraki-openapi.json.gz --src src --suggest

# validate the committed live-verified failure corpus
[group('check')]
[no-exit-message]
harness-validate:
    uv run --locked python -m tests.harness.runner validate-corpus

# fail if any generated artefact drifts, the metric constants included; needs Docker
[group('check')]
gen-check: semconv-check docs-check

# fail if a scripts/generate_*.py artefact drifts, without rewriting the checkout
[group('check')]
[script('bash')]
docs-check:
    set -euo pipefail
    scratch=$(mktemp -d)
    trap 'rm -rf -- "$scratch"' EXIT
    cp -R -- src scripts docs charts pyproject.toml README.md .env.example "$scratch/"
    GENERATOR_ROOT="$scratch" just _gen-docs
    stale=0
    for path in {{ generated }}; do
        if ! diff -u -- "$path" "$scratch/$path"; then stale=1; fi
    done
    # The regenerated copy inherits checkout permissions; compare executable bits to the Git index.
    mode_changes=$(git -c core.fileMode=true diff-files --summary --diff-filter=M -- {{ generated }})
    if [[ -n "$mode_changes" ]]; then
        printf '%s\n' "$mode_changes"
        stale=1
    fi
    if (( stale )); then
        echo "::error::Generated artefacts are stale. Run 'just gen' and commit the result."
        exit 1
    fi

# rescan source into the Groma architecture map in .groma/
[group('gen')]
groma-scan:
    npx -y groma.md@{{ groma_version }} plugin install
    npx -y groma.md@{{ groma_version }} scan

# fail if the Groma architecture map has drifted from the source tree
[group('check')]
[no-exit-message]
[script('bash')]
groma-check:
    set -euo pipefail
    groma() { npx -y "groma.md@{{ groma_version }}" "$@"; }
    groma plugin install
    plugins="$(groma plugin list)"
    printf '%s\n' "$plugins"
    if grep -q missing <<<"$plugins" || ! grep -q found <<<"$plugins"; then
        echo "groma-check: a scanner is missing, so a scan would assert nothing" >&2
        exit 1
    fi
    groma scanner check
    report="$(groma scan)"
    printf '%s\n' "$report"
    seen="$(sed -nE 's/^created ([0-9]+), refreshed ([0-9]+), matched ([0-9]+).*/\1 \2 \3/p' <<<"$report" | awk '{print $1 + $2 + $3}')"
    if [ -z "$seen" ] || [ "$seen" -eq 0 ]; then
        echo "groma-check: the scan reported no components" >&2
        exit 1
    fi
    # .groma/config.json sets automaticUpdates: false so groma scan does not spawn a detached
    # "scanner refresh" child; keep a defensive lock wait in case an external lock is clearing.
    for _ in $(seq 1 120); do
        [ -e .groma/.groma.lock ] || break
        sleep 0.5
    done
    if [ -e .groma/.groma.lock ]; then
        echo "groma-check: .groma/.groma.lock is still held after 60 s" >&2
        exit 1
    fi
    fail=0
    drift="$(git status --porcelain --untracked-files=all -- .groma ':(exclude).groma/.groma.lock')"
    if [ -n "$drift" ]; then
        echo "groma-check: .groma/ differs from HEAD; run 'just groma-scan', curate, and commit:" >&2
        printf '%s\n' "$drift" >&2
        fail=1
    fi
    empty="$(find .groma -path '*/components/*.md' -exec grep -L '^      file:' {} + || true)"
    if [ -n "$empty" ]; then
        echo "groma-check: components with an empty code list (groma remove <id> or combine):" >&2
        printf '%s\n' "$empty" >&2
        fail=1
    fi
    stale="$(find .groma -path '*/components/*.md' -exec sed -nE 's/^      file: (.*)$/\1/p' {} + | sort -u | while read -r f; do [ -e "$f" ] || echo "$f"; done)"
    if [ -n "$stale" ]; then
        echo "groma-check: code references to files that no longer exist:" >&2
        printf '%s\n' "$stale" >&2
        fail=1
    fi
    exit "$fail"

# assert image labels and the non-root runtime user on a built image
[group('check')]
[script('bash')]
image-verify tag="meraki-dashboard-exporter:latest":
    set -euo pipefail
    docker run --rm -e MERAKI_EXPORTER_MERAKI__API_KEY=00000000000000000000000000000000deadbeef '{{ tag }}' --help
    docker inspect '{{ tag }}' | jq '.[0].Config.Labels'
    actual_user="$(docker run --rm --entrypoint whoami '{{ tag }}')"
    if [ "${actual_user}" != "exporter" ]; then
      echo "::error::Container runs as '${actual_user}', expected non-root user 'exporter'"
      exit 1
    fi
    echo "Verified container runs as non-root user: ${actual_user}"
    configured_user="$(docker inspect -f '{{{{.Config.User}}' '{{ tag }}')"
    if [ "${configured_user}" != "exporter" ]; then
      echo "::error::Image Config.User is '${configured_user}', expected 'exporter'"
      exit 1
    fi

# run container-structure-test against a built image
[group('check')]
[no-exit-message]
image-structure tag="meraki-dashboard-exporter:latest":
    {{ require('container-structure-test') }} test --image '{{ tag }}' --config .github/container-structure-test.yaml

# start a built image and assert /health and /metrics answer 200
[group('check')]
[script('bash')]
smoke tag="meraki-dashboard-exporter:latest":
    set -euo pipefail
    container_id="$(docker run -d --rm -p 9099:9099 -e MERAKI_EXPORTER_MERAKI__API_KEY=00000000000000000000000000000000deadbeef -e MERAKI_EXPORTER_MERAKI__ORG_ID=123456 -e MERAKI_EXPORTER_MERAKI__API_BASE_URL=https://127.0.0.1:1 -e MERAKI_EXPORTER_MERAKI__ALLOW_CUSTOM_API_BASE_URL=true -e HTTP_PROXY= -e HTTPS_PROXY= -e ALL_PROXY= -e http_proxy= -e https_proxy= -e all_proxy= -e NO_PROXY=127.0.0.1 -e no_proxy=127.0.0.1 '{{ tag }}')"
    echo "Started container ${container_id}"
    cleanup() {
      echo "::group::container logs"
      docker logs "${container_id}" || true
      echo "::endgroup::"
      docker stop "${container_id}" >/dev/null 2>&1 || true
    }
    trap cleanup EXIT
    check_endpoint() {
      local path="$1"
      local status=000
      for attempt in $(seq 1 30); do
        status="$(curl -s -o /dev/null -w '%{http_code}' "http://localhost:9099${path}" || echo 000)"
        if [ "${status}" = "200" ]; then
          echo "${path} responded 200 on attempt ${attempt}"
          return 0
        fi
        sleep 2
      done
      echo "::error::${path} did not return 200 after retries (last status: ${status})"
      return 1
    }
    check_endpoint /health
    check_endpoint /metrics

# the source-tree gate: the CI test job runs this, then groma-check
[group('check')]
check: fmt-check lint typecheck docs-check api-conformance security-exceptions cloud-setup-check test

# validate reviewed Trivy vulnerability exceptions and their expiry dates
[group('check')]
[no-exit-message]
security-exceptions:
    uv run --locked python scripts/validate_trivy_exceptions.py

# parse the cloud environment bootstrap without executing its installers
[group('check')]
[no-exit-message]
cloud-setup-check:
    bash -n scripts/cloud-environment-setup.sh

# semconv-check needs a Docker daemon.
# image needs a Docker daemon.
# image-verify needs a Docker daemon.
# image-structure needs a Docker daemon.
# smoke needs a Docker daemon.
# run the Docker-backed CI legs after the source-tree gate
[group('check')]
ci: check semconv-check image image-verify image-structure smoke

# regenerate every committed generated artefact from the source tree; needs Docker
[group('gen')]
gen: semconv _gen-docs

_gen-docs: docs-config docs-env docs-helm docs-scaling docs-metrics docs-collectors docs-endpoints validate-env-docs

# check the telemetry registry and regenerate the metric name constants; needs Docker
[group('gen')]
semconv: (_render-semconv semconv_file)

# fail if the telemetry registry is invalid or its generated constants drifted; needs Docker
[group('check')]
[no-exit-message]
[script('bash')]
semconv-check:
    set -euo pipefail
    fresh=$(mktemp)
    trap 'rm -f -- "$fresh"' EXIT
    just _render-semconv "$fresh"
    if ! diff -u -- "{{ semconv_file }}" "$fresh"; then
        echo "::error::Generated telemetry names are stale. Run 'just semconv' and commit the result."
        exit 1
    fi

[script('bash')]
_render-semconv output:
    set -euo pipefail
    {{ weaver_retry }}
    out=$(mktemp -d)
    trap 'rm -rf -- "$out"' EXIT
    weaver_retry {{ weaver }} "otel/weaver:{{ weaver_version }}" registry check --v2 -r registry
    weaver_retry {{ weaver }} -v "$out:/out" "otel/weaver:{{ weaver_version }}" registry generate --v2 -r registry -t templates/registry python /out
    uv run --locked ruff format --quiet "$out/semconv.py"
    cp -- "$out/semconv.py" "{{ output }}"

# regenerate docs/config.md from the Pydantic settings models
[group('gen')]
docs-config:
    uv run --locked python "${GENERATOR_ROOT:-.}/scripts/generate_config_docs.py"

# regenerate .env.example from the settings tree
[group('gen')]
docs-env:
    uv run --locked python "${GENERATOR_ROOT:-.}/scripts/generate_env_example.py"

# regenerate the chart's config knobs and ConfigMap env mapping
[group('gen')]
docs-helm:
    uv run --locked python "${GENERATOR_ROOT:-.}/scripts/generate_helm_config.py"

# regenerate the network-health capacity region of docs/scaling-guide.md
[group('gen')]
docs-scaling:
    uv run --locked python "${GENERATOR_ROOT:-.}/scripts/generate_scaling_capacity_docs.py"

# regenerate docs/metrics/metrics.md from the metric constructors
[group('gen')]
docs-metrics:
    uv run --locked python "${GENERATOR_ROOT:-.}/scripts/generate_metrics_docs.py"

# regenerate docs/collectors/reference.md from the collector classes
[group('gen')]
docs-collectors:
    uv run --locked python "${GENERATOR_ROOT:-.}/scripts/generate_collector_docs.py"

# regenerate docs/reference/endpoints.md from the FastAPI routes
[group('gen')]
docs-endpoints:
    uv run --locked python "${GENERATOR_ROOT:-.}/scripts/generate_endpoints_docs.py"

# validate documented MERAKI_EXPORTER_* vars against the settings tree
[group('gen')]
[no-exit-message]
validate-env-docs:
    uv run --locked python "${GENERATOR_ROOT:-.}/scripts/validate_documented_env_vars.py"

# re-vendor spec/meraki-openapi.json.gz from upstream Meraki
[group('gen')]
refresh-spec:
    curl -fsSL "{{ meraki_spec_url }}" -o /tmp/meraki-spec3.json
    @uv run --locked python -c "import json; print('info.version =', json.load(open('/tmp/meraki-spec3.json'))['info']['version'])"
    gzip -9 -c /tmp/meraki-spec3.json > spec/meraki-openapi.json.gz
    @echo "Vendored spec/meraki-openapi.json.gz - now update the version note in spec/README.md"

# build the sdist and wheel into dist/
[group('build')]
build:
    uv build

# build the exporter image for this architecture and load it locally
[group('build')]
image:
    docker buildx build --load --tag {{ image_name }}:latest --tag {{ image_name }}:{{ version }} --build-arg PY_VERSION={{ py_version }} --cache-from type=local,src=/tmp/.buildx-cache --cache-to type=local,dest=/tmp/.buildx-cache,mode=max .

# build the exporter image for amd64 and arm64 (cannot be loaded locally)
[group('build')]
image-all:
    docker buildx build --platform linux/amd64,linux/arm64 --tag {{ image_name }}:latest --tag {{ image_name }}:{{ version }} --build-arg PY_VERSION={{ py_version }} --cache-from type=local,src=/tmp/.buildx-cache --cache-to type=local,dest=/tmp/.buildx-cache,mode=max .

# run the exporter from source (long-running; ctrl-c to stop)
[group('dev')]
run:
    uv run python -m meraki_dashboard_exporter

# run the exporter with uvicorn auto-reload (long-running; ctrl-c to stop)
[group('dev')]
run-dev:
    uv run uvicorn meraki_dashboard_exporter.app:create_app --factory --reload --host 0.0.0.0 --port 9099

# build then run the exporter image (long-running; ctrl-c to stop)
[group('dev')]
image-run: image
    docker run --rm -it -p 9099:9099 -e MERAKI_EXPORTER_MERAKI__API_KEY -e MERAKI_EXPORTER_LOGGING__LEVEL=DEBUG {{ image_name }}:latest

# build then open a shell inside the exporter image
[group('dev')]
image-shell: image
    docker run --rm -it --entrypoint /bin/sh {{ image_name }}:latest

# print the local image's manifest
[group('dev')]
image-inspect:
    docker buildx imagetools inspect {{ image_name }}:latest

# print the index digest to pin on both Dockerfile FROM lines
[group('dev')]
image-base-digest:
    docker buildx imagetools inspect python:{{ py_version }}-alpine3.23 --format '{{{{println .Manifest.Digest}}'

# mutation-test one collector family in a scratch copy; sample=0 runs every mutant
[group('dev')]
[no-exit-message]
mutate family sample="400" *tests:
    uv run --locked --with mutmut=={{ mutmut_version }} python scripts/mutate_family.py {{ quote(family) }} --sample {{ quote(sample) }} {{ if tests == "" { "" } else { "--tests " + tests } }}

# build the local exporter image required by the failure harness
[group('dev')]
harness-image:
    docker build --pull=false --tag meraki-dashboard-exporter:failure-harness .

# replay one failure mode, or pass mode=all
[group('dev')]
harness-run mode="baseline":
    uv run --locked python -m tests.harness.runner run {{ if mode == "all" { "--all-modes" } else { "--mode " + quote(mode) } }}

# measure the retained HOMELAB corpus through a full exporter process
[group('dev')]
harness-measure-homelab:
    uv run --locked python -m tests.fixtures.fleet_measurement

# write the HTML coverage report to htmlcov/ and open it
[group('dev')]
coverage-report:
    uv run pytest --cov=meraki_dashboard_exporter --cov-report=html --cov-report=term
    @just _open htmlcov/index.html

# upgrade uv.lock to the newest allowed versions
[group('dev')]
deps-update:
    uv lock --upgrade

# upgrade one package in uv.lock while preserving every unrelated pin
[group('dev')]
deps-update-package package:
    uv lock --upgrade-package '{{ package }}'

# print the resolved dependency tree
[group('dev')]
deps-show:
    uv tree

# print outdated dependencies
[group('dev')]
deps-outdated:
    uv pip list --outdated

# install the pre-commit framework hooks into .git/hooks
[group('dev')]
install-hooks:
    uvx pre-commit install

# print the version in pyproject.toml
[group('dev')]
version:
    @echo {{ version }}

# list TODO/FIXME/XXX markers under src/
[group('dev')]
todo:
    @grep -rn "TODO\|FIXME\|XXX" --include="*.py" src/ || echo "No TODO items found"

# remove build, cache, and coverage artefacts
[group('dev')]
clean:
    rm -rf build/ dist/ *.egg-info .coverage coverage.xml htmlcov/ .pytest_cache/ .ruff_cache/
    find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
    find . -type f -name "*.pyc" -delete

# start the local docker compose stack (long-running; ctrl-c to stop)
[group('infra')]
compose-up:
    docker compose -f docker-compose.yml up --build

# stop the local docker compose stack
[group('infra')]
compose-down:
    docker compose -f docker-compose.yml down

# create and bootstrap the multi-arch buildx builder
[group('infra')]
buildkit-setup:
    docker buildx create --name multiarch-builder --driver docker-container --use || true
    docker buildx inspect --bootstrap

# show the buildx builders and the active one
[group('infra')]
buildkit-info:
    docker buildx ls
    docker buildx inspect

# build and push the multi-arch image to the registry
[confirm('Push a multi-arch image to ghcr.io? Releases normally go through release-please.')]
[group('release')]
image-push:
    docker buildx build --platform linux/amd64,linux/arm64 --push --tag {{ registry }}/{{ image_name }}:latest --tag {{ registry }}/{{ image_name }}:{{ version }} --build-arg PY_VERSION={{ py_version }} --cache-from type=local,src=/tmp/.buildx-cache --cache-to type=local,dest=/tmp/.buildx-cache,mode=max .

# prune the machine-wide docker buildx cache
[confirm('Prune the machine-wide docker buildx cache?')]
[group('release')]
clean-docker:
    docker buildx prune -f
    rm -rf /tmp/.buildx-cache

# GitHub issues and the rknightion Project; maintainers only (needs the tracker tools and credentials)
[group('tracker')]
[positional-arguments]
tracker *args:
    #!/usr/bin/env bash
    set -euo pipefail
    export TRACKER_REPO=rknightion/meraki-dashboard-exporter TRACKER_PROJECT_OWNER=rknightion TRACKER_PROJECT=7
    export TRACKER_ISSUE_IDENTITY=app TRACKER_PROJECT_IDENTITY=user
    exec tracker-with-token "$@"

# print the issue a legacy board id (MDE-0001) became
[group('tracker')]
issue id:
    TRACKER_REPO=rknightion/meraki-dashboard-exporter tracker legacy {{ quote(id) }}

[macos]
[private]
_open target:
    open '{{ target }}'

[linux]
[private]
_open target:
    xdg-open '{{ target }}'
