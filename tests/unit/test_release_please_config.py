"""Contract tests for release-please configuration and uv.lock version sync."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_release_please_config() -> dict[str, Any]:
    return json.loads((REPO_ROOT / "release-please-config.json").read_text(encoding="utf-8"))


def _load_pyproject() -> dict[str, Any]:
    return tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def test_release_please_config_updates_uv_lock_version() -> None:
    """release-please-config.json must bump the project's version entry in uv.lock."""
    config = _load_release_please_config()
    pyproject = _load_pyproject()
    package_name = pyproject["project"]["name"]

    packages = config["packages"]
    root_package = packages["."]
    assert root_package["package-name"] == package_name

    extra_files = root_package["extra-files"]
    expected_jsonpath = f"$.package[?(@.name.value=='{package_name}')].version"
    uv_lock_entries = [
        entry for entry in extra_files if isinstance(entry, dict) and entry.get("path") == "uv.lock"
    ]
    assert uv_lock_entries == [
        {
            "type": "toml",
            "path": "uv.lock",
            "jsonpath": expected_jsonpath,
        }
    ]

    for entry in extra_files:
        assert (REPO_ROOT / entry["path"]).is_file(), f"Missing extra-file: {entry['path']}"


def test_uv_lock_has_single_matching_package_in_sync_with_pyproject() -> None:
    """uv.lock must contain exactly one project package entry matching pyproject.toml."""
    pyproject = _load_pyproject()
    package_name = pyproject["project"]["name"]
    project_version = pyproject["project"]["version"]

    lock_data = tomllib.loads((REPO_ROOT / "uv.lock").read_text(encoding="utf-8"))
    matches = [pkg for pkg in lock_data["package"] if pkg.get("name") == package_name]

    assert len(matches) == 1
    assert matches[0]["version"] == project_version


def test_uv_lock_bump_simulation_satisfies_uv_lock_check(tmp_path: Path) -> None:
    """Bumping both pyproject.toml and the targeted uv.lock entry keeps uv sync --locked green."""
    uv_bin = shutil.which("uv")
    assert uv_bin is not None

    pyproject = _load_pyproject()
    package_name = pyproject["project"]["name"]
    current_version = pyproject["project"]["version"]
    bumped_version = "99.0.0"

    pyproject_copy = tmp_path / "pyproject.toml"
    lock_copy = tmp_path / "uv.lock"
    pyproject_copy.write_text(
        (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    lock_copy.write_text(
        (REPO_ROOT / "uv.lock").read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    bumped_pyproject, pyproject_count = re.subn(
        rf'^(version = "){re.escape(current_version)}(")$',
        rf"\g<1>{bumped_version}\g<2>",
        pyproject_copy.read_text(encoding="utf-8"),
        count=1,
        flags=re.MULTILINE,
    )
    assert pyproject_count == 1
    pyproject_copy.write_text(bumped_pyproject, encoding="utf-8")

    # Use an empty cache so the check mirrors CI runners without full split cache entries.
    uv_env = {**os.environ, "UV_CACHE_DIR": str(tmp_path / "uv-cache")}
    uv_cmd = [
        uv_bin,
        "sync",
        "--locked",
        "--dry-run",
        "--no-install-project",
        "--offline",
        "--verbose",
    ]

    # Without updating uv.lock, uv sync --locked rejects the version mismatch.
    stale_result = subprocess.run(
        uv_cmd,
        cwd=tmp_path,
        env=uv_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert stale_result.returncode != 0
    assert (
        f"Package `{package_name}` has version `{bumped_version}`, "
        f"but the lockfile records `{current_version}`"
    ) in stale_result.stderr

    # Simulating release-please's targeted TOML update on the single package entry fixes it.
    bumped_lock, lock_count = re.subn(
        rf'(\[\[package\]\]\nname = "{re.escape(package_name)}"\nversion = "){re.escape(current_version)}(")',
        rf"\g<1>{bumped_version}\g<2>",
        lock_copy.read_text(encoding="utf-8"),
    )
    assert lock_count == 1
    lock_copy.write_text(bumped_lock, encoding="utf-8")

    synced_result = subprocess.run(
        uv_cmd,
        cwd=tmp_path,
        env=uv_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert synced_result.returncode == 0, synced_result.stderr
    assert "Existing `uv.lock` satisfies workspace requirements" in synced_result.stderr
