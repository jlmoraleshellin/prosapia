"""Executors + task prelude: SLURM argv, prelude contract, and Modal fan-out (stubbed)."""

import subprocess
import sys
import types
import json
import re
import shutil
from argparse import Namespace
from pathlib import Path

import pytest

import prosapia.core.executors as executors
from prosapia.core.base_run import write_manifest
from prosapia.errors import SapiaError
from prosapia.core.config import Config
from prosapia.core.executors import SubmitCtx, get_executor, volume_path
from prosapia.core.executors.base import PRELUDE_PATH
from prosapia.core.executors import local as local_exec
from prosapia.core.executors import modal as modal_exec
from prosapia.core.executors import slurm
from prosapia.core.tool_registry import BUILTIN_TOOLS_DIR, discover


def _args(tmp_path: Path, **overrides) -> Namespace:
    base = dict(
        run_dir=tmp_path,
        script=tmp_path / "tool" / "mytool.sh",
        partition=None,
        account=None,
        max_concurrent=40,
        gpus_per_task=1,
        cpus_per_task=None,
        time=None,
        mem=None,
        modal_gpu=None,
    )
    base.update(overrides)
    return Namespace(**base)


def _cfg(**modal) -> Config:
    return Config.model_validate({"modal": {"runs_volume": "runs", **modal}})


def _ctx(tmp_path: Path, rows, cfg: Config | None = None, **overrides) -> SubmitCtx:
    """A SubmitCtx whose manifest is already written, as run_from_args leaves it."""
    (tmp_path / "tool").mkdir(exist_ok=True)
    (tmp_path / "out" / "logs").mkdir(parents=True, exist_ok=True)
    manifest = tmp_path / "mytool_manifest.txt"
    write_manifest(manifest, rows)
    return SubmitCtx(
        args=_args(tmp_path, **overrides),
        cfg=cfg or _cfg(),
        tool_name="mytool",
        n_tasks=len(rows),
        manifest_base=manifest,
        out_dir=tmp_path / "out",
        log_dir=tmp_path / "out" / "logs",
    )


@pytest.fixture
def sbatch_calls(monkeypatch):
    """Records each sbatch call; job ids are 101, 102, ... in submit order."""
    calls = []

    def fake_run(cmd, env=None, **_):
        calls.append((cmd, env))
        return subprocess.CompletedProcess(cmd, 0, stdout=f"{100 + len(calls)}\n")

    monkeypatch.setattr(slurm.subprocess, "run", fake_run)
    return calls


# ── SLURM ─────────────────────────────────────────────────────────────────────


def test_get_executor_rejects_unknown():
    with pytest.raises(ValueError, match="Unknown executor"):
        get_executor("pbs")


def test_slurm_argv_matches_pre_refactor(tmp_path, sbatch_calls):
    ctx = _ctx(
        tmp_path,
        [("a", "x"), ("b", "y")],
        cfg=Config(activation={"mytool": "/site/mytool.sh", "other": "/site/o.sh"}),
        account="acc",
        cpus_per_task=4,
        time="01:00:00",
        mem="8G",
    )
    get_executor("slurm")(ctx)

    [(cmd, env)] = sbatch_calls
    assert cmd == [
        "sbatch",
        "--parsable",
        "--account=acc",
        "--array=1-2%40",
        "--gres=gpu:1",
        "--cpus-per-task=4",
        "--time=01:00:00",
        "--mem=8G",
        f"--output={ctx.log_dir}/mytool_%A_%a.out",
        f"--error={ctx.log_dir}/mytool_%A_%a.err",
        str(ctx.script),
        str(ctx.manifest_base),
        str(ctx.out_dir),
    ]
    assert env["SAPIA_PRELUDE"] == str(PRELUDE_PATH)
    assert env["SAPIA_TOOL_DIR"] == str(ctx.script.resolve().parent)
    assert env["SAPIA_TOOL"] == "mytool"
    assert env["SAPIA_SCHEDULER"] == "slurm"
    assert env["SAPIA_PYTHON"] == sys.executable
    assert env["SAPIA_ACTIVATE"] == "/site/mytool.sh"  # only this tool's script
    assert not any(k.startswith("SAPIA_ACTIVATE_") for k in env)
    assert env["SAPIA_TASK_OFFSET"] == "0"


