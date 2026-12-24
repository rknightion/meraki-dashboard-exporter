"""Generate configuration documentation from Pydantic models.

This script analyzes the Pydantic configuration models and generates
a markdown document listing all configuration options with their descriptions,
types, defaults, and validation constraints.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Annotated, Any, TypeIs, cast, get_args, get_origin

from pydantic import BaseModel
from pydantic.fields import FieldInfo

try:
    from pydantic_core import PydanticUndefined
except Exception:  # pragma: no cover - fallback for older environments
    PydanticUndefined = object()


def find_repo_root(start_path: Path) -> Path:
    """Find the repository root by walking upwards."""
    for candidate in [start_path, *start_path.parents]:
        if (candidate / "pyproject.toml").exists() and (candidate / "src").exists():
            return candidate
    raise FileNotFoundError("Could not locate repository root (pyproject.toml + src)")


def _load_config_module(repo_root: Path, module_name: str) -> ModuleType:
    """Load a core module without executing the exporter package init."""
    qualified_name = f"meraki_dashboard_exporter.core.{module_name}"
    existing = sys.modules.get(qualified_name)
    if existing is not None:
        return existing

    package = repo_root / "src" / "meraki_dashboard_exporter"
    module_path = package / "core" / f"{module_name}.py"
    if not module_path.exists():
        raise FileNotFoundError(f"Config models not found at {module_path}")

    # Stub only missing parents so relative imports resolve against the source tree.
    for name, path in (
        ("meraki_dashboard_exporter", package),
        ("meraki_dashboard_exporter.core", package / "core"),
    ):
        if name not in sys.modules:
            stub = importlib.util.module_from_spec(
                importlib.machinery.ModuleSpec(name, None, is_package=True)
            )
            stub.__path__ = [str(path)]  # type: ignore[attr-defined]
            sys.modules[name] = stub

    spec = importlib.util.spec_from_file_location(qualified_name, module_path)
    if not spec or not spec.loader:
        raise ImportError(f"Unable to load {module_name} module spec")

    module = importlib.util.module_from_spec(spec)
    # Register in sys.modules *before* exec_module: pydantic resolves each
    # field's `from __future__ import annotations` string annotation lazily
    # (e.g. when it needs typing constructs like `Annotated`) by looking the
    # defining module up in sys.modules via cls.__module__. Without this the
    # lookup fails, forward-ref resolution silently falls back to an empty
    # namespace, and any annotation referencing an imported name (Annotated,
    # NoDecode, ...) is left as an unresolved ForwardRef whose raw source text
    # then leaks into the generated docs' Type column.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def load_config_models(repo_root: Path) -> ModuleType:
    """Load the nested configuration models for the section catalogue."""
    return _load_config_module(repo_root, "config_models")


def load_settings_model(repo_root: Path) -> type[BaseModel]:
    """Load the top-level Settings model shared by the generators."""
    return _load_config_module(repo_root, "config").Settings  # type: ignore[no-any-return]


def _format_type(annotation: Any) -> str:
    """Format a type annotation into a readable string."""
    if annotation is type(None):
        return "None"
    if hasattr(annotation, "__forward_arg__"):
        return str(annotation.__forward_arg__)

    origin = get_origin(annotation)
    if origin is None:
        if hasattr(annotation, "__name__"):
            return annotation.__name__
        return str(annotation).replace("typing.", "").replace("NoneType", "None")

    args = get_args(annotation)
    if origin is Annotated:
        return _format_type(args[0])
    if origin is list:
        return f"list[{_format_type(args[0])}]" if args else "list"
    if origin is set:
        return f"set[{_format_type(args[0])}]" if args else "set"
    if origin is dict:
        if len(args) == 2:
            return f"dict[{_format_type(args[0])}, {_format_type(args[1])}]"
        return "dict"

    # Handle unions (Optional, | None, etc.)
    union_args = " | ".join(_format_type(arg) for arg in args)
    return union_args.replace("NoneType", "None")


def get_field_type_str(field_info: FieldInfo) -> str:
    """Get a human-readable string for a field's type."""
    field_type = field_info.annotation
    return _format_type(field_type)


def escape_markdown_table_delimiters(value: str) -> str:
    """Escape pipe characters while preserving the table cell's displayed text."""
    return value.replace("|", "\\|")


def is_nested_model(annotation: object) -> TypeIs[type[BaseModel]]:
    """Check for a nested settings model based on its actual class hierarchy."""
    return isinstance(annotation, type) and BaseModel in annotation.__mro__


def format_default(field_info: FieldInfo) -> Any:
    """Format default values for display."""
    if field_info.is_required():
        return "_(required)_"

    default = field_info.default
    if default is PydanticUndefined:
        factory = field_info.default_factory
        if factory is not None:
            try:
                # This generator has no validated field data to give the factory.
                default = cast("Callable[[], object]", factory)()
            except Exception:
                # Render the factory's name when a default cannot be produced without input.
                default = f"{factory.__name__}()"  # ty: ignore[missing-attribute] - settings factories are named callables
        else:
            default = None

    if callable(default) and hasattr(default, "__name__"):
        return f"{default.__name__}()"
    if isinstance(default, type):
        return default.__name__
    return default


