"""Spec files: a tool's own fields, authored as YAML or JSON.

Several tools take a file of their native field names rather than growing a flag
per field (rfd3's ``--extra-spec``, alphafold3's ``--chain-spec``). They share one
shape -- a top-level mapping -- and differ only in what the keys and values mean,
so loading and shape-checking it lives here. The ``{expr}`` islands such a file may
hold are resolved per design by ``resolve_tree``.
"""

from pathlib import Path
from typing import Any

import yaml

from ..errors import SapiaError


def load_spec_mapping(
    spec_file: str | None, flag: str, holds: str = "a mapping"
) -> dict[str, Any]:
    """Parse a YAML/JSON spec file into its top-level mapping.

    Returns ``{}`` when unset or empty. YAML is a JSON superset, so ``yaml.safe_load``
    parses both. Raises ``FileNotFoundError`` for a missing path and ``ValueError``
    when the top level isn't a mapping; ``flag`` names the CLI flag in both messages
    and ``holds`` says what the mapping should hold.
    """
    if not spec_file:
        return {}
    path = Path(spec_file).expanduser()
    if not path.is_file():
        raise SapiaError(f"{flag} file not found: {spec_file}")
    data = yaml.safe_load(path.read_text())
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise SapiaError(f"{flag} must be {holds}, got {type(data).__name__}")
    return data