def test_slurm_cpu_only_drops_gres(tmp_path, sbatch_calls):
    get_executor("slurm")(_ctx(tmp_path, [("a",)], gpus_per_task=0))
    [(cmd, _)] = sbatch_calls
    assert not any(c.startswith("--gres") for c in cmd)


def test_slurm_chains_chunks_over_one_manifest(tmp_path, sbatch_calls, monkeypatch):
    monkeypatch.setattr(slurm, "SLURM_MAX_ARRAY_SIZE", 2)
    ctx = _ctx(tmp_path, [(str(i),) for i in range(5)])
    get_executor("slurm")(ctx)

    def flags(prefix):
        return [[c for c in cmd if c.startswith(prefix)] for cmd, _ in sbatch_calls]

    assert flags("--array") == [
        ["--array=1-2%40"],
        ["--array=1-2%40"],
        ["--array=1-1%40"],
    ]
    # Each chunk waits for the whole previous array, so %40 caps the run.
    assert flags("--dependency") == [
        [],
        ["--dependency=afterany:101"],
        ["--dependency=afterany:102"],
    ]
    # Every chunk reads the one manifest, offset into it by the lines before it.
    assert {cmd[-2] for cmd, _ in sbatch_calls} == {str(ctx.manifest_base)}
    assert [env["SAPIA_TASK_OFFSET"] for _, env in sbatch_calls] == ["0", "2", "4"]


def test_slurm_parsable_job_id_drops_cluster(tmp_path, monkeypatch):
    calls = []

    def fake_run(cmd, env=None, **_):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout=f"{len(calls)}7;cluster\n")

    monkeypatch.setattr(slurm.subprocess, "run", fake_run)
    monkeypatch.setattr(slurm, "SLURM_MAX_ARRAY_SIZE", 1)
    get_executor("slurm")(_ctx(tmp_path, [("a",), ("b",)]))
    assert "--dependency=afterany:17" in calls[1]


def test_slurm_raises_with_sbatch_stderr(tmp_path, monkeypatch):
    def fake_run(cmd, env=None, **_):
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="invalid partition\n")

    monkeypatch.setattr(slurm.subprocess, "run", fake_run)
    ctx = _ctx(tmp_path, [("a",)])
    ctx.accepted = lambda: pytest.fail("nothing was queued")
    with pytest.raises(SapiaError, match="sbatch exited 1: invalid partition"):
        get_executor("slurm")(ctx)


def test_slurm_accepts_after_each_array_it_queued(tmp_path, monkeypatch):
    # A refused later chunk must not roll back the arrays already queued.
    calls, accepted = [], []

    def fake_run(cmd, env=None, **_):
        calls.append(cmd)
        if len(calls) == 2:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="QOS limit\n")
        return subprocess.CompletedProcess(cmd, 0, stdout="101\n")

    monkeypatch.setattr(slurm.subprocess, "run", fake_run)
    monkeypatch.setattr(slurm, "SLURM_MAX_ARRAY_SIZE", 1)
    ctx = _ctx(tmp_path, [("a",), ("b",)])
    ctx.accepted = lambda: accepted.append(len(calls))
    with pytest.raises(SapiaError, match="QOS limit"):
        get_executor("slurm")(ctx)
    assert accepted == [1]


def test_slurm_config_account_unless_the_flag_sets_one(tmp_path, sbatch_calls):
    cfg = Config(slurm={"account": "site-acc"})
    get_executor("slurm")(_ctx(tmp_path, [("a",)], cfg=cfg))
    get_executor("slurm")(_ctx(tmp_path, [("a",)], cfg=cfg, account="mine"))
    accounts = [[c for c in cmd if c.startswith("--account")] for cmd, _ in sbatch_calls]
    assert accounts == [["--account=site-acc"], ["--account=mine"]]


def test_slurm_config_partitions_apply_to_gpu_tasks_only(tmp_path, sbatch_calls):
    cfg = Config(slurm={"partitions": "a,b"})
    get_executor("slurm")(_ctx(tmp_path, [("x",)], cfg=cfg, gpus_per_task=1))
    get_executor("slurm")(_ctx(tmp_path, [("x",)], cfg=cfg, gpus_per_task=0))
    get_executor("slurm")(_ctx(tmp_path, [("x",)], cfg=cfg, partition="c,d"))
    parts = [[c for c in cmd if c.startswith("--partition=")] for cmd, _ in sbatch_calls]
    # The config's partitions for a GPU task; none for a CPU-only one (the config
    # holds GPU partitions); the flag wins over the config.
    assert parts == [["--partition=a,b"], [], ["--partition=c,d"]]