def extract_constraints(field_info: FieldInfo) -> dict[str, Any]:
    """Extract validation constraints from field metadata."""
    constraints: dict[str, Any] = {}

    for attr in ("ge", "gt", "le", "lt", "min_length", "max_length", "pattern"):
        value = getattr(field_info, attr, None)
        if value is not None:
            constraints[attr] = value

    for metadata in getattr(field_info, "metadata", []) or []:
        for attr in ("ge", "gt", "le", "lt", "min_length", "max_length", "pattern"):
            value = getattr(metadata, attr, None)
            if value is not None:
                constraints.setdefault(attr, value)

    return constraints


def generate_model_docs(model: type[BaseModel], prefix: str = "") -> list[dict[str, Any]]:
    """Generate documentation for a Pydantic model."""
    docs = []

    for field_name, field_info in model.model_fields.items():
        # Build environment variable name
        env_var = f"{prefix}{field_name.upper()}"

        # Get field details
        field_type = get_field_type_str(field_info)
        default = format_default(field_info)

        doc = {
            "env_var": env_var,
            "field": field_name,
            "type": field_type,
            "default": default,
            "description": field_info.description or "",
            "required": field_info.is_required(),
        }

        # Add validation info if present
        constraints = extract_constraints(field_info)
        doc.update(constraints)

        docs.append(doc)

        # Recursively handle nested models
        annotation = field_info.annotation
        if is_nested_model(annotation):
            nested_docs = generate_model_docs(annotation, prefix=f"{env_var}__")
            docs.extend(nested_docs)

    return docs


def get_nested_models(config_models: Any) -> list[tuple[str, type[BaseModel], str, str]]:
    """Return the explicitly curated config.md sections."""
    return [
        (
            "Meraki Settings",
            config_models.MerakiSettings,
            "MERAKI_EXPORTER_MERAKI",
            "Core Meraki API configuration",
        ),
        (
            "Logging Settings",
            config_models.LoggingSettings,
            "MERAKI_EXPORTER_LOGGING",
            "Logging configuration",
        ),
        (
            "API Settings",
            config_models.APISettings,
            "MERAKI_EXPORTER_API",
            "Configuration for Meraki API interactions",
        ),
        (
            "Server Settings",
            config_models.ServerSettings,
            "MERAKI_EXPORTER_SERVER",
            "HTTP server configuration for the metrics endpoint",
        ),
        (
            "Webhook Settings",
            config_models.WebhookSettings,
            "MERAKI_EXPORTER_WEBHOOKS",
            "Webhook receiver configuration",
        ),
        (
            "OpenTelemetry Settings",
            config_models.OTelSettings,
            "MERAKI_EXPORTER_OTEL",
            "OpenTelemetry observability configuration",
        ),
        (
            "Monitoring Settings",
            config_models.MonitoringSettings,
            "MERAKI_EXPORTER_MONITORING",
            "Internal monitoring and alerting configuration",
        ),
        (
            "Collector Settings",
            config_models.CollectorSettings,
            "MERAKI_EXPORTER_COLLECTORS",
            "Enable/disable specific metric collectors",
        ),
        (
            "Client Settings",
            config_models.ClientSettings,
            "MERAKI_EXPORTER_CLIENTS",
            "Client data collection and DNS resolution settings",
        ),
        (
            "Cardinality Settings",
            config_models.CardinalitySettings,
            "MERAKI_EXPORTER_CARDINALITY",
            "Metric cardinality guard (series-per-family caps and shedding)",
        ),
        (
            "Scheduler Settings",
            config_models.SchedulerSettings,
            "MERAKI_EXPORTER_SCHEDULER",
            "Adaptive budget-aware endpoint scheduler (AIMD, stretch, resolve cadence)",
        ),
        (
            "Network Filter Settings",
            config_models.NetworkFilterSettings,
            "MERAKI_EXPORTER_NETWORK_FILTER",
            "Restrict which networks are scraped by name glob, ID, or tag",
        ),
    ]


def validate_nested_models(
    nested_models: list[tuple[str, type[BaseModel], str, str]], settings: type[BaseModel]
) -> None:
    """Ensure config.md sections cover exactly the nested Settings models in .env.example."""
    expected = {
        field_info.annotation
        for field_info in settings.model_fields.values()
        if isinstance(field_info.annotation, type) and issubclass(field_info.annotation, BaseModel)
    }
    documented = {model for _, model, _, _ in nested_models}
    if expected == documented:
        return

    missing = sorted(model.__name__ for model in expected - documented)
    unexpected = sorted(model.__name__ for model in documented - expected)
    details = []
    if missing:
        details.append(f"missing: {', '.join(missing)}")
    if unexpected:
        details.append(f"unexpected: {', '.join(unexpected)}")
    raise RuntimeError(f"nested_models does not match Settings: {'; '.join(details)}")


