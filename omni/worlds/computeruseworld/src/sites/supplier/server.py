# Tarnwick Supply (supplier.test): the B2B supplier portal's entry point (stdlib only, python3.10)
"""Tarnwick Supply, the supplier portal Fernlow Workspace Co. buys from.

Plain words: start this and a complete ordering website answers on 127.0.0.1: a catalog of 370 products with
volume and contract prices, stock in three warehouses, a cart and checkout, order history, invoices as PDFs, quotes,
returns, notices and account settings, all from a database seeded from data/sites/supplier/seed.json.

 /usr/bin/python3 server.py --host 127.0.0.1 --port 8101 --state <state dir> --seed <seed dir> [--reset]
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

from sitekit.app import run_site  # noqa: E402
import core  # noqa: E402
import shop  # noqa: E402,F401
import orders  # noqa: E402,F401
import billing  # noqa: E402,F401
import account  # noqa: E402,F401
import upload  # noqa: E402,F401
import promos  # noqa: E402,F401
import reviews  # noqa: E402,F401
import compare  # noqa: E402,F401
import state_q  # noqa: E402,F401

DEFAULT_SEED = os.path.normpath(os.path.join(HERE, "..", "..", "..", "data", "sites", "supplier"))

if __name__ == "__main__":
    sys.exit(run_site(core.app, os.path.join(HERE, "schema.sql"), DEFAULT_SEED))
