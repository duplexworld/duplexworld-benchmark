# ComputerUseWorld's package (the harness's tau2.worlds.activate makes `import computeruseworld` this folder)
"""ComputerUseWorld: SheetsWorld grown to a whole desktop, in three families of apps (professional, ide, studio).

Subpackages:

- ``apps``: the app registry (``config/apps.yaml``) and a scenario's agent tool set
- ``scenario``: the scenario schema and validator
- ``vm``: the files uploaded to the VM: ``app_ops`` (the dispatcher, and one module per app),
 ``notify``, ``provision`` and ``setup``
- ``prompts``, ``sites``, ``scoring``, ``user``

Nothing here is imported eagerly: importing the package costs nothing and pulls in no harness module.
"""

from pathlib import Path

WORLD_ROOT = Path(__file__).resolve().parents[1]
WORLD_NAME = "computeruseworld"

__all__ = ["WORLD_NAME", "WORLD_ROOT"]
