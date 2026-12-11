#!/bin/bash
#SBATCH --cpus-per-task=1
#SBATCH --mem=2G
#SBATCH --time=00:15:00
#SBATCH --job-name=align_symm_axis

# Align one batch of symmetric assemblies onto RFdiffusion's +Z symmetry axis per
# array task. The manifest line points at a sub-manifest (name, symm_pdb, symm_def
# per design); each design gets $OUT_DIR/<name>_aligned.pdb plus a TSV
# (name, status, aligned_path, max_dev_deg) for collect_align_symm_axis.py. The
# worker only needs prosapia's own deps (gemmi + numpy), so it runs in the env
# `sapia` was submitted from.

set -euo pipefail

# Shared scaffolding: sets MANIFEST/OUT_DIR/SAPIA_TASK_ID/SAPIA_LINE.
source "${SAPIA_PRELUDE:?}"

# Workspace activation: the submit env, no site script needed.
sapia_activate_workspace

TASK_FILE=$(cut -f1 <<<"$SAPIA_LINE")

echo "[$(date +%T)] task $SAPIA_TASK_ID: align_symm_axis on $(wc -l <"$TASK_FILE") designs"

# The worker lives next to this .sh inside the package; SAPIA_TOOL_DIR (exported
# by the driver) points there, independent of the submit cwd. If the worker itself
# crashes (before it can record error-as-data), write a fallback error TSV for every
# design of this task that has none, so collect still sees them.
if ! python "${SAPIA_TOOL_DIR:?}/align_symm_axis_worker.py" \
        --task-file "$TASK_FILE" \
        --out-dir "$OUT_DIR"; then
    while IFS=$'\t' read -r NAME _REST || [ -n "$NAME" ]; do
        [ -n "$NAME" ] || continue
        if [ ! -f "$OUT_DIR/${NAME}.tsv" ]; then
            printf 'name\tstatus\taligned_path\tmax_dev_deg\n%s\terror: worker crashed\t\t\n' \
                "$NAME" >"$OUT_DIR/${NAME}.tsv"
        fi
    done <"$TASK_FILE"
    exit 1
fi