def test_slurm_partition_is_one_array_passed_through(tmp_path, sbatch_calls):
    get_executor("slurm")(_ctx(tmp_path, [(str(i),) for i in range(5)], partition="a,b"))
    [(cmd, _)] = sbatch_calls
    assert "--partition=a,b" in cmd
    assert "--array=1-5%40" in cmd


def test_slurm_config_leaves_per_task_resources_to_the_tool(tmp_path, sbatch_calls):
    # Nothing in [slurm] reaches cpus/mem/time: the tool's #SBATCH lines keep them.
    get_executor("slurm")(_ctx(tmp_path, [("a",)], cfg=Config(slurm={"account": "x"})))
    [(cmd, _)] = sbatch_calls
    assert not any(c.startswith(("--cpus-per-task", "--mem", "--time")) for c in cmd)


# ── Prelude ───────────────────────────────────────────────────────────────────


def _run_prelude(tmp_path: Path, body: str, env: dict) -> subprocess.CompletedProcess:
    manifest = tmp_path / "manifest.txt"
    manifest.write_text("first\tA\nsecond\tB\n")
    script = tmp_path / "task.sh"
    script.write_text(f'set -euo pipefail\nsource "$SAPIA_PRELUDE"\n{body}\n')
    return subprocess.run(
        ["bash", str(script), str(manifest), str(tmp_path / "out")],
        env={"PATH": "/usr/bin:/bin", "SAPIA_PRELUDE": str(PRELUDE_PATH), **env},
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )


def test_prelude_modal_selects_line_and_skips_activation(tmp_path):
    r = _run_prelude(
        tmp_path,
        'sapia_activate\necho "$SAPIA_TASK_ID|$SAPIA_LINE|${ACTIVATED:-no}"',
        {"SAPIA_TASK_ID": "2", "SAPIA_SCHEDULER": "modal"},
    )
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "2|second\tB|no"


def test_prelude_offsets_array_id_into_shared_manifest(tmp_path):
    # A chained chunk's array restarts at 1; its offset maps it to the global line.
    r = _run_prelude(
        tmp_path,
        'echo "$SAPIA_TASK_ID|$SAPIA_LINE"',
        {"SLURM_ARRAY_TASK_ID": "1", "SAPIA_TASK_OFFSET": "1"},
    )
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "2|second\tB"


def test_prelude_slurm_falls_back_to_array_id_and_activates(tmp_path):
    act = tmp_path / "act.sh"
    act.write_text("ACTIVATED=yes\necho $UNSET_IN_ACTIVATION >/dev/null\n")
    r = _run_prelude(
        tmp_path,
        'sapia_activate\necho "$SAPIA_SCHEDULER|$SAPIA_LINE|$ACTIVATED"',
        {"SLURM_ARRAY_TASK_ID": "1", "SAPIA_ACTIVATE": str(act)},
    )
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "slurm|first\tA|yes"


def test_prelude_fails_when_activation_unset(tmp_path):
    r = _run_prelude(
        tmp_path,
        "sapia_activate\necho reached",
        {"SLURM_ARRAY_TASK_ID": "1", "SAPIA_TOOL": "mytool"},
    )
    assert r.returncode != 0
    assert "reached" not in r.stdout
    assert "set [activation] mytool in your prosapia config" in r.stderr


def test_prelude_activates_workspace_env(tmp_path):
    python = tmp_path / "venv" / "bin" / "python"
    r = _run_prelude(
        tmp_path,
        'sapia_activate_workspace\necho "$VIRTUAL_ENV|$PATH|${PYTHONHOME:-unset}"',
        {"SLURM_ARRAY_TASK_ID": "1", "SAPIA_PYTHON": str(python), "PYTHONHOME": "/x"},
    )
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == f"{tmp_path / 'venv'}|{python.parent}:/usr/bin:/bin|unset"


def test_prelude_workspace_skipped_under_modal(tmp_path):
    r = _run_prelude(
        tmp_path,
        'sapia_activate_workspace\necho "${VIRTUAL_ENV:-none}"',
        {"SAPIA_TASK_ID": "1", "SAPIA_SCHEDULER": "modal"},
    )
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "none"


