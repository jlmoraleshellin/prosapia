"""Executors: run a tool's task script once per manifest line on some scheduler.

The manifest and the task script (``<tool>.sh``) are the scheduler-agnostic tool
contract: task N reads manifest line N (via ``SAPIA_TASK_ID`` in the prelude). An
executor is a plain function ``ExecutorFn(ctx) -> None`` that owns only the
scheduling -- how the manifest is split and how each task gets launched.
"""

from .base import get_executor, SubmitCtx, volume_path  # noqa: F401
