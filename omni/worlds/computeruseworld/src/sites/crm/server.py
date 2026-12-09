# Quoralis CRM (crm.test): the small-business CRM's entry point (stdlib only, python3.10)
"""Quoralis CRM, where Fernlow Workspace Co.'s sales team tracks clients and deals.

Plain words: start this and a complete CRM answers on 127.0.0.1: accounts, contacts, a deals pipeline board,
activities, tasks, a calendar, six reports with charts and CSV downloads, a queued data export with a live progress bar, all from a database seeded from
data/sites/crm/seed.json.

 /usr/bin/python3 server.py --host 127.0.0.1 --port 8102 --state <state dir> --seed <seed dir> [--reset]
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

from sitekit.app import run_site  # noqa: E402
import core  # noqa: E402
import home  # noqa: E402,F401
import records  # noqa: E402,F401
import deals  # noqa: E402,F401
import work  # noqa: E402,F401
import reports  # noqa: E402,F401
import leads  # noqa: E402,F401
import sales  # noqa: E402,F401
import imports  # noqa: E402,F401
import exports  # noqa: E402,F401
import admin  # noqa: E402,F401
import state_q  # noqa: E402,F401

DEFAULT_SEED = os.path.normpath(os.path.join(HERE, "..", "..", "..", "data", "sites", "crm"))

if __name__ == "__main__":
    sys.exit(run_site(core.app, os.path.join(HERE, "schema.sql"), DEFAULT_SEED))