# ── Modal (stubbed SDK) ───────────────────────────────────────────────────────


class _FakeImage:
    def __init__(self):
        self.local = []

    def add_local_file(self, local, remote_path):
        self.local.append((str(local), remote_path))
        return self

    def add_local_dir(self, local, remote_path):
        self.local.append((str(local), remote_path))
        return self


class _FakeBatch:
    def __init__(self, volume, force):
        self.volume, self.force = volume, force

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def put_file(self, local, remote):
        self.volume.uploads.append((str(local), remote))


class _FakeVolume:
    def __init__(self, name):
        self.name = name
        self.commits = 0
        self.uploads = []
        # Sandboxes and laptops are refused by the server; function containers are not.
        self.commit_fails = False

    def commit(self):
        if self.commit_fails:
            raise RuntimeError("commit() can only be called on a mounted volume")
        self.commits += 1

    def batch_upload(self, force=False):
        return _FakeBatch(self, force)


class _FakeFunction:
    def __init__(self, fn, kwargs):
        self.fn, self.kwargs, self.spawned = fn, kwargs, None

    def spawn_map(self, inputs, kwargs):
        self.spawned = list(inputs)
        self.task_kwargs = kwargs

    def task(self, task_id):
        return self.fn(task_id, **self.task_kwargs)


class _FakeApp:
    last = None

    def __init__(self, name):
        self.name = name
        self.app_id = "ap-test"
        self.run_kwargs = None
        _FakeApp.last = self

    def function(self, **kwargs):
        def deco(fn):
            self.fn = _FakeFunction(fn, kwargs)
            return self.fn

        return deco

    def run(self, **kwargs):
        self.run_kwargs = kwargs
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def fake_modal(monkeypatch):
    volumes = {}

    def from_name(name, **kwargs):
        vol = volumes.setdefault(name, _FakeVolume(name))
        vol.from_name_kwargs = kwargs
        return vol

    mod = types.SimpleNamespace(
        App=_FakeApp,
        Volume=types.SimpleNamespace(from_name=from_name),
    )
    monkeypatch.setitem(sys.modules, "modal", mod)
    return volumes


def _modal_tool(tmp_path: Path) -> Path:
    tool_dir = tmp_path / "tool"
    tool_dir.mkdir(exist_ok=True)
    (tool_dir / "modal_image.py").write_text(
        "import sys\n"
        "RESOURCES = {'gpu': 'L4', 'cpu': 2, 'memory': '4G', 'timeout': '00:30:00'}\n"
        "def image():\n"
        "    return sys.modules['_test_fake_image']()\n"
    )
    script = tool_dir / "mytool.sh"
    script.write_text(
        'set -euo pipefail\nsource "$SAPIA_PRELUDE"\n'
        "sapia_activate\n"
        'echo "$SAPIA_SCHEDULER $SAPIA_TOOL $SAPIA_TASK_ID $SAPIA_LINE $PWD"\n'
    )
    return script


def test_modal_submit_fans_out_and_runs_script(tmp_path, fake_modal, monkeypatch):
    monkeypatch.setitem(sys.modules, "_test_fake_image", _FakeImage)
    monkeypatch.setattr(executors.base, "RUNS_MOUNT", str(tmp_path))
    # The client's cwd must not leak into the task: tasks run from the mount.
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    script = _modal_tool(tmp_path)

    ctx = _ctx(tmp_path, [("a",), ("b",), ("c",)], script=script, max_concurrent=7)
    seen = []
    ctx.accepted = lambda: seen.append(_FakeApp.last.fn.spawned)
    get_executor("modal")(ctx)
    assert seen == [None]  # accepted once, just before spawn_map

    app = _FakeApp.last
    assert app.name == "sapia-mytool"
    assert app.run_kwargs == {"detach": True}
    assert app.fn.spawned == [1, 2, 3]
    kw = app.fn.kwargs
    assert kw["max_containers"] == 7
    assert "serialized" not in kw
    assert kw["gpu"] == "L4"
    assert kw["cpu"] == 2.0
    assert kw["memory"] == 4096
    assert kw["timeout"] == 1800
    assert kw["volumes"] == {str(tmp_path): fake_modal["runs"]}
    assert fake_modal["runs"].from_name_kwargs == {
        "create_if_missing": True,
        "version": 2,
    }
    assert "secrets" not in kw
    assert (str(PRELUDE_PATH), str(PRELUDE_PATH)) in kw["image"].local
    # The manifest goes through the Volume API too: a mount write alone can be
    # outrun by spawn_map.
    # One commit covers the manifest and anything else staged, so nothing is uploaded.
    assert fake_modal["runs"].uploads == []
    assert fake_modal["runs"].commits == 1

    # Run one task's function locally: the unchanged script runs with modal env.
    assert app.fn.task(2) == 0
    out = (ctx.log_dir / "mytool_2.out").read_text().strip()
    assert out == f"modal mytool 2 b {tmp_path}"
    assert (ctx.log_dir / "mytool_2.exit").read_text() == "0\n"
    assert fake_modal["runs"].commits == 2  # submit flushed, then the task committed
    assert json.loads((ctx.log_dir / "mytool_modal.json").read_text()) == {
        "app_id": "ap-test",
        "n_tasks": 3,
    }


