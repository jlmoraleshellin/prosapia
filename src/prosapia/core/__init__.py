"""Public API of ``prosapia.core``.

Names load on first access (PEP 562), so importing a light submodule such as
``prosapia.core.config`` doesn't import pandas and the drivers with it.
"""

from importlib import import_module
from typing import TYPE_CHECKING

_EXPORTS = {
    "base_collect": [
        "Collected",
        "CollectArgs",
        "CollectCtx",
        "CollectEach",
        "CollectorFactory",
        "CollectResult",
        "DesignCtx",
        "build_collect_parser",
        "by_design",
        "collect_from_args",
        "drop_collected",
    ],
    "base_parser": ["base_parser"],
    "base_run": [
        "CommonArgs",
        "ManifestCtx",
        "build_run_parser",
        "run_from_args",
        "write_run_meta",
    ],
    "data_manager": [
        "Table",
        "DataManager",
        "LookupFn",
        "RegistryManager",
        "clean_ready",
    ],
    "naming": [
        "GEN",
        "MERGE_SOURCE",
        "PARENT_TABLE",
        "PARENT_NAME",
        "ROOT_DESIGNS_KEY",
        "ROOT_PARENT",
        "RUN_META_FILENAME",
        "EXECUTORS",
        "build_tool_leaf",
        "path_column",
        "resolve_dir_name",
        "status_column",
    ],
    "tool": ["Tool", "ToolMetadata"],
    "tool_registry": ["get_builtin"],
    "config": ["load_config", "Config"],
}
_MODULE_OF = {name: mod for mod, names in _EXPORTS.items() for name in names}
__all__ = sorted(_MODULE_OF)


def __getattr__(name: str):
    if name not in _MODULE_OF:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(f".{_MODULE_OF[name]}", __name__), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))


if TYPE_CHECKING:
    from .base_collect import (  # noqa: F401
        Collected,
        CollectArgs,
        CollectCtx,
        CollectEach,
        CollectorFactory,
        CollectResult,
        DesignCtx,
        build_collect_parser,
        by_design,
        collect_from_args,
        drop_collected,
    )
    from .base_parser import base_parser  # noqa: F401
    from .base_run import (  # noqa: F401
        CommonArgs,
        ManifestCtx,
        build_run_parser,
        run_from_args,
        write_run_meta,
    )
    from .config import Config, load_config  # noqa: F401
    from .data_manager import (  # noqa: F401
        DataManager,
        LookupFn,
        RegistryManager,
        Table,
        clean_ready,
    )
    from .naming import (  # noqa: F401
        EXECUTORS,
        GEN,
        MERGE_SOURCE,
        PARENT_NAME,
        PARENT_TABLE,
        ROOT_DESIGNS_KEY,
        ROOT_PARENT,
        RUN_META_FILENAME,
        build_tool_leaf,
        path_column,
        resolve_dir_name,
        status_column,
    )
    from .tool import Tool, ToolMetadata  # noqa: F401
    from .tool_registry import get_builtin  # noqa: F401
