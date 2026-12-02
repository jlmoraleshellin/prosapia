# Browsing a run

`sapia serve` opens a run_dir in the browser: the workflow tree, every table with
its lineage joined in, plots, and a Mol* structure viewer. It is read-only.

```bash
sapia serve outputs/20260915_demo       # opens http://127.0.0.1:3613/
sapia serve "$RUN_DIR" --port 9000 --no-browser
```

On an HPC login node, forward the port and open it on your laptop:

```bash
ssh -L 3613:127.0.0.1:3613 user@login.node
```

## What you see

- **Tree (left).** One node per table in the registry, generations running top to
  bottom, with `parent_table` edges and dashed edges from a merge's sources. Each
  node lists the tool runs found under `run_dir/<table>/<leaf>/` with a status
  inferred from disk: *reserved* (registered by `sapia run`, nothing ran yet),
  *submitted* (task logs exist, not collected) or *collected* (the table, or a
  `<leaf>_status` column, exists). Task counts come from the executors' `.exit`
  files; SLURM writes none, so its runs show a task count only. Drag or scroll to
  pan, ctrl+scroll (or pinch) to zoom, *Fit* to reset, *Expand* to give the tree the
  whole window. Click a node to open its table, a tool run to see its parameters,
  tasks and logs. The tree refreshes every 10 s.
- **Table (centre).** By default the table is joined with its ancestors
  (`DataManager.join_lineage`), so a sequence table also shows the backbone's
  scores and structure path. The *lineage* box turns the join on or off as a whole;
  the table pills beside it pick which ancestor tables contribute columns. Columns
  from an ancestor carry that table's name in the header. Sort by clicking a header,
  *Search rows* for a term in any shown cell, *Find column* by name anywhere in the
  lineage, add numeric or categorical filters, export the filtered rows as TSV. The
  table lists at most 300 rows; plots and export use all of them.
- **Plot.** Scatter, histogram, box, violin or 2D heatmap over the filtered rows.
  Click a point to open that design; lasso to select several.
- **Design (right).** The structure in Mol* (`*.pdb`, `*.cif`, gzipped or not), with
  *Cartoon* / *Sticks* / *Lines* / *Surface* toggles for the protein that hold while
  `‹ ›` steps through the table in its current order. Below it, the row's ancestors
  (click to walk up), its children in later tables, and its values grouped by
  table, with a search box over field names and values; a path field opens its
  structure or text file. *Compare paths* loads the picked structure columns of
  the row into one viewer or side by side; the selection bar's *Overlay* / *Split*
  compares selected designs.

View settings (axes, filters, sort, selection) are remembered per table in the
browser.

## Paths

Tables store paths as `sapia` built them: relative to where it ran (usually the
repo root, `outputs/<run>/...`) or absolute. The server resolves relative paths
against the run_dir and its parents and only serves files under the run_dir.
Tables holding absolute paths elsewhere (a hand-made seed table) need those
directories passed with `--roots`:

```bash
sapia serve "$RUN_DIR" --roots /data/seeds
```

A run pulled from the Modal Volume stores paths under `/runs/...`; serve it from a
directory mounted or copied to `/runs`, or pass `--roots`.

## Developing the frontend

The UI is a React + Vite app in `frontend/`, styled with Tailwind, built into
`src/prosapia/server/static/`, which is committed so an install from git needs no
Node. Developing it needs Node 20.19+ (`frontend/.nvmrc` pins 20, so `nvm use`
in that directory picks it). After changing `frontend/`:

```bash
cd frontend && nvm use
npm install
npm run build      # type-checks, then writes src/prosapia/server/static/
```

and commit `static/` with the change. For live reloading run `sapia serve ...
--no-browser` and `npm run dev`, which proxies `/api` to it.
