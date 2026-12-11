#!/bin/bash
#SBATCH --cpus-per-task=1
#SBATCH --mem=4G
#SBATCH --time=00:30:00
#SBATCH --job-name=usalign

# Run USalign on one batch of design pairs per array task, in series (USalign is
# single-threaded). The manifest line points at a sub-manifest (name, pdb_a, pdb_b per
# design) and carries -mm and -ter; each design gets a TSV
# (name, status, pdb_a, pdb_b, sup_path, TM1..Lali) for collect_usalign.py.
# Inputs are already staged to PDB at manifest-build time.

set -uo pipefail

# Shared scaffolding: sets MANIFEST/OUT_DIR/SAPIA_TASK_ID/SAPIA_LINE.
source "${SAPIA_PRELUDE:?}"

# Site-specific activation (required) — see docs/configuration.md.
sapia_activate

TASK_FILE=$(cut -f1 <<<"$SAPIA_LINE")
MM=$(cut -f2 <<<"$SAPIA_LINE")
TER=$(cut -f3 <<<"$SAPIA_LINE")

USALIGN_BIN=${USALIGN_BIN:-USalign}
# 9 USalign metrics, in the order collect_usalign.py expects.
HEADER=$'name\tstatus\tpdb_a\tpdb_b\tsup_path\tTM1\tTM2\tRMSD\tID1\tID2\tIDali\tL1\tL2\tLali'

write_ok() {  # $1 = 9 tab-separated metric values
    printf '%s\n' "$HEADER" >"$RESULT_TSV"
    printf '%s\tOK\t%s\t%s\t%s\t%s\n' "$NAME" "$PDB_A" "$PDB_B" "$SUP_PDB" "$1" >>"$RESULT_TSV"
}
write_error() {  # $1 = message; pad the metric columns so the row stays rectangular
    printf '%s\n' "$HEADER" >"$RESULT_TSV"
    printf '%s\terror: %s\t\t\t\t\t\t\t\t\t\t\t\n' "$NAME" "$1" >>"$RESULT_TSV"
}

# Align one design (NAME, PDB_A, PDB_B). Every outcome is a TSV row, so it always
# returns 0 and the rest of the batch still runs.
align_one() {
    RESULT_TSV="$OUT_DIR/${NAME}.tsv"
    SUP_PREFIX="$OUT_DIR/${NAME}"
    SUP_PDB="${SUP_PREFIX}.pdb"

    echo "[$(date +%T)] task $SAPIA_TASK_ID: comparing $NAME ($PDB_A vs $PDB_B)"

    if [[ ! -f "$PDB_A" ]]; then write_error "missing: $PDB_A"; return 0; fi
    if [[ ! -f "$PDB_B" ]]; then write_error "missing: $PDB_B"; return 0; fi

    # Keep stderr out of $OUTPUT: USalign writes non-tabular chatter there even on
    # success (with -o it always warns that only the last pair is superposed), and
    # merging it into stdout used to make that warning look like the data line.
    local stderr_file output data_line first_line nf
    stderr_file=$(mktemp)
    if ! output=$("$USALIGN_BIN" "$PDB_A" "$PDB_B" -mm "$MM" -ter "$TER" -outfmt 2 -o "$SUP_PREFIX" 2>"$stderr_file"); then
        write_error "USalign failed: $(tr '\n' ' ' <"$stderr_file")"
        rm -f "$stderr_file"
        return 0
    fi
    rm -f "$stderr_file"

    # -outfmt 2 prints a '#'-prefixed header then one data line. The first two
    # fields are the input paths; fields 3-11 are the 9 metrics. Select the data
    # line by shape rather than by position -- the first non-header line carrying
    # all 11 fields -- so any stray line cannot be mistaken for it.
    data_line=$(printf '%s\n' "$output" | awk -F'\t' '$0 !~ /^#/ && NF >= 11 { print; exit }')
    if [[ -z "$data_line" ]]; then
        # Nothing usable: report the shape of the first real line, if there is one.
        first_line=$(printf '%s\n' "$output" | grep -v '^#' | grep -v '^[[:space:]]*$' | head -1)
        if [[ -z "$first_line" ]]; then
            write_error "no data line in USalign output"
        else
            nf=$(printf '%s' "$first_line" | awk -F'\t' '{print NF; exit}')
            write_error "expected 9 metrics, got $((nf - 2))"
        fi
        return 0
    fi

    write_ok "$(printf '%s' "$data_line" | cut -f3-11)"
}

echo "[$(date +%T)] task $SAPIA_TASK_ID: usalign on $(wc -l <"$TASK_FILE") designs"

# The sub-manifest is read on fd 3 so nothing in the loop can swallow its lines.
while IFS=$'\t' read -r -u 3 NAME PDB_A PDB_B || [ -n "$NAME" ]; do
    [ -n "$NAME" ] || continue
    align_one
done 3<"$TASK_FILE"
