"""Modal image for colabfold (used by ``--executor modal``).

AlphaFold2 weights are downloaded on first use into colabfold's data dir, which is
a Volume (default ``sapia-colabfold-data``; rename it in ``[modal.volumes]``)
so later tasks reuse them.
"""

import modal

DATA_DIR = "/root/.cache/colabfold"
RESOURCES = {"gpu": "A10", "cpu": 8, "memory": "32G", "timeout": "04:00:00"}
VOLUMES = {DATA_DIR: "sapia-colabfold-data"}


def image() -> modal.Image:
    return (
        modal.Image.debian_slim(python_version="3.12")
        .apt_install("git")
        .pip_install("colabfold[alphafold]", "jax[cuda12]")
    )
