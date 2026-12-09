import sys
from huggingface_hub import snapshot_download
for repo, rev in [("Qwen/Qwen3-ASR-1.7B", "7278e1e70fe206f11671096ffdd38061171dd6e5"), ("Qwen/Qwen3.8-27B-FP8", "017b9c7af6b5689d5dd426a76e0bc077eb5ca20a")]:
    p = snapshot_download(repo, revision=rev, max_workers=8)
    print(repo, rev, p, flush=True)
