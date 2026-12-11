import os
import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..errors import SapiaError
from .naming import EXECUTORS

DEFAULT_CONFIG = "prosapia.toml"


class CoreSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    executor: Literal[*EXECUTORS] = "slurm"  # type: ignore
    tools_dir: str = "./tools"


class ModalSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    runs_volume: str = "sapia-runs"
    shell_cpu: float = 0.25
    shell_memory: int = 1024

    volumes: dict[str, str] = {}


class SLURMSettings(BaseModel):
    """Site-wide sbatch defaults, applied only by the slurm executor and only when
    the command line leaves them unset. Per-task resources stay with the tool."""

    model_config = ConfigDict(extra="forbid")
    account: str | None = None
    partitions: str | None = None


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid")
    core: CoreSettings = Field(default_factory=CoreSettings)
    slurm: SLURMSettings = Field(default_factory=SLURMSettings)
    modal: ModalSettings = Field(default_factory=ModalSettings)
    activation: dict[str, str] = {}

    def tool_activation(self, tool_name: str) -> str:
        """The activation script for a tool, if any."""
        return self.activation.get(tool_name, "")


def load_config(path: str | os.PathLike) -> Config:

    with open(path, "rb") as f:
        raw = tomllib.load(f)
    if executor := os.environ.get("SAPIA_EXECUTOR"):
        raw.setdefault("core", {})["executor"] = executor

    try:
        cfg = Config.model_validate(raw)
    except ValidationError as e:
        raise SapiaError(f"invalid config {path}:\n{e}") from e
    # Relative to the config file, not the cwd: tasks and the Modal workstation
    # start elsewhere.
    base = Path(path).resolve().parent
    cfg.activation = {
        tool: str(base / Path(script).expanduser())
        for tool, script in cfg.activation.items()
    }
    cfg.core.tools_dir = os.pathsep.join(
        str(base / Path(d).expanduser()) for d in cfg.core.tools_dir.split(os.pathsep) if d
    )
    return cfg
