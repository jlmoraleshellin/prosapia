"""Modal workstation: a small prosapia container with the runs Volume mounted.

Opened with ``sapia modal-shell`` (``modal shell <this file>::workstation``), which
reuses the ``workstation`` function's image and volumes. Inside it ``sapia``
runs unchanged against run_dirs on the Volume (cwd is the mount), and
``sapia run ... --executor modal`` fans tasks out to the tools' own images. Nothing
is stored on the local machine.

This module runs twice: locally, where it reads the prosapia config of the directory
``sapia modal-shell`` is run in, and again in the container. The config file is
shipped at its local absolute path and the container's ``sapia`` launcher names it, so
``sapia`` inside loads the same file and its relative paths (tools dirs) resolve to the same places.
"""

import importlib.metadata
import shlex
import sys
from pathlib import Path

import modal

from prosapia.cli.cli import tools_dirs
from prosapia.core.config import DEFAULT_CONFIG, Config, load_config
from prosapia.core.executors.base import RUNS_MOUNT
from prosapia.core.executors.modal import get_runs_volume

# The local Python, so the workstation resolves the same dependency set.
PYTHON_VERSION = f"{sys.version_info.major}.{sys.version_info.minor}"

CONFIG_PATH = Path(DEFAULT_CONFIG).resolve()
cfg = load_config(CONFIG_PATH) if CONFIG_PATH.is_file() else Config()


def _dependencies() -> list[str]:
    """prosapia's runtime requirements (no extras) plus the local modal client."""
    requires = importlib.metadata.requires("prosapia") or []
    return [r for r in requires if "extra ==" not in r] + [
        f"modal=={importlib.metadata.version('modal')}"
    ]


def _launcher(config: Path | None) -> str:
    """Shell command writing ``sapia``: prosapia runs from source, not installed, and
    the launcher names the shipped config, since the workstation's cwd is the mount."""
    call = f"main(config={str(config)!r})" if config else "main()"
    # Literal \n escapes, expanded by printf: an image build step must be one line.
    script = f'#!/bin/sh\\nexec python -c "from prosapia.cli.cli import main; {call}" "$@"\\n'
    return f"printf '%b' {shlex.quote(script)} > /usr/local/bin/sapia"


def _image() -> modal.Image:
    user_tool_dirs = [d.resolve() for d in tools_dirs(cfg.core.tools_dir)[1:] if d.is_dir()]
    has_config = CONFIG_PATH.is_file()

    image = (
        modal.Image.debian_slim(python_version=PYTHON_VERSION)
        .uv_pip_install(*_dependencies())
        .run_commands(
            _launcher(CONFIG_PATH if has_config else None),
            "chmod +x /usr/local/bin/sapia",
        )
        .env({"SAPIA_EXECUTOR": "modal"})
        .workdir(RUNS_MOUNT)
        # Whole package, not just .py: the prelude, tools' .sh and templates too.
        .add_local_python_source("prosapia", ignore=["**/__pycache__/**"])
    )
    for d in user_tool_dirs:
        image = image.add_local_dir(d, remote_path=str(d))
    if has_config:
        image = image.add_local_file(CONFIG_PATH, remote_path=str(CONFIG_PATH))
    return image


app = modal.App("sapia-workstation")

workstation_function = app.function(
    image=_image(),
    volumes={RUNS_MOUNT: get_runs_volume(cfg.modal.runs_volume)},
    cpu=cfg.modal.shell_cpu,
    memory=cfg.modal.shell_memory,
    timeout=24 * 3600,
)


@workstation_function
def workstation() -> None:
    """Spec for ``modal shell``; never called."""


@workstation_function
def shell() -> int:
    """Interactive shell, in a *function* container rather than a Sandbox.

    ``modal.interact()`` asks the server for a PTY and wires it to the local terminal;
    it only works when the app was started with ``interactive=True``. Running the shell
    here rather than through ``modal shell`` is what lets a submit typed inside it flush
    the Volume with one commit, which a Sandbox may not do.
    """
    import subprocess

    modal.interact()
    return subprocess.run(["bash", "-l"], cwd=RUNS_MOUNT).returncode


@workstation_function
def run_cmd(cmd: str) -> int:
    """Run one command in the workstation, as a *function* container.

    ``modal shell`` gives a Sandbox, and the server refuses ``Volume.commit()`` from
    one. A function container may commit, which lets a submit inside it flush
    everything it staged with a single call instead of uploading the staged files one
    by one -- the difference between one request and ten thousand on a large run.
    """
    import subprocess

    return subprocess.run(["bash", "-lc", cmd], cwd=RUNS_MOUNT).returncode
