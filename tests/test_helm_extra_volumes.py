"""Helm render contracts for extraVolumes, extraVolumeMounts, and _FILE deadline guard (#1361)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
CHART = REPO_ROOT / "charts" / "meraki-dashboard-exporter"
SHUTDOWN_DEADLINE_FILE_ENV = "MERAKI_EXPORTER_API__PER_FETCH_DEADLINE_SECONDS_FILE"


def _helm_template(*args: str) -> subprocess.CompletedProcess[str]:
    """Render the chart with an API key and any additional Helm arguments."""
    command = [
        "helm",
        "template",
        "test-release",
        str(CHART),
        "--set",
        "meraki.apiKey=dummy",
        *args,
    ]
    return subprocess.run(command, cwd=REPO_ROOT, capture_output=True, text=True, check=False)


def _render_deployment(values_file: Path | None = None) -> tuple[str, dict]:
    """Render only the Deployment template and return its raw YAML and parsed dict."""
    args = ["--show-only", "templates/deployment.yaml"]
    if values_file is not None:
        args.extend(["-f", str(values_file)])
    result = _helm_template(*args)
    assert result.returncode == 0, result.stderr
    documents = [doc for doc in yaml.safe_load_all(result.stdout) if doc]
    assert len(documents) == 1
    return result.stdout, documents[0]


def test_default_deployment_keeps_only_tmp_volume_and_mount(tmp_path: Path) -> None:
    """Default empty extraVolumes/extraVolumeMounts preserve the base Deployment output."""
    default_raw, default_dep = _render_deployment()

    explicit_empty = tmp_path / "empty-values.yaml"
    explicit_empty.write_text("extraVolumes: []\nextraVolumeMounts: []\n")
    explicit_raw, _ = _render_deployment(explicit_empty)

    assert explicit_raw == default_raw
    pod_spec = default_dep["spec"]["template"]["spec"]
    assert pod_spec["volumes"] == [{"name": "tmp", "emptyDir": {"sizeLimit": "64Mi"}}]
    assert pod_spec["containers"][0]["volumeMounts"] == [{"name": "tmp", "mountPath": "/tmp"}]


def test_ca_bundle_volume_and_mount_render_alongside_tmp(tmp_path: Path) -> None:
    """A custom CA bundle volume and mount render alongside the chart-managed tmp mount."""
    values = tmp_path / "ca-values.yaml"
    values.write_text("""\
config:
  apiCertificatePath: /etc/ssl/certs/custom-ca.crt
extraVolumes:
  - name: ca-bundle
    configMap:
      name: custom-ca-bundle
extraVolumeMounts:
  - name: ca-bundle
    mountPath: /etc/ssl/certs/custom-ca.crt
    subPath: ca.crt
    readOnly: true
""")
    _, deployment = _render_deployment(values)
    pod_spec = deployment["spec"]["template"]["spec"]

    assert pod_spec["volumes"] == [
        {"name": "tmp", "emptyDir": {"sizeLimit": "64Mi"}},
        {"name": "ca-bundle", "configMap": {"name": "custom-ca-bundle"}},
    ]
    assert pod_spec["containers"][0]["volumeMounts"] == [
        {"name": "tmp", "mountPath": "/tmp"},
        {
            "name": "ca-bundle",
            "mountPath": "/etc/ssl/certs/custom-ca.crt",
            "subPath": "ca.crt",
            "readOnly": True,
        },
    ]


def test_helm_render_rejects_tmp_volume_name(tmp_path: Path) -> None:
    """An extraVolumes entry named tmp collides with the chart emptyDir and fails render."""
    values = tmp_path / "tmp-volume.yaml"
    values.write_text("""\
extraVolumes:
  - name: tmp
    emptyDir: {}
""")
    result = _helm_template("-f", str(values))
    output = result.stdout + result.stderr

    assert result.returncode != 0
    assert 'extraVolumes may not define a volume named "tmp"' in output


@pytest.mark.parametrize("mount_path", ["/tmp", "/tmp/"])
def test_helm_render_rejects_tmp_mount_path(tmp_path: Path, mount_path: str) -> None:
    """An extraVolumeMounts entry at /tmp or /tmp/ collides with the chart mount and fails."""
    values = tmp_path / "tmp-mount.yaml"
    values.write_text(f"""\
extraVolumes:
  - name: override-tmp
    emptyDir: {{}}
extraVolumeMounts:
  - name: override-tmp
    mountPath: {mount_path}
""")
    result = _helm_template("-f", str(values))
    output = result.stdout + result.stderr

    assert result.returncode != 0
    assert f'extraVolumeMounts may not mount at "{mount_path}"' in output


def test_helm_render_allows_subpath_under_tmp(tmp_path: Path) -> None:
    """A mount under /tmp/subdir does not collide with /tmp itself."""
    values = tmp_path / "tmp-subdir.yaml"
    values.write_text("""\
extraVolumes:
  - name: cache
    emptyDir: {}
extraVolumeMounts:
  - name: cache
    mountPath: /tmp/cache
""")
    _, deployment = _render_deployment(values)
    mounts = deployment["spec"]["template"]["spec"]["containers"][0]["volumeMounts"]
    assert {"name": "cache", "mountPath": "/tmp/cache"} in mounts


@pytest.mark.parametrize(
    "env_name",
    [
        SHUTDOWN_DEADLINE_FILE_ENV,
        "meraki_exporter_api__per_fetch_deadline_seconds_file",
    ],
)
def test_helm_render_rejects_deadline_file_extra_env_bypass(env_name: str) -> None:
    """The _FILE variant of per_fetch_deadline_seconds cannot bypass grace validation."""
    result = _helm_template(
        "--set",
        f"extraEnv[0].name={env_name}",
        "--set",
        "extraEnv[0].value=/etc/config/deadline",
    )
    output = result.stdout + result.stderr

    assert result.returncode != 0
    assert f"extraEnv may not set {SHUTDOWN_DEADLINE_FILE_ENV}" in output
