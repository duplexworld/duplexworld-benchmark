# Local patches to third-party clones

`third_party/OSWorld` ships trimmed to what the harness imports; this file is the record of every local change to a clone. Each
entry gives the file, the reason, the exact diff and the sha256 before and after, so the patch can be
re-applied after a fresh clone and checked.

## OSWorld `b138d348256078fa634fc3b73567a7337c793e6b`

### P1. Docker provider publishes on loopback only

| | |
|---|---|
| file | `third_party/OSWorld/desktop_env/providers/docker/provider.py` |
| sha256 before | `e80bde7ca92a7ae6525c7dec5efa31193f2e0f556d1f2fec8143f79f54b48be4` |
| sha256 after | `db40e7e6bc3c5e60bb3f9409014a6a4a4082093417e25da4cda130224e083f8d` |

**Why.** Every published port binds `127.0.0.1`. Unpatched, `DockerProvider` passes bare host ports to docker, which publishes them on all
interfaces. The harness reaches the provider through `DesktopEnv.reset` in the OSWorld shim, so the
clone itself has to be loopback only. `scripts/calcworld/vm_up.sh` does not use the provider; it starts the
container with explicit `-p 127.0.0.1:...` mappings.

```diff
--- a/desktop_env/providers/docker/provider.py
+++ b/desktop_env/providers/docker/provider.py
@@ -117,11 +117,12 @@
                             "mode": "ro"
                         }
                     },
+                    # [tau2-av] publish on loopback only (docs/fork/THIRD_PARTY_PATCHES.md)
                     ports={
-                        8006: self.vnc_port,
-                        5000: self.server_port,
-                        9222: self.chromium_port,
-                        8080: self.vlc_port
+                        8006: ("127.0.0.1", self.vnc_port),
+                        5000: ("127.0.0.1", self.server_port),
+                        9222: ("127.0.0.1", self.chromium_port),
+                        8080: ("127.0.0.1", self.vlc_port)
                     },
                     detach=True
                 )
```
