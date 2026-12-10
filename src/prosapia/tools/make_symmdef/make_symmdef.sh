#!/bin/bash
#SBATCH --cpus-per-task=1
#SBATCH --mem=4G
#SBATCH --time=00:30:00
#SBATCH --job-name=make_symmdef

# Run Rosetta's make_symmdef_file.pl on one batch of designs per array task, in series.
# The manifest line points at a sub-manifest (name, src per design) and carries the
# anchor and interface chains. Per design it tidies up the extra files the perl script
# drops next to the input PDB and writes a TSV (name, status, symm_path) for
# collect_make_symmdef.py to merge back.

set -euo pipefail

# Shared scaffolding: sets MANIFEST/OUT_DIR/SAPIA_TASK_ID/SAPIA_LINE.
source "${SAPIA_PRELUDE:?}"

# Site-specific activation (required) — see docs/configuration.md.
sapia_activate

TASK_FILE=$(cut -f1 <<<"$SAPIA_LINE")
ANCHOR=$(cut -f2 <<<"$SAPIA_LINE")
INTERFACE=$(cut -f3 <<<"$SAPIA_LINE")

write_result() {  # $1 = status, $2 = symm_path; for the current NAME
    printf 'name\tstatus\tsymm_path\n' >"$OUT_DIR/${NAME}.tsv"
    printf '%s\t%s\t%s\n' "$NAME" "$1" "$2" >>"$OUT_DIR/${NAME}.tsv"
}

# The sub-manifest is read on fd 3 so nothing in the loop can swallow its lines.
for_each_design() {  # $1 = command run once per design, with NAME and SRC set
    while IFS=$'\t' read -r -u 3 NAME SRC || [ -n "$NAME" ]; do
        [ -n "$NAME" ] || continue
        "$1"
    done 3<"$TASK_FILE"
}

if [[ -z "${ROSETTA:-}" ]]; then
    echo "ROSETTA environment variable is not set" >&2
    rosetta_unset() { write_result "error: ROSETTA not set" ""; }
    for_each_design rosetta_unset
    exit 1
fi
MAKESYMM="$ROSETTA/src/apps/public/symmetry/make_symmdef_file.pl"

symmdef_one() {
    if [[ ! -f "$SRC" ]]; then
        echo "MISSING: $SRC" >&2
        write_result "error: missing ($SRC)" ""
        return 0
    fi

    local stem src_dir leftover
    stem=$(basename "$SRC")
    stem=${stem%.*}
    src_dir=$(dirname "$SRC")

    echo "[$(date +%T)] task $SAPIA_TASK_ID: make_symmdef for $NAME"

    if perl "$MAKESYMM" -m NCS -a "$ANCHOR" -i "$INTERFACE" -p "$SRC" \
        >"$OUT_DIR/${stem}.symm" 2>"$OUT_DIR/${stem}.log"; then
        # The perl script writes extra files next to the input PDB. Move them.
        for suffix in _symm.pdb _INPUT.pdb; do
            leftover="$src_dir/${stem}${suffix}"
            if [[ -f "$leftover" ]]; then
                mv "$leftover" "$OUT_DIR/"
            fi
        done
        # _model_AB.pdb is garbage; delete it if present.
        rm -f "$src_dir/${stem}_model_${ANCHOR}${INTERFACE}.pdb"
        write_result "OK" "$OUT_DIR/${stem}_symm.pdb"
    else
        echo "make_symmdef_file.pl failed for $NAME" >&2
        write_result "error: make_symmdef_file.pl failed" ""
    fi
}

echo "[$(date +%T)] task $SAPIA_TASK_ID: make_symmdef on $(wc -l <"$TASK_FILE") designs"
for_each_design symmdef_one
