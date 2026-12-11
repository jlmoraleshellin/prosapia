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

## Paths

Tables store paths as `sapia` built them: relative to where it ran (usually the repo root, `outputs/<run>/...`) or absolute. The server resolves relative paths against the run_dir and its parents and only serves files under the run_dir. Tables holding absolute paths elsewhere (a hand-made seed table) need those directories passed with `--roots`:

```bash
sapia serve "$RUN_DIR" --roots /data/seeds
```

A run pulled from the Modal Volume stores paths under `/runs/...`; serve it from a directory mounted or copied to `/runs`, or pass `--roots`.

## Developing the frontend

The UI is a React + Vite app in `frontend/`, styled with Tailwind, built into `src/prosapia/server/static/`, which is committed so an install from PyPI or git needs no Node. Developing it needs Node 20.19+ (`frontend/.nvmrc` pins 20, so `nvm use` in that directory picks it). After changing `frontend/`:

```bash
cd frontend && nvm use
npm install
npm run build      # type-checks, then writes src/prosapia/server/static/
```

and commit `static/` with the change. For live reloading run `sapia serve ... --no-browser --no-token` and `npm run dev`, which proxies `/api` to it.
