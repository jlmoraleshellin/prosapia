"""SLURM executor: one ``sbatch --array`` per manifest chunk, chained so ``%N`` caps the run."""

from __future__ import annotations

import os
import shlex
import subprocess

from ... import ui
from ...errors import SapiaError
from .base import SubmitCtx

SLURM_MAX_ARRAY_SIZE = int(os.getenv("SLURM_MAX_ARRAY_SIZE", 1000))


def _account(ctx: SubmitCtx) -> str | None:
    """``--account``, else the config's ``[slurm] account``."""
    return ctx.args.account or ctx.cfg.slurm.account


def _partition(ctx: SubmitCtx) -> str | None:
    """``--partition``, else the config's ``[slurm] partitions`` for GPU tasks."""
    if ctx.args.partition:
        return ctx.args.partition
    return ctx.cfg.slurm.partitions if ctx.args.gpus_per_task > 0 else None


def submit(ctx: SubmitCtx) -> str:
    """Submit the manifest as arrays of at most SLURM_MAX_ARRAY_SIZE tasks, each
    waiting on the previous one, so ``%N`` caps the whole run."""
    offsets = range(0, ctx.n_tasks, SLURM_MAX_ARRAY_SIZE)
    job_ids: list[str] = []
    for i, offset in enumerate(offsets, 1):
        if len(offsets) > 1:
            ui.update(f"sending array {i}/{len(offsets)} to slurm")
        n_tasks = min(SLURM_MAX_ARRAY_SIZE, ctx.n_tasks - offset)
        after = job_ids[-1] if job_ids else None
        job_ids.append(_submit_array(ctx, n_tasks, offset, after=after))
        ctx.accepted()
    if len(job_ids) == 1:
        return f"to slurm (job {job_ids[0]})"
    return f"to slurm (jobs {', '.join(job_ids)}, chained)"


def _submit_array(ctx: SubmitCtx, n_tasks: int, offset: int, after: str | None) -> str:
    """Submit one array covering manifest lines offset+1 .. offset+n_tasks; return its job id."""
    args = ctx.args
    cmd = [
        "sbatch",
        "--parsable",
        f"--account={account}" if (account := _account(ctx)) else "",
        f"--array=1-{n_tasks}%{args.max_concurrent}",
        f"--partition={partition}" if (partition := _partition(ctx)) else "",
        f"--dependency=afterany:{after}" if after else "",
        f"--gres=gpu:{args.gpus_per_task}" if args.gpus_per_task > 0 else "",
        f"--cpus-per-task={args.cpus_per_task}" if args.cpus_per_task else "",
        f"--time={args.time}" if args.time else "",
        f"--mem={args.mem}" if args.mem else "",
        f"--output={ctx.log_dir}/{ctx.script.stem}_%A_%a.out",
        f"--error={ctx.log_dir}/{ctx.script.stem}_%A_%a.err",
        str(ctx.script),
        str(ctx.manifest_base),
        str(ctx.out_dir),
    ]
    cmd = [c for c in cmd if c]
    ui.debug(shlex.join(cmd))
    env = {**os.environ, **ctx.task_env("slurm"), "SAPIA_TASK_OFFSET": str(offset)}
    result = subprocess.run(cmd, env=env, capture_output=True, text=True)
    if result.returncode != 0:
        raise SapiaError(
            f"sbatch exited {result.returncode}: {result.stderr.strip()}",
            hint="rerun with -v to see the sbatch command",
        )
    job_id = result.stdout.strip().split(";")[0]  # --parsable prints "jobid[;cluster]"
    ui.debug(f"array {job_id}: manifest lines {offset + 1}-{offset + n_tasks}")
    return job_id
