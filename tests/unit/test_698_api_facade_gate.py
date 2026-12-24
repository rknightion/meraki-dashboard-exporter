"""Regression gate for the one-way Meraki SDK facade boundary (#698)."""

from __future__ import annotations

import ast
from pathlib import Path

_SOURCE_ROOT = Path(__file__).parents[2] / "src" / "meraki_dashboard_exporter"
_OWNED_ROOTS = (
    _SOURCE_ROOT / "api",
    _SOURCE_ROOT / "services",
    _SOURCE_ROOT / "collectors",
    _SOURCE_ROOT / "core" / "discovery.py",
)
_EXEMPTIONS = {
    _SOURCE_ROOT / "collectors" / "devices" / "mr" / "client_logs.py": (
        "api_facade",
        "MRClientLogsCollector creates its facade once in __init__.",
    ),
    _SOURCE_ROOT / "core" / "discovery.py": (
        "api_facade",
        "DiscoveryService creates its facade once in __init__.",
    ),
    _SOURCE_ROOT / "services" / "inventory.py": (
        "_make_api_call",
        "OrganizationInventory delegates through _make_api_call to facade_for(self).call.",
    ),
}


def _sdk_call_violations(source_paths: tuple[Path, ...] | None = None) -> list[str]:
    """Return SDK method references that do not use the approved facade form."""
    violations: list[str] = []
    for root in source_paths or _OWNED_ROOTS:
        candidate_paths = root.rglob("*.py") if root.is_dir() else (root,)
        for path in candidate_paths:
            tree = ast.parse(path.read_text(), filename=str(path))
            parents = _parent_nodes(tree)
            for node in ast.walk(tree):
                if _is_self_api_alias(node):
                    violations.append(f"{_display_path(path)}:{node.lineno}")
                elif _is_sdk_method(node) and not _is_approved_sdk_argument(node, parents, path):
                    violations.append(f"{_display_path(path)}:{node.lineno}")
    return violations


def _is_sdk_method(node: ast.expr) -> bool:
    """Match both an owner's SDK and the API passed to the startup resolver."""
    if not isinstance(node, ast.Attribute) or not isinstance(node.value, ast.Attribute):
        return False
    root = node.value.value
    if isinstance(root, ast.Name):
        return root.id == "api"
    return (
        isinstance(root, ast.Attribute)
        and root.attr == "api"
        and isinstance(root.value, ast.Name)
        and root.value.id == "self"
    )


def _is_self_api_alias(node: ast.AST) -> bool:
    """Whether an assignment exposes ``self.api`` through a local alias."""
    return (
        isinstance(node, ast.Assign)
        and isinstance(node.value, ast.Attribute)
        and node.value.attr == "api"
        and isinstance(node.value.value, ast.Name)
        and node.value.value.id == "self"
    )


def _parent_nodes(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    """Map each parsed node to its immediate parent."""
    return {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}


def _is_approved_sdk_argument(
    node: ast.expr,
    parents: dict[ast.AST, ast.AST],
    path: Path,
) -> bool:
    """Whether a method object is passed through one exact approved facade seam."""
    call = parents.get(node)
    if not isinstance(call, ast.Call) or not call.args:
        return False
    if call.args[0] is not node or not any(
        kw.arg == "expect" and isinstance(kw.value, ast.Name) and kw.value.id in {"list", "dict"}
        for kw in call.keywords
    ):
        return False
    func = call.func
    if not isinstance(func, ast.Attribute):
        return False
    receiver = func.value
    if (
        func.attr == "call"
        and isinstance(receiver, ast.Call)
        and isinstance(receiver.func, ast.Name)
    ):
        return receiver.func.id == "facade_for" or (
            path == _SOURCE_ROOT / "core" / "discovery.py" and receiver.func.id == "MerakiApiFacade"
        )

    exemption = _EXEMPTIONS.get(path)
    if exemption is None:
        return False
    receiver_name, _reason = exemption
    if receiver_name == "_make_api_call":
        return (
            isinstance(receiver, ast.Name) and receiver.id == "self" and func.attr == receiver_name
        )
    return (
        func.attr == "call"
        and isinstance(receiver, ast.Attribute)
        and isinstance(receiver.value, ast.Name)
        and receiver.value.id == "self"
        and receiver.attr == receiver_name
    )


def _display_path(path: Path) -> str:
    """Render production paths relatively and isolated fixture paths by basename."""
    try:
        return str(path.relative_to(_SOURCE_ROOT))
    except ValueError:
        return path.name


def test_698_no_raw_sdk_thread_calls_outside_facade() -> None:
    """All production SDK endpoints must cross ``MerakiApiFacade.call``."""
    assert _sdk_call_violations() == []


def test_698_only_accepts_schema_checked_method_slots(tmp_path: Path) -> None:
    """A method cannot hide in SDK arguments or an unrelated object's call."""
    source = tmp_path / "slots.py"
    method = "self.api.organizations.getOrganizationDevices"
    source.write_text(
        "async def fetch(self):\n"
        f"    await facade_for(self).call({method}, 'org', expect=list)\n"
        f"    await facade_for(self).call('getOrganizationDevices', {method}, 'org')\n"
        f"    await facade_for(self).call({method}, 'org')\n"
        f"    await other.call({method}, 'org', expect=dict)\n"
        f"    await facade_for(self).call('wrong', {method})\n"
        f"    await facade_for(self).call('getOrganizationDevices', other, {method})\n"
        f"    await facade_for(self).call({method}, 'org', expect=None)\n"
        f"    await facade_for(self).call('getOrganizationDevices', {method}, expect=list)\n"
        "    await MerakiApiFacade().call('getOrganizations', api.organizations.getOrganizations)\n"
    )
    assert _sdk_call_violations((source,)) == [f"slots.py:{n}" for n in range(3, 11)]


def test_698_rejects_run_in_executor_sdk_bypass(tmp_path: Path) -> None:
    """The gate rejects executor dispatches that skip the facade."""
    source = tmp_path / "executor_bypass.py"
    source.write_text(
        "async def fetch(self, loop):\n"
        "    return await loop.run_in_executor(\n"
        "        None, self.api.organizations.getOrganizationDevices, 'org-id'\n"
        "    )\n"
    )

    assert _sdk_call_violations((source,)) == ["executor_bypass.py:3"]


def test_698_rejects_local_sdk_method_alias_bypass(tmp_path: Path) -> None:
    """The gate rejects aliases that conceal a later raw SDK invocation."""
    source = tmp_path / "alias_bypass.py"
    source.write_text(
        "async def fetch(self):\n"
        "    endpoint = self.api.organizations.getOrganizationDevices\n"
        "    return await asyncio.to_thread(endpoint, 'org-id')\n"
    )

    assert _sdk_call_violations((source,)) == ["alias_bypass.py:2"]


def test_698_rejects_local_api_root_alias_bypass(tmp_path: Path) -> None:
    """The gate rejects aliases of ``self.api`` before a controller lookup."""
    source = tmp_path / "api_root_alias_bypass.py"
    source.write_text(
        "async def fetch(self):\n"
        "    api = self.api\n"
        "    return await asyncio.to_thread(api.organizations.getOrganizationDevices, 'org-id')\n"
    )

    assert _sdk_call_violations((source,)) == [
        "api_root_alias_bypass.py:2",
        "api_root_alias_bypass.py:3",
    ]
