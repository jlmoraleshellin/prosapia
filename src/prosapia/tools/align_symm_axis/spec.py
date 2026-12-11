from pathlib import Path

from prosapia.core import Tool

from .collect_align_symm_axis import collect_align_symm_axis
from .run_align_symm_axis import (
    add_run_align_symm_axis_args,
    build_align_symm_axis_manifest,
)

TOOL = Tool(
    name="align_symm_axis",
    action="update",
    description="Align symmetric assemblies onto the +Z axis.",
    default_script=str(Path(__file__).parent / "align_symm_axis.sh"),
    default_input_column="make_symmdef_path",
    build_manifest_fn=build_align_symm_axis_manifest,
    add_run_args_fn=add_run_align_symm_axis_args,
    collect_fn=collect_align_symm_axis,
)
