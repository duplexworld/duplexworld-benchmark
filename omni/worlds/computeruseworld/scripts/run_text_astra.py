# entry of the text + vision baseline (GPT-6 Astra medium, cues shown on the VM); see src/text/astra_episode.py
"""Activate the world, then run ``computeruseworld.text.astra_episode.main``. Use ``run_text_astra.sh`` (it holds the slot
lock and the environment); run from the harness folder with the harness's Python."""
import sys
from pathlib import Path

WORLD = Path(__file__).resolve().parents[1]

from tau2.desktop.call import open_call  # noqa: E402
from tau2.worlds import activate  # noqa: E402

activate(open_call(WORLD).world)  # makes `import computeruseworld` the world's src/, as the harness does for a call

from computeruseworld.text.astra_episode import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
