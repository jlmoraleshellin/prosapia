# Browsing a run

`sapia serve` shows a run in your web browser: the workflow tree, every table with its lineage joined in, plots, and a Mol* structure viewer. It only reads your run; it never changes it.

```bash
sapia serve outputs/20260915_demo                 # starts the server and opens the page in your browser
sapia serve outputs/20260915_demo --no-browser    # starts the server only; you open the page yourself
```

Both print the address of the page, for example `http://127.0.0.1:3613/?token=Qm3x...`. The `token` part is a password made up each time `sapia serve` starts: the page only opens with the full address, so other people on the same machine cannot read your run. Leave the command running while you browse, and stop it with `Ctrl+C`.

If `sapia serve` says the port is already in use, pick another number with `--port 9000`; the address then ends in `:9000`.

## On a cluster

A cluster has no screen, so the page is shown by the browser on your own computer. An SSH tunnel connects the two. It takes two commands, one on each side.

**1. On the cluster**, in the terminal where you use `sapia`:

```bash
hostname        # prints this node's full name
sapia serve outputs/20260915_demo --host 0.0.0.0 --no-browser
```

`--host 0.0.0.0` lets the tunnel reach the server; without it the page will not load. `sapia serve` prints the address to open, starting with `http://localhost:3613/?token=`. Keep it for step 2, and share it only with people who may see this run.

**2. On your own computer**, in a new terminal:

```bash
ssh -N -L 3613:NODE:3613 USER@LOGIN
```

- `NODE` is the full name `hostname` printed in step 1.
- `USER@LOGIN` is what you normally type after `ssh` to log in to the cluster.

The command prints nothing and looks stuck: that is the tunnel, working. Leave it open and paste the address from step 1 into your browser. Closing that terminal closes the tunnel.

Each time you restart `sapia serve` the address has a new token, so copy it again; the tunnel can stay as it is.

### Keeping the tunnel open

The tunnel above stops when your connection drops or the terminal closes. This script runs it in the background and reconnects by itself. It works on macOS and Linux and needs `autossh` (`brew install autossh` or `sudo apt install autossh`). Save it as `sapia-tunnel.sh`:

```bash
#!/bin/bash
# Usage: bash sapia-tunnel.sh NODE USER@LOGIN [PORT]

NODE=$1             # full name of the node running `sapia serve` (run `hostname` there)
HOST=$2             # what you type after `ssh` to log in to the cluster
PORT="${3:-3613}"   # only needed if you started `sapia serve` with --port

# Close a tunnel left over from last time
pkill -f "ssh.*${PORT}"

# Open the tunnel in the background; autossh reopens it if the connection drops
autossh -M 0 -N -f \
        -o "ServerAliveInterval 30" \
        -o "ServerAliveCountMax 3" \
        -o "ExitOnForwardFailure=yes" \
        -L $PORT:$NODE:$PORT $HOST

echo "SSH tunnel started: ${PORT}:${NODE}:${PORT}"
echo "Now open the address that sapia serve printed"
echo "To stop: pkill -f 'ssh.*${PORT}'"
```

```bash
bash sapia-tunnel.sh NODE USER@LOGIN
```

## What you see

- **Tree (left).** One node per table in the registry, generations running top to bottom, with `parent_table` edges and dashed edges from a merge's sources. Each node lists the tool runs found under `run_dir/<table>/<leaf>/` with a status inferred from disk: *reserved* (registered by `sapia run`, nothing ran yet), *submitted* (task logs exist, not collected) or *collected* (the table, or a `<leaf>_status` column, exists). Task counts come from the executors' `.exit` files; SLURM writes none, so its runs show a task count only. Drag or scroll to pan, ctrl+scroll (or pinch) to zoom, *Fit* to reset, *Expand* to give the tree the whole window. Click a node to open its table, a tool run to see its parameters, tasks and logs. The tree refreshes every 10 s, and the open table reloads when the tree sees it (or an ancestor) change on disk.
- **Table (centre).** By default the table is joined with its ancestors (`DataManager.join_lineage`), so a sequence table also shows the backbone's scores and structure path. The *lineage* box turns the join on or off as a whole; the table pills beside it pick which ancestor tables contribute columns. Columns from an ancestor carry that table's name in the header. Sort by clicking a header, *Search rows* for a term in any shown cell, *Find column* by name anywhere in the lineage, add numeric or categorical filters, export the filtered rows as TSV. The table lists at most 300 rows; plots and export use all of them.
- **Plot.** Scatter, histogram, box, violin or 2D heatmap over the filtered rows. Click a point to open that design; lasso to select several.
- **Design (right).** The structure in Mol* (`*.pdb`, `*.cif`, gzipped or not), with *Cartoon* / *Sticks* / *Lines* / *Surface* toggles and a colouring menu (by chain, confidence, secondary structure, or N-to-C rainbow) for the protein, which hold while `‹ ›` steps through the table in its current order. *By confidence* uses the model's declared pLDDT, or else reads the B-factor column as pLDDT (0-100). Below it, the row's ancestors (click to walk up), its children in later tables, and its values grouped by table, with a search box over field names and values; a path field opens its structure or text file. *Compare paths* loads the picked structure columns of the row into one viewer or side by side; the selection bar's *Overlay* / *Split* compares selected designs.

View settings (axes, filters, sort, selection) are remembered per table in the browser.

## Paths

Tables store paths as `sapia` built them: relative to where it ran (usually the repo root, `outputs/<run>/...`) or absolute. The server resolves relative paths against the run_dir and its parents and only serves files under the run_dir. Tables holding absolute paths elsewhere (a hand-made seed table) need those directories passed with `--roots`:

```bash
sapia serve "$RUN_DIR" --roots /data/seeds
```

A run pulled from the Modal Volume stores paths under `/runs/...`; serve it from a directory mounted or copied to `/runs`, or pass `--roots`.

## Developing the frontend

The UI is a React + Vite app in `frontend/`, styled with Tailwind, built into `src/prosapia/server/static/`, which is committed so an install from git needs no Node. Developing it needs Node 20.19+ (`frontend/.nvmrc` pins 20, so `nvm use` in that directory picks it). After changing `frontend/`:

```bash
cd frontend && nvm use
npm install
npm run build      # type-checks, then writes src/prosapia/server/static/
```

and commit `static/` with the change. For live reloading run `sapia serve ... --no-browser --no-token` and `npm run dev`, which proxies `/api` to it.
