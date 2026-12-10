"""Pack several designs onto one array task, for CPU tools whose per-design work is
too small to be worth a scheduler slot (or a container cold start) of its own."""

from argparse import ArgumentParser
from collections.abc import Sequence
from pathlib import Path

from prosapia.core.executors import volume_path
from prosapia.errors import SapiaError


def add_designs_per_task_arg(parser: ArgumentParser, default: int, note: str = "") -> None:
    """Add the shared ``--designs-per-task`` arg; ``note`` says what one design costs."""
    parser.add_argument(
        "--designs-per-task",
        type=int,
        default=default,
        help=f"Designs run in series per task (default {default}). {note}".rstrip()
        + " Lower it for more parallelism; the task's --time must cover all of them.",
    )


def write_task_files(
    tasks_dir: Path, members: Sequence[Sequence[str]], per_task: int
) -> list[Path]:
    """Write ``members`` (one tab-joined line each, in order) into sub-manifests
    ``tasks_dir/task_<t>.tsv`` of at most ``per_task`` lines, and return their paths
    as the task sees them, one per manifest row."""
    if per_task < 1:
        raise SapiaError("--designs-per-task must be >= 1")
    tasks_dir.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    for t, i in enumerate(range(0, len(members), per_task)):
        path = tasks_dir / f"task_{t}.tsv"
        path.write_text("".join("\t".join(m) + "\n" for m in members[i : i + per_task]))
        paths.append(volume_path(path))
    return paths
