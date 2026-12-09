# Running on Modal

`--executor modal` runs each manifest line in its own Modal container, using the tool's image instead of an activation script. For what every run shares (selecting designs, the task contract, logs), see [Running a tool](running-a-tool.md).

## The workstation

On Modal, run_dirs live only on a Modal Volume, mounted at `/runs`. `sapia` runs next to it in a small container, the **workstation**, instead of on your machine, so nothing is stored locally.

Install the SDK with `prosapia[modal]`, set the runs Volume name in your `prosapia.toml` (`[modal] runs_volume`, default `sapia-runs`), then open the workstation from the directory that holds it:

```bash
modal volume put sapia-runs inputs/ /inputs        # upload inputs once (PDBs, filters, YAMLs)
sapia modal-shell                                  # interactive shell; cwd is /runs
sapia modal-shell --cmd "sapia new-run --label x"  # or one command, then exit
```

- **Usage.** Inside the workstation, `sapia` works as usual and `run` defaults to `--executor modal`. Relative paths resolve against `/runs`, so run `sapia` from there (see [Where to run `sapia` from](running-a-tool.md#where-to-run-sapia-from)).
- **`--cmd`.** It takes any shell command, quotes included, and exits with that command's exit code, so an agent can drive prosapia one command at a time.
- **Browsing results.** Use the Modal dashboard or `modal volume ls|get`; a run pulled with `modal volume get` opens locally with `sapia serve` (see [Browsing a run](browsing-a-run.md#paths) for its `/runs/...` paths).
- **Size and lifetime.** The workstation is sized at 0.25 CPU / 1 GiB (`[modal] shell_cpu`, `shell_memory`) and exits with the shell.
- **Contents.** Its image holds prosapia's dependencies, your prosapia source, your `tools_dir` and your `prosapia.toml`. Both are shipped at the absolute paths they have locally and the workstation's `sapia` loads that config file, so its relative paths resolve the same way.
- **Credentials.** The workstation launches task containers with its own credentials; no Modal token is needed.

## Tool images

A tool runs on Modal once it ships a `modal_image.py` next to its task script:

```python
def image() -> modal.Image: ...                    # required
RESOURCES = {"gpu": "A100", "cpu": 8, "memory": "32G", "timeout": "02:00:00"}  # optional
VOLUMES = {"/weights": "sapia-mytool-weights"}     # optional: mount -> default Volume name
```

`VOLUMES` holds weights, databases and caches that live outside the image; each Volume is created on first use. A tool never reads your config: the `[modal]` table adapts it (see [Configuration](#configuration)).

Tools without one can't run on Modal yet. The task script, its sibling files and the prelude are added to the image at the same paths they have in the workstation.

**Python versions.** Each tool image picks its own Python; it doesn't have to match the workstation's. Modal mounts a small stdlib-only entrypoint (`executors/sapia_modal_task.py`) into the image and imports it, so the image's Python only needs to be one Modal supports. An image with no Python of its own (e.g. `Image.from_registry`) gets one with `add_python=...`.

## Resources

The [resource flags](running-a-tool.md#resource-flags) `-g/--gpus-per-task`, `-c/--cpus-per-task`, `--mem` and `-T/--time` override the tool's `RESOURCES`, and `-C/--max-concurrent` caps the number of running containers. The SLURM-only flags (`--account`, `--partitions`, `--max-gpu-fraction`) are ignored.

| Flag | Default | Meaning |
| --- | --- | --- |
| `--modal-gpu` | tool's `RESOURCES["gpu"]` | GPU type, e.g. `A100`, `H100`. With `-g N > 1` it becomes `TYPE:N`. |

## Storage

Every container, the workstation and each task, mounts the runs Volume at `/runs` and starts there, so the `run_dir` must be under `/runs`.

The Volume is created as a v2 Volume, which allows concurrent commits from many tasks. Keep in mind its limit of 262,144 files per directory.

Mounts commit in the background, so a file written at submit time is not on the backend when `spawn_map` fires. Before fanning out, the executor flushes with a single `Volume.commit()`, which covers the manifest and everything else the submission staged, however many files and wherever under the run dir they sit.

The server allows that call only from a *function* container, which is why both `sapia modal-shell` modes run as workstation functions rather than through `modal shell`, which gives a Sandbox. Submitting from anywhere that cannot commit fails loudly rather than letting tasks start on files the backend does not have yet.

## Submission, logs and task status

Submission is detached, like `sbatch`: `sapia run` returns once the tasks are queued. The submission's log folder holds:

```
run_dir/<table>/<leaf>/submissions/<NN>/logs/
├── <script>_<task_id>.out    # stdout
├── <script>_<task_id>.err    # stderr
├── <script>_<task_id>.exit   # exit code; 255 if the wrapper itself failed
└── <script>_modal.json       # {"app_id": ..., "n_tasks": ...}
```

Every task writes its `.exit` file, even when it fails. Before collecting, read the run's state from these files:

| State | How to tell |
| --- | --- |
| done | `n_tasks` `.exit` files, all `0` |
| failed | an `.exit` that isn't `0`; read the matching `.err` |
| running | `.exit` files missing while the app runs |
| killed | `.exit` files missing after the app stopped (timeout/OOM); see `modal app logs <app_id>` |

`sapia collect` then works unchanged from the workstation.

## Configuration

The `[modal]` table of `prosapia.toml`:

```toml
[modal]
runs_volume = "sapia-runs"   # the runs Volume, created on first use
shell_cpu = 0.25             # workstation CPUs
shell_memory = 1024          # workstation memory, in MiB

[modal.volumes]              # a tool's default Volume name -> the Volume to use
sapia-af3-params = "lab-af3-params"
```

The bundled tools' default Volume names are in their `modal_image.py` `VOLUMES`. To change a tool's image (e.g. a prebuilt AlphaFold3), fork it or override it (`sapia fork-tool`, see [Writing a tool](writing-a-tool.md)); AF3's model parameters always come from the `sapia-af3-params` Volume, never from the image.
