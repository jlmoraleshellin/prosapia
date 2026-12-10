# Activation script for the `rfd4proteina` tool — point `[activation]` at it in prosapia.toml.
# Sourced by rfd4proteina.sh before it runs `rfd4-generate`.
# Job: put `rfd4-generate` on PATH.

# --- activation (use whatever your site provides) ---
source "$CONDA_PREFIX/etc/profile.d/conda.sh" # or module load Miniforge3 or similar
conda activate rfd4-proteina

# Optional: where the HuggingFace weights are cached. Point it at shared scratch so the
# ~1.7 GB bundle is downloaded once rather than per task.
# export HF_HOME="/path/to/hf_cache"

# Optional: the binary name, if yours is not `rfd4-generate`. Read by rfd4proteina.sh
# at task time, after this script has run.
# export RFD4PROTEINA_BIN="rfd4-generate"