def test_modal_task_records_failures(tmp_path, fake_modal, monkeypatch):
    monkeypatch.setitem(sys.modules, "_test_fake_image", _FakeImage)
    monkeypatch.setattr(executors.base, "RUNS_MOUNT", str(tmp_path))
    script = _modal_tool(tmp_path)
    script.write_text('source "$SAPIA_PRELUDE"\nexit 3\n')
    ctx = _ctx(tmp_path, [("a",)], script=script)
    get_executor("modal")(ctx)
    run_task = _FakeApp.last.fn.task

    assert run_task(1) == 3
    assert (ctx.log_dir / "mytool_1.exit").read_text() == "3\n"

    # The wrapper itself failing (here: no log dir) still leaves an .exit behind.
    shutil.rmtree(ctx.log_dir)
    ctx.log_dir.mkdir()
    (ctx.log_dir / "mytool_1.out").mkdir()  # can't be opened as a file
    with pytest.raises(IsADirectoryError):
        run_task(1)
    assert (ctx.log_dir / "mytool_1.exit").read_text() == "255\n"
    assert fake_modal["runs"].commits == 3  # submit, then both task attempts


def test_modal_keeps_symlinked_mount_paths(tmp_path, fake_modal, monkeypatch):
    # In a Modal container the mount is a symlink into /__modal/volumes/<id>.
    monkeypatch.setitem(sys.modules, "_test_fake_image", _FakeImage)
    target = tmp_path / "vo-internal"
    target.mkdir()
    mount = tmp_path / "runs"
    mount.symlink_to(target)
    monkeypatch.setattr(executors.base, "RUNS_MOUNT", str(mount))
    # The workstation shell starts in the physical dir, not the mount.
    monkeypatch.chdir(target)
    script = _modal_tool(tmp_path)

    (mount / "out" / "logs").mkdir(parents=True)
    write_manifest(Path("mytool_manifest.txt"), [("a",)])
    ctx = SubmitCtx(
        args=_args(Path("."), script=script),
        cfg=_cfg(),
        tool_name="mytool",
        n_tasks=1,
        manifest_base=Path("mytool_manifest.txt"),
        out_dir=Path("out"),
        log_dir=Path("out/logs"),
    )
    get_executor("modal")(ctx)

    assert _FakeApp.last.fn.task(1) == 0
    out = (target / "out" / "logs" / "mytool_1.out").read_text().split()
    # Task sees the out_dir via the mount path, never the symlink target.
    assert out[-1] == str(mount)
    paths = _FakeApp.last.fn.task_kwargs
    for name in ("manifest", "out_dir", "log_prefix"):
        assert paths[name].startswith(str(mount)), (name, paths[name])


def test_modal_submit_fails_when_it_cannot_commit(tmp_path, fake_modal, monkeypatch):
    # Refused anywhere but a function container. Failing here beats tasks that start,
    # read a file the backend does not have yet, and exit 0 having written nothing.
    monkeypatch.setitem(sys.modules, "_test_fake_image", _FakeImage)
    monkeypatch.setattr(executors.base, "RUNS_MOUNT", str(tmp_path))
    script = _modal_tool(tmp_path)
    ctx = _ctx(tmp_path, [("a",)], script=script)
    fake_modal.setdefault("runs", _FakeVolume("runs")).commit_fails = True

    with pytest.raises(SapiaError, match="could not commit the runs Volume"):
        get_executor("modal")(ctx)


