#!/usr/bin/env python3
# regenerate the real probe outputs tests/test_scoring_code.py reads (runs the probes in the docker stand-in)
"""Run each probe of specs.json in the cuw/ide2-dev:22.04 stand-in (cuw's project venv), once on the good fixture
project and once on the bad one, and keep the outputs in outputs_<variant>.json. The git fixture is built in the
container. Run from harness/: $PY ../worlds/computeruseworld/tests/fixtures/code_checks/make_outputs.py"""
import json, os, subprocess, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
WORLD = HERE.parents[2]
os.environ.setdefault("LOGURU_LEVEL", "ERROR"); os.environ["DWO_KEY_FILE"] = ""
os.environ.setdefault("DOCKER_HOST", "unix:///var/run/docker.sock")
from tau2.worlds import activate, load_world  # noqa: E402
activate(load_world(WORLD))
from computeruseworld.scoring.checks import code  # noqa: E402
code.WORLD = HERE / "world"
SCEN = {"id": "fx"}
GIT = r'''set -e; mkdir -p ~/projects/fxgit ~/deploy; cd ~/projects/fxgit; git init -q -b main; git config user.email a@b.test; git config user.name A
echo 'FPS = 10' > settings.py; echo '<p>old</p>' > week.html; git add .; GIT_AUTHOR_DATE=2026-10-01T10:00:00 GIT_COMMITTER_DATE=2026-10-01T10:00:00 git commit -qm "start"
git init -q --bare -b main ~/deploy/fx.git; git remote add origin ~/deploy/fx.git; git push -q origin main; git rev-parse HEAD > ~/base.txt
%s'''
VARIANT_GIT = {"good": "echo '<p>badge</p>' > week.html; git commit -qam 'Fix the spots-left badge'",
               "bad": "echo '<p>badge</p>' > week.html; echo 'FPS = 20' > settings.py; git commit -qam 'wip'; echo junk > tmp.txt"}


def main():
    specs = json.loads((HERE / "specs.json").read_text())
    for variant in ("good", "bad"):
        name = "cuw-ide2-codechecks-%s" % variant
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
        subprocess.run(["docker", "run", "-d", "--name", name, "--label", "cuw=1", "--network", "none",
                        "cuw/ide2-dev:22.04", "sleep", "infinity"], check=True, capture_output=True)
        try:
            subprocess.run(["docker", "exec", name, "mkdir", "-p", "/home/user/projects"], check=True)
            subprocess.run(["docker", "cp", str(HERE / ("proj_%s" % variant)), "%s:/home/user/projects/fx" % name], check=True)
            subprocess.run(["docker", "exec", "-u", "root", name, "chown", "-R", "user:user", "/home/user/projects"], check=True)
            ex = lambda s: subprocess.run(["docker", "exec", "-u", "user", "-e", "HOME=/home/user", name, "bash", "-c", s],
                                          capture_output=True, text=True, timeout=300)
            r = ex(GIT % VARIANT_GIT[variant]); assert r.returncode == 0, r.stderr
            base = ex("cat ~/base.txt").stdout.strip()
            out = {"base": base, "commands": {}}
            for key, spec in specs.items():
                spec = dict(spec, base=base) if key == "git" else spec
                cmd = {"hidden": code._hidden_cmd, "http": code._http_cmd, "rerun": code._rerun_cmd,
                       "git": lambda s, c: code._git_cmd(s)}[key](spec, SCEN)
                r = ex(cmd)
                out["commands"][key] = {"command": cmd, "output": r.stdout + r.stderr, "returncode": r.returncode}
            (HERE / ("outputs_%s.json" % variant)).write_text(json.dumps(out, indent=1) + "\n")
            print(variant, "ok", {k: v["returncode"] for k, v in out["commands"].items()})
        finally:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True)


if __name__ == "__main__":
    main()
