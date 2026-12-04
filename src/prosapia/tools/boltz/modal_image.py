"""Modal image for boltz (used by ``--executor modal``).

Boltz downloads its weights and CCD on first use into ``BOLTZ_CACHE``, which is a
Volume (default ``sapia-boltz-cache``; rename it in ``[modal.volumes]``) so later
tasks reuse them.
"""

import modal

CACHE_DIR = "/boltz_cache"
RESOURCES = {"gpu": "A10", "cpu": 24, "memory": "64G", "timeout": "08:00:00"}
VOLUMES = {CACHE_DIR: "sapia-boltz-cache"}


def image() -> modal.Image:
    return (
        modal.Image.debian_slim(python_version="3.12")
        .pip_install("boltz[cuda]")
        .env({"BOLTZ_CACHE": CACHE_DIR})
    )