def test_modal_flushes_with_one_commit(tmp_path, fake_modal, monkeypatch):
    # One commit covers the manifest and every file the tool staged, however many.
    monkeypatch.setitem(sys.modules, "_test_fake_image", _FakeImage)
    monkeypatch.setattr(executors.base, "RUNS_MOUNT", str(tmp_path))
    script = _modal_tool(tmp_path)
    staged = tmp_path / "out" / "staged" / "d1.pdb"
    staged.parent.mkdir(parents=True, exist_ok=True)
    staged.write_text("ATOM\n")

    get_executor("modal")(_ctx(tmp_path, [(str(staged),)], script=script))

    assert fake_modal["runs"].commits == 1
    assert fake_modal["runs"].uploads == []  # nothing is uploaded file by file


def test_modal_rejects_run_dir_outside_mount(tmp_path, fake_modal, monkeypatch):
    monkeypatch.setitem(sys.modules, "_test_fake_image", _FakeImage)
    monkeypatch.setattr(executors.base, "RUNS_MOUNT", str(tmp_path / "elsewhere"))
    script = _modal_tool(tmp_path)
    with pytest.raises(ValueError, match="not under the runs mount"):
        get_executor("modal")(_ctx(tmp_path, [("a",)], script=script))


def test_volume_path_maps_real_mount_back(tmp_path, monkeypatch):
    target = tmp_path / "vo-internal"
    (target / "run").mkdir(parents=True)
    mount = tmp_path / "runs"
    mount.symlink_to(target)
    monkeypatch.setattr(executors.base, "RUNS_MOUNT", str(mount))
    assert volume_path(target / "run") == mount / "run"
    assert volume_path(target) == mount
    monkeypatch.chdir(target)
    assert volume_path("run/x.pdb") == mount / "run" / "x.pdb"
    # Outside the mount (and off Modal) it is plain abspath: symlinks are kept.
    link = tmp_path / "link"
    link.symlink_to(tmp_path / "vo-internal-2", target_is_directory=True)
    assert volume_path(link) == link
    assert (
        volume_path(str(tmp_path / "vo-internal-sibling"))
        == tmp_path / "vo-internal-sibling"
    )


def test_modal_requires_modal_image(tmp_path, fake_modal):
    with pytest.raises(SapiaError, match="modal_image.py"):
        get_executor("modal")(_ctx(tmp_path, [("a",)]))


def test_modal_resources_cli_overrides(tmp_path):
    ctx = _ctx(
        tmp_path,
        [],
        gpus_per_task=2,
        modal_gpu="H100",
        cpus_per_task=16,
        mem="1T",
        time="1-02:00:00",
    )
    assert modal_exec.resolve_resources(ctx, {"gpu": "L4", "cpu": 2}) == {
        "gpu": "H100:2",
        "cpu": 16.0,
        "memory": 1024 * 1024,
        "timeout": 26 * 3600,
    }
    with pytest.raises(ValueError, match="no GPU type"):
        modal_exec.resolve_resources(_ctx(tmp_path, []), {})
    assert modal_exec.resolve_resources(_ctx(tmp_path, [], gpus_per_task=0), {}) == {}


@pytest.mark.parametrize(
    "raw,secs", [("30", 1800), ("10:05", 605), ("02:00:00", 7200), ("2-00", 172800)]
)
def test_parse_time_seconds(raw, secs):
    assert modal_exec.parse_time_seconds(raw) == secs


@pytest.mark.parametrize("raw,mib", [("512M", 512), ("8G", 8192), ("2048", 2048)])
def test_parse_mem_mib(raw, mib):
    assert modal_exec.parse_mem_mib(raw) == mib


def test_modal_tool_volumes_are_renamed_by_config(fake_modal):
    spec = types.SimpleNamespace(VOLUMES={"/w": "sapia-w", "/db": "sapia-db"})
    vols = modal_exec.tool_volumes(_cfg(volumes={"sapia-w": "lab-w"}), spec)
    assert vols == {"/w": fake_modal["lab-w"], "/db": fake_modal["sapia-db"]}
    assert fake_modal["lab-w"].from_name_kwargs == {"create_if_missing": True}
    assert modal_exec.tool_volumes(_cfg(), types.SimpleNamespace()) == {}


