# prosapia documentation

New here? The [README](../README.md) has the pitch, installation, and a quick start. These pages go deeper.

## Start here

- **[Tutorial: your first campaign](tutorial.md)** — a complete binder campaign, command by command, for a first-time user.
- **[Architecture](architecture.md)** — the shared table and the two-phase driver.
- **[Lineage & tables](lineage-and-tables.md)** — `create` vs. `update`, roots, the lineage tree, and `lookup`.
- **[Importing structures and sequences](importing-structures.md)** — `sapia import-table`: start a lineage from your own PDBs, a FASTA, or a table.
- **[Using labels](using-labels.md)** — `--table-label` to fork the lineage (`create` tools), `--dir-label` for same-tool variants in one table (`update` tools).
- **[Configuration](configuration.md)** — binding tools via activation scripts, the environment-variable reference, and tool discovery.
- **[Running a tool](running-a-tool.md)** — the `sapia run` flags shared by every run, and how the executors compare.
  - **[Running on SLURM](running-on-slurm.md)** — how a run maps to `sbatch` arrays: partitions, chunking, `#SBATCH` overrides.
  - **[Running on Modal](running-on-modal.md)** — the `sapia modal-shell` workstation, tool images, the runs Volume and task status.
  - **[Running locally](running-locally.md)** — running the manifest on this machine: GPU/CPU slots, blocking runs, no resource limits.
- **[Browsing a run](browsing-a-run.md)** — `sapia serve`: the workflow tree, tables, plots and structures in the browser.
- **[Collecting a tool](collecting-a-tool.md)** — the `sapia collect` phase that writes a tool's outputs back into the table.
- **[Deleting a tool run](deleting-a-tool.md)** — `sapia delete`: remove a leaf's outputs and columns, or a created table, as a unit.
- **[Cleaning a run](cleaning-a-run.md)** — `sapia clean`: keep the rows a filter selects, retire the rest and free their files.
- **[Chains and positions](chains-and-positions.md)** — the two mini-languages every tool shares: naming chains, and naming residues within them.
- **[Using RFdiffusion](tools/rfdiffusion.md)**, **[Using RFdiffusion3](tools/rfdiffusion3.md)**, **[Using RFD4-Proteina](tools/rfd4proteina.md)**, **[Using ProteinMPNN](tools/proteinmpnn.md)**, **[Using AlphaFold3](tools/alphafold3.md)**, and **[Using Boltz](tools/boltz.md)** — guides to bundled tools with their own expression languages.
- **[Writing a tool](writing-a-tool.md)**, **[Writing a build-manifest function](writing-a-build-manifest-function.md)**, and **[Writing a collect function](writing-a-collect-function.md)** — build your own tool, or customize a bundled one.
- **[Writing a filter function](writing-a-filter-function.md)** — subset or sample designs at submit time with `-f/--filter`.
