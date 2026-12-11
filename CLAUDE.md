# Where are you?
This is a WIP shared workbench for protein-design tools on HPC: a shared table plus a two-phase runner (SLURM or Modal executors), packaged as an importable library (package `prosapia`, CLI `sapia`) so users can wrap their own tools or use the bundled ones. The goal is to give users easy access to all protein design softwares (tools) in an HPC environment.

# Project structure
This project is a single Python package (`prosapia`), managed with `uv` (run tasks via `uv run`). Its `pyproject.toml` defines the package and the `sapia` CLI entrypoint (`prosapia.cli.cli:main`). Layout: `src/prosapia/core/` (drivers + data layer), `src/prosapia/cli/`, `src/prosapia/tools/` (bundled tools), `src/prosapia/utils/`.

# Architecture:
- Design workflows live inside a unique run_dir. Every tool needs a run_dir. `sapia new-run` spawns a new one.
- The `prosapia.core` package (`src/prosapia/core/`) provides the two drivers, the tool definition types, and the data layer. Tools are thin: they supply metadata + two hooks + scripts, and plug into the drivers:
    - `tool.py`
        - `Tool` is the dataclass that binds a tool together: its `ToolMetadata` and its two hooks (`BuildManifestFn`, `CollectFn`)
        - `run_tool(tool, args)` / `collect_tool(tool, args)` are the two verbs the CLI dispatches to. `run_tool` auto-collects on a resubmit (the leaf already has submission dirs; never for a root run) before calling `run_from_args`, so the resume skip sees the latest statuses; a collect failure aborts the submit.
        - `ToolMetadata` is declarative identity: `name`, `action`, `description`, and `default_input_column`. The `action` selects how the drivers resolve the destination table.
    - `base_run.py`
        - `run_from_args(metadata, build_manifest_fn, args)` is the submit-phase driver, shared by all tools. A tool customizes it by passing its `ToolMetadata` and its `BuildManifestFn` hook. On each invocation it:
            1. opens a `DataManager` to load the input table;
            2. plans without writing: `registry.resolve_output_table` names the destination table (a new child/root for `create`, or the source table for `update`), then the leaf and the submission are planned, so bad input fails before any write;
            3. commits in series, each step registering its undo on an `ExitStack` as it writes: claim the leaf (first submit only; its `meta.json` holds tool/input_column/dir_label), claim `run_dir/<table>/<leaf>/submissions/<NN>/` (its `meta.json` holds --filter/--where/tool flags; logs and `manifest.txt` live inside), invoke the tool's `build_manifest` hook, register the table (undone only if this run added it);
            4. hands the manifest to the executor chosen by `--executor` (`core/executors/`: `slurm` array job, `modal` containers or `local`), which runs the tool's `.sh` once per manifest line. The executor calling `SubmitCtx.accepted()` is the commit point: before it a failure undoes every write, after it everything stays. Every submission's dir is the tool's out_dir in both phases, so resubmits never share scratch or outputs.
        - Defines the `BuildManifestFn` hook contract that tools implement.
    - `base_collect.py`
        - `collect_from_args(metadata, collect_fn, args)` is the collect-phase driver, shared by all tools. Customized by passing `ToolMetadata` and the `CollectFn` hook. On each invocation it:
            1. opens a `DataManager`;
            2. invokes the tool's `collect` hook once per submission dir, newest first, keeping the first result per design (a design found in no submission is `missing` for `update`, skipped for `create`); collectors emit only what exists, the driver owns `missing`;
            3. writes those rows into the destination table (creating it for `create`, annotating it in place for `update`) and updates the registry.
        - Defines the `CollectorFactory` hook contract that tools implement.
    - `data_manager.py`
        - `DataManager` is a context manager that owns the run's tables and registry, both handled uniformly as DataFrames through a pluggable I/O backend (`core/backends/`: a read/write function pair per run_dir; the default TSV backend parses and writes with pyarrow in pandas' cell format). It:
            - creates and modifies tables and the registry (`apply_updates` writes a whole `CollectResult` in one pass; `update` is the per-row variant the registry uses);
            - resolves cross-table lineage (linking child rows to a parent via `parent_name`/`parent_table`/`gen`);
            - exposes a read-only `lookup` that walks the lineage chain to fetch ancestor values (nearest wins; `<table>.<column>` pins one table in the lineage).
    - `cli.py` (`src/prosapia/cli/`): the `sapia` CLI entrypoint. Loads `./prosapia.toml` (`core/config.py`, passed down as `cfg`), discovers tools (built-ins first, then `[core] tools_dir`) and builds a `run`/`collect` subcommand pair per tool. Generic verbs live beside it, one module each: verb `<verb>` is `cli/<verb with - as _>.py` exporting `build_<verb>_parser` and `<verb>_from_args`: `import-table`, `merge`, `delete`, `clean`, `new-run`, `init`, `fork-tool`, `modal-shell`, `serve`.
    - `sapia serve` (`cli/serve.py`) serves a read-only web UI for a run_dir from `src/prosapia/server/` (FastAPI; `tree.py` infers the workflow tree from the registry and the `<table>/<leaf>/` dirs, `tables.py` is an mtime-keyed read cache plugged in as the `DataManager` backend). The React frontend lives in `frontend/` and its build is committed to `src/prosapia/server/static/`: after changing `frontend/`, run `npm --prefix frontend run build` (Node 20.19+; `frontend/.nvmrc`) and commit `static/`.
    - Output and errors: `src/prosapia/ui.py` (rich, stderr) is the only way the CLI talks to the user: `step`/`detail`/`next_step`/`warn`/`debug`, `status` spinners and `progress` bars. Only the imperative shell (drivers, executors, CLI verbs) calls it; pure functions return counts and names, and tool hooks report through `ctx.skip`. Command results (new-run path, table names) are plain `print` to stdout. User-fixable problems raise `errors.SapiaError(message, hint)` (a `ValueError`), printed without a traceback by `cli.main`; any other exception is a bug and shows its traceback. `-v` adds debug lines.
    - `sapia modal-shell` (`cli/modal_shell.py`) opens the Modal workstation (`core/executors/workstation.py`): a small prosapia container with the runs Volume mounted, where `sapia` runs so run_dirs live only on the Volume.
- A tool is a composition of declarative metadata, two behavioral hooks, and scripts. It carries no orchestration logic of its own, the drivers supply that. Components:
    - metadata: ToolMetadata -> name, action, description, default_input_column
    - build_manifest_fn: BuildManifestFn -> returns the manifest rows (the per-task inputs for the .sh task script); the driver writes them to a .txt manifest
    - collect_fn: CollectFn -> reads tool output structure and returns a CollectorFactory.
    - tool.sh: the per-task script file, shared by every executor. Receives the manifest and the out_dir as positional arguments in that respective order; the prelude resolves its line from `SAPIA_TASK_ID` and `sapia_activate` sources the user's activation script (skipped under modal).
    - (optional) modal_image.py: the tool's Modal image (`image()`, optional `RESOURCES` / `VOLUMES`), used by `--executor modal`.
    - (optional) tool_worker.py: performs extra python actions necessary before running the tool. If the per-design step is a simple shell command, put it directly in tool.sh instead.
- Execution model: a tool runs in two phases against a `run_dir`. The drivers own the flow; the tool's hooks fill in the variable steps.