def test_modal_rejects_the_old_volumes_hook(fake_modal):
    spec = types.SimpleNamespace(volumes=lambda: {}, __file__="modal_image.py")
    with pytest.raises(SapiaError, match="volumes\\(\\)"):
        modal_exec.tool_volumes(_cfg(), spec)



# ── Local ─────────────────────────────────────────────────────────────────────


def _local_script(tmp_path: Path, body: str = "") -> Path:
    script = tmp_path / "tool" / "mytool.sh"
    script.parent.mkdir(exist_ok=True)
    script.write_text(
        'set -euo pipefail\nsource "$SAPIA_PRELUDE"\n'
        'echo "$SAPIA_SCHEDULER|$SAPIA_TASK_ID|$SAPIA_LINE|${CUDA_VISIBLE_DEVICES:-}" '
        '> "$OUT_DIR/task_$SAPIA_TASK_ID"\n' + body
    )
    return script


def test_local_runs_every_line_and_logs(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ctx = _ctx(tmp_path, [("a", "x"), ("b", "y"), ("c", "z")], gpus_per_task=0)
    _local_script(tmp_path, 'echo "to stderr $SAPIA_TASK_ID" >&2')

    get_executor("local")(ctx)

    assert (tmp_path / "out" / "task_2").read_text() == "local|2|b\ty|\n"
    for i in (1, 2, 3):
        assert (ctx.log_dir / f"mytool_{i}.exit").read_text() == "0\n"
        assert (ctx.log_dir / f"mytool_{i}.err").read_text() == f"to stderr {i}\n"


def test_local_finishes_all_then_raises_on_failure(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ctx = _ctx(tmp_path, [("a",), ("b",), ("c",)], gpus_per_task=0)
    _local_script(tmp_path, '[ "$SAPIA_TASK_ID" = 2 ] && exit 3\ntrue')
    # Accepted once, before any task ran, so a failed task never rolls back outputs.
    seen = []
    ctx.accepted = lambda: seen.append(sorted((tmp_path / "out").glob("task_*")))

    with pytest.raises(SapiaError, match=r"1 of 3 tasks failed \(task 2\)"):
        get_executor("local")(ctx)
    assert seen == [[]]

    assert (tmp_path / "out" / "task_3").exists()
    assert (ctx.log_dir / "mytool_2.exit").read_text() == "3\n"
    assert (ctx.log_dir / "mytool_3.exit").read_text() == "0\n"


def test_local_pins_each_task_to_its_gpu_slot(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "0,1,2,3")
    ctx = _ctx(tmp_path, [("a",), ("b",), ("c",), ("d",)], gpus_per_task=2)
    _local_script(tmp_path)

    assert local_exec.resolve_slots(ctx) == [
        {"CUDA_VISIBLE_DEVICES": "0,1"},
        {"CUDA_VISIBLE_DEVICES": "2,3"},
    ]
    get_executor("local")(ctx)
    seen = {
        (tmp_path / "out" / f"task_{i}").read_text().strip().rsplit("|", 1)[1]
        for i in range(1, 5)
    }
    assert seen <= {"0,1", "2,3"}


def test_local_slots_follow_resources(tmp_path, monkeypatch):
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "0,1,2")
    assert len(local_exec.resolve_slots(_ctx(tmp_path, [], gpus_per_task=1))) == 3
    assert (
        len(
            local_exec.resolve_slots(
                _ctx(tmp_path, [], gpus_per_task=1, max_concurrent=2)
            )
        )
        == 2
    )
    with pytest.raises(SapiaError, match="only 3 GPU"):
        local_exec.resolve_slots(_ctx(tmp_path, [], gpus_per_task=4))

    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "")
    with pytest.raises(SapiaError) as exc:
        local_exec.resolve_slots(_ctx(tmp_path, [], gpus_per_task=1))
    assert "-g 0" in exc.value.hint

    monkeypatch.setattr(local_exec.os, "cpu_count", lambda: 8)
    assert len(local_exec.resolve_slots(_ctx(tmp_path, [], gpus_per_task=0))) == 8
    assert (
        len(
            local_exec.resolve_slots(
                _ctx(tmp_path, [], gpus_per_task=0, cpus_per_task=3)
            )
        )
        == 2
    )
    assert (
        len(
            local_exec.resolve_slots(
                _ctx(tmp_path, [], gpus_per_task=0, cpus_per_task=16)
            )
        )
        == 1
    )


