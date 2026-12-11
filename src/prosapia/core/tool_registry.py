"""Tool discovery.

A tool is a folder holding a ``spec.py`` whose ``TOOL.name`` equals the folder
name. Names come from the folders alone, so listing tools imports nothing; a
tool's ``spec.py`` is imported only when that tool is used.
"""

from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from ..errors import SapiaError

if TYPE_CHECKING:
    from .tool import Tool

BUILTIN_TOOLS_DIR = Path(__file__).parent.parent / "tools"


def load_tool(spec_py: Path) -> Tool:
    """Load a tool's ``spec.py`` as a submodule of a synthetic package rooted at
    the tool folder, so ``spec.py`` can use relative imports (``from .run import
    ...``) without polluting ``sys.path`` or colliding with other tools' modules.
    """
    tool_dir = spec_py.parent
    # Disambiguate by the tool folder's full path, not just its basename: a
    # forked tool may share a folder name with a built-in (e.g. both `alphafold3`),
    # and keying the synthetic package on the basename alone would make the fork
    # reuse the built-in's package object, resolving its relative imports against
    # the built-in directory.
    digest = hashlib.sha1(str(tool_dir.resolve()).encode()).hexdigest()[:8]
    pkg_name = f"_sapia_tool_{tool_dir.name}_{digest}"

    # Register the tool folder as a package whose ``__path__`` is the folder, so
    # its files resolve as namespaced submodules (``<pkg>.run``, ``<pkg>.collect``).
    if pkg_name not in sys.modules:
        pkg_spec = importlib.machinery.ModuleSpec(pkg_name, None, is_package=True)
        pkg_spec.submodule_search_locations = [str(tool_dir)]
        sys.modules[pkg_name] = importlib.util.module_from_spec(pkg_spec)

    mod_spec = importlib.util.spec_from_file_location(f"{pkg_name}.spec", spec_py)
    if mod_spec is None or mod_spec.loader is None:
        raise SapiaError(f"cannot load tool spec {spec_py}")
    mod = importlib.util.module_from_spec(mod_spec)
    sys.modules[mod_spec.name] = mod  # let relative imports resolve the parent
    mod_spec.loader.exec_module(mod)
    tool = mod.TOOL
    if tool.name != tool_dir.name:
        raise SapiaError(
            f"{spec_py}: tool name {tool.name!r} must match its folder name "
            f"{tool_dir.name!r}",
            hint="rename the folder or the tool",
        )
    return tool


def tool_specs(*tools_dirs: Path) -> dict[str, Path]:
    """Map each tool name (its folder name) to its ``spec.py``, without importing.

    Dirs are scanned in order and merged, so a tool in a *later* dir overrides a
    same-named tool from an earlier one (user tools shadow built-ins).
    """
    specs: dict[str, Path] = {}
    for d in tools_dirs:
        if d.is_dir():
            specs.update((f.parent.name, f) for f in sorted(d.glob("*/spec.py")))
    return specs


def discover(*tools_dirs: Path) -> dict[str, Tool]:
    """Load every tool found across ``tools_dirs``, keyed by name (see ``tool_specs``)."""
    return {name: load_tool(f) for name, f in tool_specs(*tools_dirs).items()}


def get_builtin(tool_name: str) -> Tool:
    """Return the built-in tool with the given name, or raise KeyError."""
    return load_tool(tool_specs(BUILTIN_TOOLS_DIR)[tool_name])
