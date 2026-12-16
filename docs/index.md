# prosapia documentation

New here? Start with the [README](../README.md): it has the pitch, a five-minute trial that needs no GPU, and the setup steps. Then follow the tutorial.

## Getting started

- **[Tutorial: your first campaign](tutorial.md)**: a complete binder campaign, command by command, for a first-time user.
- **[Configuration](configuration.md)**: binding tools with activation scripts, the `prosapia.toml` reference, and tool discovery.
- **[Importing structures and sequences](importing-structures.md)**: `sapia import-table` starts a lineage from your own PDBs, a FASTA or a table.

## Running a campaign

- **[Running a tool](running-a-tool.md)**: the `sapia run` flags every run shares, and how the executors compare.
  - **[Running on SLURM](running-on-slurm.md)**: how a run maps to `sbatch` arrays: partitions, chunking, `#SBATCH` overrides.
  - **[Running on Modal](running-on-modal.md)**: the `sapia modal-shell` workstation, tool images, the runs Volume and task status.
  - **[Running locally](running-locally.md)**: the manifest on this machine: GPU/CPU slots, blocking runs, no resource limits.
- **[Collecting a tool](collecting-a-tool.md)**: the `sapia collect` phase that writes a tool's outputs back into the table.
- **[Using labels](using-labels.md)**: `--table-label` to fork the lineage (`create` tools), `--dir-label` for same-tool variants in one table (`update` tools).
- **[Writing a filter function](writing-a-filter-function.md)**: subset or sample designs at submit time with `-f/--filter`.
- **[Browsing a run](browsing-a-run.md)**: `sapia serve` shows the workflow tree, tables, plots and structures in the browser.
- **[Cleaning a run](cleaning-a-run.md)**: `sapia clean` keeps the rows a filter selects, retires the rest and frees their files.
- **[Deleting a tool run](deleting-a-tool.md)**: `sapia delete` removes a leaf's outputs and columns, or a created table, as a unit.

## Tool guides

- **[Chains and positions](chains-and-positions.md)**: the two mini-languages every tool shares, one for naming chains and one for residues within them.
- **[RFdiffusion](tools/rfdiffusion.md)**, **[RFdiffusion3](tools/rfdiffusion3.md)**, **[RFD4-Proteina](tools/rfd4proteina.md)**, **[ProteinMPNN](tools/proteinmpnn.md)**, **[AlphaFold3](tools/alphafold3.md)** and **[Boltz](tools/boltz.md)**: bundled tools with their own expression languages.
- Every tool: `sapia run <tool> --help` is always authoritative.

## How it works

- **[Architecture](architecture.md)**: the shared table and the two-phase driver.
- **[Lineage & tables](lineage-and-tables.md)**: `create` vs. `update`, roots, the lineage tree, and `lookup`.

## Extending prosapia

- **[Writing a tool](writing-a-tool.md)**: the four pieces of a tool, the three ways to customize one, and the `.sh` task contract.
- **[Writing a build-manifest function](writing-a-build-manifest-function.md)** and **[Writing a collect function](writing-a-collect-function.md)**: the two hooks, with worked examples.