def test_local_visible_gpus_without_nvidia_smi(monkeypatch):
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    monkeypatch.setattr(local_exec.shutil, "which", lambda _: None)
    assert local_exec.visible_gpus() == []


# ── Modal workstation ─────────────────────────────────────────────────────────


def test_modal_shell_runs_in_a_function_container():
    # Both paths go through workstation *functions*: a Sandbox may not commit the
    # Volume, which is what lets a submit flush its staged files in one call.
    from prosapia.cli.modal_shell import (
        WORKSTATION,
        _load_workstation,
        modal_shell_from_args,
    )

    assert WORKSTATION.is_file()
    src = WORKSTATION.read_text()
    assert "def shell()" in src and "def run_cmd(" in src
    assert "modal.interact()" in src

    import prosapia.cli.modal_shell as module

    # the old `modal shell` subprocess route is gone, not merely unused
    assert not hasattr(module, "modal_shell_argv")
    assert "subprocess" not in vars(module)
    assert callable(_load_workstation) and callable(modal_shell_from_args)


def test_workstation_spec(tmp_path, monkeypatch):
    pytest.importorskip("modal")
    import importlib.util

    (tmp_path / "tools").mkdir()
    (tmp_path / "prosapia.toml").write_text(
        '[core]\ntools_dir = "tools"\n[modal]\nruns_volume = "my-runs"\nshell_cpu = 2\n'
    )
    monkeypatch.chdir(tmp_path)
    from prosapia.cli.modal_shell import WORKSTATION

    spec = importlib.util.spec_from_file_location("_sapia_workstation", WORKSTATION)
    ws = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ws)

    assert ws.RUNS_MOUNT == "/runs"
    # The container's sapia loads this same file, shipped at this path, so its tools
    # dir resolves to where the image put it.
    assert ws.CONFIG_PATH == tmp_path / "prosapia.toml"
    # Run the image's launcher command, writing into tmp_path instead.
    target = tmp_path / "sapia"
    for config, call in [
        (ws.CONFIG_PATH, f"main(config='{tmp_path / 'prosapia.toml'}')"),
        (None, "main()"),
    ]:
        cmd = ws._launcher(config)
        assert "\n" not in cmd  # an image build RUN step is a single line
        cmd = cmd.replace("/usr/local/bin/sapia", str(target))
        subprocess.run(["sh", "-c", cmd], check=True)
        assert target.read_text() == (
            f'#!/bin/sh\nexec python -c "from prosapia.cli.cli import main; {call}" "$@"\n'
        )
    assert ws.cfg.modal.runs_volume == "my-runs"
    assert ws.cfg.modal.shell_cpu == 2.0
    assert ws.cfg.core.tools_dir == str(tmp_path / "tools")
    deps = ws._dependencies()
    assert any(d.startswith("pandas") for d in deps)
    assert any(d.startswith("modal==") for d in deps)
    assert not any("extra ==" in d for d in deps)


# ── Bundled tools ─────────────────────────────────────────────────────────────


def test_bundled_tools_use_portable_task_scripts():
    for name, tool in discover(BUILTIN_TOOLS_DIR).items():
        script = Path(tool.default_script)
        assert script.suffix == ".sh" and script.is_file(), name
        text = script.read_text()
        assert "SLURM_ARRAY_TASK_ID" not in text, name
        assert re.search(r"^sapia_activate(_workspace)?$", text, re.M), name
        assert "SAPIA_ACTIVATE_" not in text, name


def test_bundled_modal_images_are_loadable():
    # Every modal_image.py a bundled tool ships must define the hooks the executor
    # looks up, so --executor modal fails at the scheduler, never at import.
    for name, tool in discover(BUILTIN_TOOLS_DIR).items():
        tool_dir = Path(tool.default_script).parent
        if not (tool_dir / "modal_image.py").is_file():
            continue
        spec = modal_exec._load_modal_image(tool_dir)
        assert callable(spec.image), name
        resources = getattr(spec, "RESOURCES", {})
        assert set(resources) <= {"gpu", "cpu", "memory", "timeout"}, (name, resources)
        assert not hasattr(spec, "volumes"), name  # replaced by VOLUMES in 1.0
        volumes = getattr(spec, "VOLUMES", {})
        assert all(m.startswith("/") and isinstance(v, str) for m, v in volumes.items()), (
            name
        )
