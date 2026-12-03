"""Executors: run a tool's task script once per manifest line on some scheduler.

The manifest and the task script (``<tool>.sh``) are the scheduler-agnostic tool
contract: task N reads manifest line N (via ``SAPIA_TASK_ID`` in the prelude). An
executor is a plain function ``ExecutorFn(ctx) -> None`` that owns only the
scheduling -- how the manifest is split and how each task gets launched.
"""

from __future__ import annotations

import importlib
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Callable, Sequence

from ..naming import EXECUTORS

if TYPE_CHECKING:
    from ..base_run import CommonArgs, ManifestRow
    from ..config import Config

# Sourced by every tool's .sh (via $SAPIA_PRELUDE) for shared task scaffolding. See core/scripts/sapia_task_prelude.sh.
PRELUDE_PATH = Path(__file__).parent.parent / "scripts" / "sapia_task_prelude.sh"

# Where the runs Volume is mounted in every Modal container (workstation and tasks).
RUNS_MOUNT = "/runs"


@dataclass
class SubmitCtx:
    """Everything an executor needs to launch one submission."""

    args: "CommonArgs"
    cfg: "Config"
    tool_name: str
    rows: "Sequence[ManifestRow]"
    manifest_base: Path
    out_dir: Path
    log_dir: Path

    @property
    def script(self) -> Path:
        return Path(self.args.script)

    def task_env(self, scheduler: str) -> dict[str, str]:
        """Env every task needs, whatever the scheduler (``SAPIA_TASK_ID`` excluded)."""
        return {
            "SAPIA_PRELUDE": str(PRELUDE_PATH),
            "SAPIA_TOOL_DIR": str(self.script.resolve().parent),
            "SAPIA_TOOL": self.tool_name,
            "SAPIA_SCHEDULER": scheduler,
            # The submit interpreter, for sapia_activate_workspace. Not resolved: a
            # venv's python is a symlink and only the link's path sits in the venv.
            "SAPIA_PYTHON": sys.executable,
            "SAPIA_ACTIVATE": self.cfg.tool_activation(self.tool_name),
        }


ExecutorFn = Callable[[SubmitCtx], None]


# name -> module under prosapia.core.executors defining ``submit``. Imported lazily
# so optional scheduler SDKs (modal) are only needed when that executor is used.
def _executor_module(name: str) -> ModuleType:
    if name not in EXECUTORS:
        raise ValueError(f"Unknown executor {name!r}. Available: {', '.join(EXECUTORS)}.")
    return importlib.import_module(f"{__name__}.{name}")


def get_executor(name: str) -> ExecutorFn:
    return _executor_module(name).submit


def write_manifest(path: Path, rows: "Sequence[ManifestRow]") -> None:
    """Manifest is tab-separated"""
    with open(path, "w") as f:
        for row in rows:
            f.write("\t".join(str(v) for v in row) + "\n")


def volume_path(path: str | os.PathLike) -> Path:
    """Absolute path in the runs mount's form. Modal mounts Volumes as symlinks into
    internal /__modal/volumes/... paths, and the workstation shell starts in that
    physical dir, so paths under the mount's real path are mapped back to the mount.
    Off Modal there is no mount and this is just ``abspath``."""
    p = os.path.abspath(path)
    real = os.path.realpath(RUNS_MOUNT)
    if p == real or p.startswith(real + os.sep):
        p = RUNS_MOUNT + p[len(real) :]
    return Path(p)
