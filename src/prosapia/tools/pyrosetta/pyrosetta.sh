#!/bin/bash
#SBATCH --cpus-per-task=1
#SBATCH --mem=4G
#SBATCH --time=02:00:00
#SBATCH --job-name=pyrosetta

# Score one batch of designs with PyRosetta per array task (optional FastRelax first),
# in series in one process, so PyRosetta initialises once per task. The manifest line
# points at a sub-manifest (name, pdb per design) and carries the run-wide flags; each
# design gets $OUT_DIR/<name>.pdb plus a TSV (name, status, scored_path, metrics...)
# for collect_pyrosetta.py. The worker needs pyrosetta, so it runs under
# $PYROSETTA_PYTHON (defaulting to `python`).

set -euo pipefail

# Shared scaffolding: sets MANIFEST/OUT_DIR/SAPIA_TASK_ID/SAPIA_LINE.
source "${SAPIA_PRELUDE:?}"

# Site-specific activation (required) — see docs/configuration.md.
sapia_activate

PY=${PYROSETTA_PYTHON:-python}

TASK_FILE=$(cut -f1 <<<"$SAPIA_LINE")
RELAX_CYCLES=$(cut -f2 <<<"$SAPIA_LINE")
CONSTRAIN=$(cut -f3 <<<"$SAPIA_LINE")
INTERFACE=$(cut -f4 <<<"$SAPIA_LINE")
SCOREFXN=$(cut -f5 <<<"$SAPIA_LINE")

echo "[$(date +%T)] task $SAPIA_TASK_ID: pyrosetta on $(wc -l <"$TASK_FILE") designs (relax cycles $RELAX_CYCLES)"

# `if` blocks, not `[[ ... ]] && ...`, which returns 1 under `set -e` when the flag is off.
EXTRA=()
if [[ "$CONSTRAIN" == "1" ]]; then
    EXTRA+=(--constrain-relax)
fi
if [[ -n "$INTERFACE" ]]; then
    EXTRA+=(--interface "$INTERFACE")
fi

# If the worker itself crashes (before it can record error-as-data), write a fallback
# error TSV for every design of this task that has none, so collect still sees them.
if ! "$PY" "${SAPIA_TOOL_DIR:?}/pyrosetta_worker.py" \
        --task-file "$TASK_FILE" \
        --relax-cycles "$RELAX_CYCLES" \
        --scorefxn "$SCOREFXN" \
        --out-dir "$OUT_DIR" \
        ${EXTRA[@]+"${EXTRA[@]}"}; then
    while IFS=$'\t' read -r NAME _REST || [ -n "$NAME" ]; do
        [ -n "$NAME" ] || continue
        if [ ! -f "$OUT_DIR/${NAME}.tsv" ]; then
            printf 'name\tstatus\tscored_path\n%s\terror: worker crashed\t\n' \
                "$NAME" >"$OUT_DIR/${NAME}.tsv"
        fi
    done <"$TASK_FILE"
    exit 1
fi
