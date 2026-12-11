# Activation script for the `usalign` tool — point `[activation]` at it in prosapia.toml.
# Sourced by usalign.sh before it runs USalign.
# Job: make the USalign binary available.

# Either put it on PATH (use whatever your site provides)...
module load usalign

# ...or point USALIGN_BIN straight at the binary (defaults to `USalign` on PATH):
# export USALIGN_BIN="/path/to/USalign"
