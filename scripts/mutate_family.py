"""Mutation-test one collector family: break its code on purpose and count the breaks its tests notice.

Run it with ``just mutate <family>``, which supplies the pinned mutmut. It works in a copy under
``.mutmut/<family>/``, so the checkout is never changed. It has no pass mark and no CI job: read the
survivors, which are listed in ``.mutmut/<family>/survivors.txt``, and decide which ones matter.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = "src/meraki_dashboard_exporter/collectors"
COPIED = ("src", "tests", "scripts", "docs", "charts", "spec", "tools", "grafana")
COPIED_FILES = ("pyproject.toml", "uv.lock", "README.md", ".env.example")
# The published names, types, HELP text and label keys. Its cases share one build of every collector,
# which mutmut credits to the first case it sees, so a family runs only its own case.
CONTRACT_TEST = "tests/unit/test_golden_metrics_exposition.py::test_golden_metrics_exposition"
CONTRACT_CASES = {
    "device": "device_common",
    "network-health": "network_health",
    "organization": "org",
}
CAUGHT = frozenset({"killed", "timeout", "segfault"})
# mutmut brings in rich, and structlog then draws every logged traceback with it, which takes seconds
# per test. Import structlog as the exporter does, without rich, before the tool starts.
LAUNCH = (
    "import runpy, sys; sys.modules['rich'] = None; import structlog; del sys.modules['rich']; "
    "sys.argv = sys.argv[1:]; runpy.run_module(sys.argv[0], run_name='__main__', alter_sys=True)"
)


class Family(NamedTuple):
    """The code to break and the tests that should notice."""

    code: tuple[str, ...]
    tests: tuple[str, ...]


FAMILIES: dict[str, Family] = {
    "mr": Family(("devices/mr/*.py",), ("test_mr_*.py",)),
    "ms": Family(("devices/ms*.py",), ("test_ms_*.py", "test_msmx_*.py")),
    "mx": Family(("devices/mx*.py",), ("test_mx_*.py", "test_msmx_*.py")),
    "mg": Family(("devices/mg.py",), ("test_mg_*.py",)),
    "mv": Family(("devices/mv.py",), ("test_mv_*.py", "test_mvclients_*.py")),
    "mt": Family(("devices/mt.py", "mt_*.py"), ("test_mt_*.py",)),
    "device": Family(
        ("device.py", "devices/base.py"),
        (
            "test_device_behaviour*.py",
            "test_device_collector*.py",
            "test_device_scheduler_*.py",
            "test_base_memory_*.py",
        ),
    ),
    "network-health": Family(
        ("network_health.py", "network_health_collectors/*.py"),
        (
            "test_network_health_*.py",
            "test_nh_*.py",
            "test_air_marshal_*.py",
            "test_latency_stats_*.py",
            "test_mesh_*.py",
            "test_ssid_performance_*.py",
        ),
    ),
    "organization": Family(
        ("organization.py", "organization_collectors/*.py"),
        (
            "test_organization_*.py",
            "test_org_phase4_*.py",
            "test_api_usage_*.py",
            "test_client_overview_*.py",
            "test_device_availability_*.py",
            "test_early_access_*.py",
            "test_firmware_*.py",
            "test_license_*.py",
            "test_top_usage_*.py",
            "test_webhook_logs_*.py",
        ),
    ),
    "clients": Family(
        ("clients.py",), ("test_clients_*.py", "test_703_client_*.py", "test_708_709_clients_*.py")
    ),
    "alerts": Family(("alerts.py",), ("test_alerts_*.py",)),
    "config": Family(
        ("config.py",),
        (
            "test_config_admins_*.py",
            "test_config_collector*.py",
            "test_config_saml_*.py",
            "test_config_scheduler_*.py",
        ),
    ),
    "insight": Family(("insight.py",), ("test_insight_*.py",)),
}


def find(base: Path, patterns: tuple[str, ...]) -> list[str]:
    """Return the files under base that match, relative to the repository root."""
    return sorted({
        str(path.relative_to(ROOT)) for pattern in patterns for path in base.glob(pattern)
    })


def prepare(work: Path, code: list[str], tests: list[str]) -> None:
    """Copy the checkout into work and add the mutmut settings for this family."""
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    for name in COPIED:
        shutil.copytree(ROOT / name, work / name, ignore=shutil.ignore_patterns("__pycache__"))
    for name in COPIED_FILES:
        shutil.copy2(ROOT / name, work / name)
    for name in code:
        unwrap_decorators(work / name)
    settings = {
        "source_paths": ["src/"],
        # Start each run from a process that has run no test, so nothing cached there can hide a break.
        "process_isolation": "forkserver",
        "only_mutate": code,
        "pytest_add_cli_args_test_selection": tests,
        # Allow for a busy host: a break that only ran slowly must not count as caught.
        "timeout_constant": 20.0,
        # The recorded run is slower than a plain one, so the 30 s limit would fail sound tests.
        "pytest_add_cli_args": ["-o", "timeout=300"],
        "also_copy": [
            *(name for name in COPIED if name not in {"src", "tests"}),
            "README.md",
            ".env.example",
        ],
    }
    lines = [f"{key} = {json.dumps(value)}" for key, value in settings.items()]
    with (work / "pyproject.toml").open("a", encoding="utf-8") as handle:
        handle.write(
            "\n[tool.mutmut]\nuse_git_change_detection = false\n" + "\n".join(lines) + "\n"
        )


def unwrap_decorators(path: Path) -> None:
    """Apply each function's decorators in a statement below it instead of above it.

    mutmut skips a decorated function, and here those are the fetchers that parse every response.
    Properties, static and class methods keep their decorators.
    """
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    functions = [
        node
        for node in ast.walk(ast.parse("".join(lines)))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.decorator_list
        and all(isinstance(item, ast.Call) for item in node.decorator_list)
    ]
    for node in sorted(functions, key=lambda item: item.lineno, reverse=True):
        wrapped = node.name
        for item in reversed(node.decorator_list):
            wrapped = f"{ast.unparse(item)}({wrapped})"
        lines.insert(
            node.end_lineno or node.lineno, f"{' ' * node.col_offset}{node.name} = {wrapped}\n"
        )
        del lines[node.decorator_list[0].lineno - 1 : node.lineno - 1]
    path.write_text("".join(lines), encoding="utf-8")


def mutmut(work: Path, *args: str, stops_with: str = "\0") -> str:
    """Run mutmut in the copy and return its output, or stop unless it fails in the expected way."""
    result = subprocess.run(
        [sys.executable, "-c", LAUNCH, "mutmut", *args],
        cwd=work,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    if result.returncode and stops_with not in result.stdout:
        sys.exit(f"mutate: mutmut {args[0]} failed\n{result.stdout[-6000:]}")
    return result.stdout


def log_call_lines(source: str) -> list[tuple[int, int]]:
    """Return the line ranges of logging calls, whose text is not behaviour these tests own."""
    return [
        (node.lineno, node.end_lineno or node.lineno)
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "logger"
    ]


def eligible_mutants(work: Path, code: list[str]) -> list[str]:
    """Return every generated mutant that does not only change a logging call."""
    names: list[str] = []
    for path in code:
        meta_path = work / "mutants" / f"{path}.meta"
        if not meta_path.exists():
            continue
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        logging = log_call_lines((work / path).read_text(encoding="utf-8"))
        spans = meta["source_span_by_key"]
        for name in meta["exit_code_by_key"]:
            span = spans.get(name)
            if span and any(start <= span[0] and span[2] <= end for start, end in logging):
                continue
            names.append(name)
    return names


def choose(names: list[str], sample: int) -> list[str]:
    """Pick a sample by hash of the name, so a later run breaks the same places."""
    ordered = sorted(names, key=lambda name: hashlib.sha256(name.encode()).hexdigest())
    return sorted(ordered[:sample] if sample else ordered)


def main() -> None:
    """Measure one family and print the result."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("family", choices=sorted(FAMILIES))
    parser.add_argument("--sample", type=int, default=400, help="mutants to run; 0 runs them all")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--tests", nargs="*", help="test files to use instead of the family's own")
    args = parser.parse_args()

    family = FAMILIES[args.family]
    code = find(ROOT / PACKAGE, family.code)
    tests = args.tests or find(ROOT / "tests", tuple(f"**/{name}" for name in family.tests))
    if not code or not tests:
        sys.exit(f"mutate: no code or no tests found for {args.family}")

    timing = subprocess.run(
        [sys.executable, "-c", LAUNCH, "pytest", "-q", "-p", "no:cacheprovider", *tests],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    summary = timing.stdout.strip().splitlines()[-1]
    if timing.returncode:
        sys.exit(f"mutate: the tests must pass before the code is broken\n{timing.stdout[-6000:]}")

    work = ROOT / ".mutmut" / args.family
    case = CONTRACT_CASES.get(args.family, args.family)
    prepare(work, code, [*tests, f"{CONTRACT_TEST}[{case}]"])
    # mutmut cannot list its mutants before a run. Ask for one that does not exist: it generates them all,
    # records which test reaches which line, and then stops.
    mutmut(
        work,
        "run",
        "--max-children",
        str(args.jobs),
        "no-such-mutant*",
        stops_with="Filtered for specific mutants, but nothing matches",
    )
    names = eligible_mutants(work, code)
    chosen = choose(names, args.sample)
    mutmut(work, "run", "--max-children", str(args.jobs), *chosen)

    found = re.findall(r"^\s+(\S+): (.+)$", mutmut(work, "results", "--all", "true"), re.M)
    status = dict(found)
    results = {name: status.get(name, "missing") for name in chosen}
    (work / "survivors.txt").write_text(
        "".join(f"{state}\t{name}\n" for name, state in results.items() if state not in CAUGHT),
        encoding="utf-8",
    )
    counts = Counter(results.values())
    caught = sum(counts[state] for state in CAUGHT)
    print(f"family: {args.family}")
    print(f"tests: {summary}")
    print(f"mutants: {len(chosen)} run of {len(names)}")
    print(f"caught: {caught} ({caught / len(chosen):.1%})")
    print("results: " + ", ".join(f"{state} {count}" for state, count in counts.most_common()))
    print(f"not caught: {(work / 'survivors.txt').relative_to(ROOT)}")


if __name__ == "__main__":
    main()
