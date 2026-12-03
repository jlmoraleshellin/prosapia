#!/bin/bash
#SBATCH --cpus-per-task=1
#SBATCH --mem=2G
#SBATCH --time=00:15:00
#SBATCH --job-name=align_symm_axis

# Align one design's symmetric assembly onto RFdiffusion's +Z symmetry axis per
# array task, and write a per-design TSV (name, status, aligned_path, max_dev_deg)
# for collect_align_symm_axis.py to merge back. The worker only needs prosapia's
# own deps (gemmi + numpy), so it runs in the env `sapia` was submitted from.

set -euo pipefail

# Shared scaffolding: sets MANIFEST/OUT_DIR/SAPIA_TASK_ID/SAPIA_LINE.
source "${SAPIA_PRELUDE:?}"

# Workspace activation: the submit env, no site script needed.
sapia_activate_workspace

NAME=$(echo "$SAPIA_LINE" | cut -f1)
SYMM_PDB=$(echo "$SAPIA_LINE" | cut -f2)
SYMM_DEF=$(echo "$SAPIA_LINE" | cut -f3)

RESULT_TSV="$OUT_DIR/${NAME}.tsv"
OUT_PDB="$OUT_DIR/${NAME}_aligned.pdb"

echo "[$(date +%T)] task $SAPIA_TASK_ID: align_symm_axis for $NAME"

# The worker lives next to this .sh inside the package; SAPIA_TOOL_DIR (exported
# by the driver) points there, independent of the submit cwd. If the worker itself
# crashes (before it can record error-as-data), write a fallback error TSV so collect
# still sees this design.
if ! python "${SAPIA_TOOL_DIR:?}/align_symm_axis_worker.py" \
        --name "$NAME" \
        --symm-pdb "$SYMM_PDB" \
        --symm-def "$SYMM_DEF" \
        --out-pdb "$OUT_PDB" \
        --result-tsv "$RESULT_TSV"; then
    printf 'name\tstatus\taligned_path\tmax_dev_deg\n' >"$RESULT_TSV"
    printf '%s\terror: worker crashed\t\t\n' "$NAME" >>"$RESULT_TSV"
fi