def generate_configuration_docs() -> str:
    """Generate complete configuration documentation in mkdocs style."""
    sections = []

    # Header
    sections.extend(["---", "kind: reference", "reader: operator", "---", ""])
    sections.append("# Configuration Reference")
    sections.append("")
    sections.append(
        "This document provides a comprehensive reference for all configuration options available in the Meraki Dashboard Exporter."
    )
    sections.append("")

    # Overview section
    sections.append("## Overview")
    sections.append("")
    sections.append("The exporter can be configured using environment variables.")
    sections.append("All configuration is based on Pydantic models with built-in validation.")
    sections.append("")

    # Environment variable format
    sections.append("## Environment Variable Format")
    sections.append("")
    sections.append("Configuration follows a hierarchical structure using environment variables:")
    sections.append("")
    sections.append("- **All settings**: `MERAKI_EXPORTER_{SECTION}__{SETTING}`")
    sections.append("- **Double underscore** (`__`) separates nested configuration levels")
    sections.append("")
    sections.append('!!! example "Environment Variable Examples"')
    sections.append("    ```bash")
    sections.append("    # Meraki API configuration")
    sections.append("    export MERAKI_EXPORTER_MERAKI__API_KEY=your_api_key_here")
    sections.append("    export MERAKI_EXPORTER_MERAKI__ORG_ID=123456")
    sections.append("    ")
    sections.append("    # Logging configuration")
    sections.append("    export MERAKI_EXPORTER_LOGGING__LEVEL=INFO")
    sections.append("    ")
    sections.append("    # API settings")
    sections.append("    export MERAKI_EXPORTER_API__TIMEOUT=30")
    sections.append("    export MERAKI_EXPORTER_API__CONCURRENCY_LIMIT=5")
    sections.append("    ```")
    sections.append("")

    # Nested model sections
    repo_root = find_repo_root(Path(__file__).resolve())
    config_models = load_config_models(repo_root)

    nested_models = get_nested_models(config_models)
    validate_nested_models(nested_models, load_settings_model(repo_root))

    section_notes = {
        "Webhook Settings": ("Webhooks are received on `POST /api/webhooks/meraki` when enabled."),
        "Network Filter Settings": (
            "All fields default to empty, which leaves the filter inactive (every network in every "
            "configured org is scraped). If any `INCLUDE_*` field is set, a network must match at "
            "least one include rule (by name, ID, or tag) to be considered; exclude rules are applied "
            "afterward and always win. Name fields (`INCLUDE_NAMES`/`EXCLUDE_NAMES`) are case-sensitive "
            "glob patterns (`*`/`?`). Values are comma-separated lists (or a JSON array string)."
        ),
    }

    for title, model, prefix, description in nested_models:
        sections.append(f"## {title}")
        sections.append("")
        sections.append(description)
        sections.append("")
        docs = generate_model_docs(model, f"{prefix}__")  # type: ignore[arg-type]

        if docs:
            sections.append("| Environment Variable | Type | Default | Description |")
            sections.append("|---------------------|------|---------|-------------|")
            for doc in docs:
                default = doc["default"]
                if default is None:
                    default = "_(none)_"
                if isinstance(default, list):
                    default = json.dumps(default)
                elif isinstance(default, set):
                    default = json.dumps(sorted(list(default)))

                desc = doc["description"]
                constraint_parts = []
                if "ge" in doc:
                    constraint_parts.append(f"min: {doc['ge']}")
                if "gt" in doc:
                    constraint_parts.append(f"gt: {doc['gt']}")
                if "le" in doc:
                    constraint_parts.append(f"max: {doc['le']}")
                if "lt" in doc:
                    constraint_parts.append(f"lt: {doc['lt']}")
                if "min_length" in doc:
                    constraint_parts.append(f"min_length: {doc['min_length']}")
                if "max_length" in doc:
                    constraint_parts.append(f"max_length: {doc['max_length']}")
                if "pattern" in doc:
                    constraint_parts.append(f"pattern: {doc['pattern']}")

                if constraint_parts:
                    constraints = []
                    constraints.extend(constraint_parts)
                    desc += f" ({', '.join(constraints)})"

                type_display = escape_markdown_table_delimiters(str(doc["type"]))
                desc = escape_markdown_table_delimiters(str(desc))
                sections.append(f"| `{doc['env_var']}` | `{type_display}` | `{default}` | {desc} |")
            sections.append("")

        if title in section_notes:
            sections.append(section_notes[title])
            sections.append("")

    return "\n".join(sections)


def main() -> None:
    """Main entry point."""
    repo_root = find_repo_root(Path(__file__).resolve())
    docs_path = repo_root / "docs"
    if not docs_path.exists():
        print("Could not find docs/ directory")
        return

    print("Generating configuration documentation...")

    # Generate markdown
    markdown = generate_configuration_docs()

    # Write to docs/config.md
    output_file = docs_path / "config.md"
    with open(output_file, "w") as f:
        f.write(markdown)
        f.write("\n")  # Ensure file ends with newline

    print(f"Configuration documentation written to {output_file}")


if __name__ == "__main__":
    main()
