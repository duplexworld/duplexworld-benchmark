# child process that runs OSWorld's unmodified compare_table in OSWorld's own venv (METRICS 4.1)
"""Run OSWorld's ``compare_table`` (imported unmodified) on result/expected pairs.

Executed by path with OSWorld's python (``python -s -I _compare_table_child.py``), never imported by
tau2: it uses only the standard library plus OSWorld. Same import route as the reference scorer
(``cw_metrics_ref.import_compare_table``: namespace stubs over ``desktop_env``) and the same scoring
(``cw_metrics_ref.score_file``: official score plus one call per rule, an exception scores 0).

stdin: {"osworld_root": str, "requests": [{"result": str, "expected": str, "rules": [...]},...]}
stdout: {"results": [{"official": float, "per_rule": [int,...], "exception": str|null},...],
 "table_py_sha256": str}
"""

import hashlib
import json
import logging
import os
import sys
import types
import warnings


def import_compare_table(osw_root):
    osw = os.path.abspath(osw_root)
    if osw not in sys.path:
        sys.path.insert(0, osw)
    for name, sub in [
        ("desktop_env", "desktop_env"),
        ("desktop_env.evaluators", "desktop_env/evaluators"),
        ("desktop_env.evaluators.metrics", "desktop_env/evaluators/metrics"),
        ("desktop_env.evaluators.getters", "desktop_env/evaluators/getters"),
    ]:
        if name not in sys.modules:
            m = types.ModuleType(name)
            m.__path__ = [os.path.join(osw, sub)]
            sys.modules[name] = m
    from desktop_env.evaluators.metrics.table import compare_table  # unmodified

    logging.disable(logging.CRITICAL)
    return compare_table


def score_file(compare_table, result, expected, rules):
    try:
        official, exc = float(compare_table(result, expected, rules=rules)), None
    except Exception as e:  # noqa: BLE001 (the reference scores any exception 0)
        official, exc = 0.0, type(e).__name__
    per = []
    for r in rules:
        try:
            per.append(int(compare_table(result, expected, rules=[r])))
        except Exception:  # noqa: BLE001
            per.append(0)
    return {"official": official, "per_rule": per, "exception": exc}


def main():
    warnings.filterwarnings("ignore")
    req = json.loads(sys.stdin.read())
    root = req["osworld_root"]
    ct = import_compare_table(root)
    table_py = os.path.join(
        os.path.abspath(root), "desktop_env", "evaluators", "metrics", "table.py"
    )
    with open(table_py, "rb") as fh:
        table_sha = hashlib.sha256(fh.read()).hexdigest()
    out = [
        score_file(ct, r["result"], r["expected"], r["rules"]) for r in req["requests"]
    ]
    sys.stdout.write(json.dumps({"results": out, "table_py_sha256": table_sha}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
