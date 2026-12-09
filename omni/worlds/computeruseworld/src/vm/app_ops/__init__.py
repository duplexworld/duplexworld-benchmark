# the VM-side app ops package (uploaded to the VM as cuw_app_ops): core.py dispatches, one module per app
"""Upload this folder to the VM as ``/home/user/.cuw/cuw_app_ops/``; see ``core.py`` for the request protocol.
App modules import the dispatcher with ``from . import core`` and register their ops with ``@core.op``."""
