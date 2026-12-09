# Computer use world VMs

**Plain version.** Every Computer use world call runs on a virtual Ubuntu desktop: OSWorld's own desktop image with the
video apps, extra fonts, the four local website names and a few switches added so our tools can drive each app. Think
of it as a lab computer that is wiped back to a sealed copy before every call: you switch one on in a numbered slot,
use it, and switching it off throws away everything that happened on it.

**One line to say out loud:** "Each call gets a fresh copy of the same sealed desktop, OSWorld's Ubuntu plus our video
apps and local websites, so every run starts from exactly the same machine."

Owner: the owner. Everything here was measured on 2026-10-19 unless it says otherwise. Paths without a leading `/` are
relative to `worlds/computeruseworld/`. The disk is **cuw.qcow2**, with a
Python project venv for the coding scenarios, python3.10-venv and a git identity (section 4b).

## 1. Quick start

```bash
cd worlds/computeruseworld
PY="env PYTHONNOUSERSITE=1 TMPDIR=var/tmp var/envs/tau2av/bin/python -s"

scripts/vm_up.sh any --owner s2 --fresh       # a fresh VM in the first free shared slot; last line is its URL
#   vm_up: slot 23 ... http://127.0.0.1:15123  (the slot is the port minus 15100; about 15 s)
$PY src/vm/setup/executor.py --slot 23 --scenario pro_multi_1  # build a scenario's start state on it
$PY scripts/vm_smoke.py --slot 23 --apps thunderbird,chrome    # optional: is it healthy?
scripts/vm_down.sh 23 --owner s2              # throw it away (always do this when you are done)
scripts/vm_list.sh                            # who holds which slot (slot, owner, disk, mode, state, age)
```

From Python (replays, certification, cell agents' checks), one call does all of it (section 8):

```python
import sys; sys.path.insert(0, "src/vm/setup")
from session import VMSession
with VMSession(slot=None, owner="b13") as s:                 # any free slot; removed when the block ends
    s.reset_scenario("studio_single_1")                       # fresh VM, then the scenario's start
    replies = s.run(stage["oracle"])                          # tool calls through app_ops, one reply each
    mlt = s.capture("/home/user/Videos/meet_the_team/meet_the_team.mlt")
```

- `--fresh` (or `vm_down.sh` then `vm_up.sh`) is the reset: the VM never writes the sealed disk, so a new container is a
 brand-new machine. A reset costs about 15 s of boot.
- The desktop is at `http://127.0.0.1:18100+SLOT` (noVNC) through an SSH tunnel or a VS Code port forward.
- After the setup executor ran, `src/vm/app_ops/` is already in the VM as `/home/user/.cuw/cuw_app_ops/` (section 6).

## 2. Slots, owners and ports

Slots 21 to 29 are Computer use world's (SheetsWorld uses 0 to 9). Each VM takes 4 cores and 8 GB; the host has 40
cores, so nine VMs at once is the ceiling.

| slot | use |
|---|---|
| 21 | the owner only (image builds, smoke tests) |
| 22 to 28 | **the shared pool**: `vm_up.sh any --owner <you>` takes the first slot with no VM |
| 29 | the owner (the harness bridge) |

**A VM belongs to whoever started it** (`--owner`, stored as the container label `cuw.owner`). Since cuw,
`vm_up.sh` refuses to reuse or reset a VM another owner started, and `vm_down.sh` refuses to remove it (exit 3, with the
owner's id); only `--force` overrides, and both scripts refuse `--force` unless the owner is `b09` or `lead`
(exit 2). So: take a slot with `any`, keep it while you work, and give it
back with `vm_down.sh`. A fixed slot number still works when it is free (`vm_up.sh 24 --owner b04`). One
`vm_up.sh`/`vm_down.sh` runs per slot at a time (a lock in `var/cuw/locks/`), so two `any`
callers never get the same slot. `scripts/vm_list.sh` shows who holds what (one line per VM, the owner from the
label). `--owner` must be an agent id of this build: `s1` to `s6`, `b01` to `b15`, `x1`, `l2x` (the
team adding the six extra scenarios), `int` or `lead` (or `$CUW_AGENT`). `vm_up.sh` refuses anything else (exit 2),
including ids no agent holds such as `b16` (a typo of `b06` no longer passes), so every running VM names an agent
whose build log must cover it. A new agent id is one line in `vm_up.sh` (`OWNER_IDS`).

Every port is published on 127.0.0.1 only; `vm_up.sh` refuses to continue if docker ever publishes one elsewhere.

| what | host port | inside the VM |
|---|---|---|
| OSWorld server (`/execute`, `/run_python`, `/setup/*`, `/screenshot`, `/file`) | 15100 + SLOT | 5000 |
| noVNC (watch the desktop) | 18100 + SLOT | 8006 (container) |
| Chrome DevTools (through the socat bridge the setup executor starts, as OSWorld does) | 19300 + SLOT | 9222 -> 1337 |
| VLC web interface | 18200 + SLOT | 8080 |
| Desktop sound stream (raw 16 kHz mono PCM16, started per call by `src/vm/desktop_audio.py` when `desktop.desktop_audio` is on; a VM started before 2026-10-20 lacks it, so restart it with `--fresh`) | 18300 + SLOT | 5055 |

Container name `cuw-vm-SLOT`, labels `cuw=1`, `cuw.slot`, `cuw.disk`, `cuw.mode` (runtime or provision),
`cuw.owner` and `cuw.image` (the docker image by digest).

**A deviation from the contract's naming rule, on purpose.** Section 2 of the contract asks for containers named
`cuw-<agent>-<purpose>`. VM containers keep one name per slot, whoever starts them, because the name is the slot's
lock in docker itself: two owners can never hold one slot (its ports would clash anyway), `vm_up.sh any` finds a
free slot by name, and `vm_replay.py`, live test and harness look VMs up by that name. The holder
is the `cuw.owner` label, checked by `vm_up.sh` and `vm_down.sh` before they touch a slot and printed by
`vm_list.sh`. Containers that are not VMs (test images, app sandboxes) follow the contract's rule.

**The VM runtime is pinned.** `vm_up.sh` and `build_image.py` start `happysixd/osworld-docker@sha256:0e6497a9...`
(the local image of 2024-10-17), never `:latest`, so a re-pull cannot change qemu under a pinned scenario.
`CUW_VM_IMAGE` overrides it for own trials only; `vm_up.sh` then prints a WARNING line, and the label
`cuw.image` records what ran.

## 3. The disk

```
var/vm_images/Ubuntu.qcow2   OSWorld's base image, never written (sha256 6bf667a8...4d313)
  \- var/vm/cuw.qcow2   the disk: apt Studio apps, fonts, sites and settings, the Shotcut and Audacity bundles,
                          pygame, VS Code quiet keys, Chrome without its update chip, GIMP colour profiles, the
                          project venv /opt/cuw/venvs/dev, git identity (frozen)
       \- /boot.qcow2 inside each container   a throwaway overlay per VM, gone with the container
```

- `var/vm/CURRENT` names the disk `vm_up.sh` boots by default (`cuw.qcow2`). Each disk is frozen after it is
 built (mode 444 and a `<disk>.frozen` marker); `<disk>.manifest.json` records its sha256, the base's sha256, the
 build time, the spec it was built from and the measured facts. `osworld-pristine.qcow2` is an empty overlay of the base, to compare anything with plain OSWorld.
- **Every run records its disk.** Inside the VM, `/etc/cuw/manifest.json` (version, disk, build time, spec) and
 `/etc/cuw-image` (one line, the disk's name) say which disk it is. The setup executor copies the manifest's
 `version`, `disk` and `built_at` into its report (`report["image"]`) and into the setup marker, so a result can be
 traced to its disk even after `CURRENT` moves on. A verdict certified on an older disk is stale when `CURRENT`
 changes: compare `report["image"]["disk"]` with `CURRENT` before trusting it.
- A runtime VM mounts the disk read only as `/System.qcow2`; the image's entry script makes `/boot.qcow2` on top, so
 slots never share state. The backing chain is mounted read only at its host paths so qemu can follow it.
- A rebuilt image is a new overlay (`backing:` in `src/vm/provision/image_spec.yaml`), never an edit of a frozen disk.
- The bundles' source files are kept, sha256 pinned, in `var/vm/kit/` (copied from and
 downloads of the official releases).
- **A rebuild installs the same packages.** `image_spec.yaml`'s `apt.versions` pins every package of `apt.install` to
 the version cuw has (measured with `dpkg-query` on the image in loop 3), and `provision_root.sh` asks apt for
 `name=version`. A mirror that dropped a version stops the build with apt's "Version ... was not found" instead of
 making a silently different disk. The OSWorld apps stay held as before.

## 4. What the image has (measured)

Plain OSWorld (`osworld-pristine`) and Computer use world (`cuw`), from `src/vm/provision/vm_facts.py`:

| | OSWorld image | cuw |
|---|---|---|
| OS | Ubuntu 22.04.3 LTS, kernel 6.5.0-15, X11, GNOME Shell 42.9, 1920x1080 | same |
| locale, time zone | en_HK.UTF-8, Asia/Hong_Kong | same (OSWorld's; not changed). LibreOffice's default currency is therefore HK$ (measured: a new sheet's standard currency format shows "HK$1,234.50"). A scenario can set its own zone with `start.tz` (section 7); the locale stays OSWorld's |
| clock | the host's real time | same, unless the scenario sets `start.clock` (section 7) |
| root file system | 29 GB, 8.1 GB free | 49 GB, 26 GB free (partition grown to the 50 GB disk) |
| python3 | /usr/bin/python3 3.10.12 (`/usr/bin/python` too) | same |
| python3 modules present | uno, PIL 10.1.0, pyautogui 0.9.54, Xlib, numpy 1.26.2, pyatspi, gi, dbus, lxml 4.8.0, flask 3.0.0, requests 2.25.1, sqlite3 | the same plus **websocket** (websocket-client 1.2.3) and **pygame 2.1.2** |
| python3 modules absent | websocket, websockets, openpyxl, docx, pptx, cv2, psutil, pandas, playwright, pygame | websockets, openpyxl, docx, pptx, cv2, psutil, pandas, playwright |
| LibreOffice | 7.3.7.2 (Calc, Writer, Impress, python3-uno) | same, held |
| Google Chrome | 130.0.6723.58 | same, held; `google-chrome` and `google-chrome-stable` are wrappers in /usr/local/bin (below); no offer to save an address, card or password, and an empty download list |
| VS Code | 1.85.1, user settings: workspace trust off | same, held; settings add `update.mode: none`, `extensions.ignoreRecommendations: true`, `git.autofetch: false` |
| Thunderbird | 115.6.0, two profiles, no mail account | same, held |
| GIMP | 2.10.30, Script-Fu plug-in, no Python-Fu | same, held; `(color-profile-policy keep)` in `~/.config/GIMP/2.10/gimprc` |
| VLC | 3.0.16 | same, held |
| ffmpeg / ffprobe | 4.4.2 | same, held |
| Shotcut | absent | **26.9.27**, portable bundle in `/opt/shotcut/Shotcut.app` (its own melt 7.41.0, ffmpeg n9.0.2, ffprobe), launcher `/usr/local/bin/shotcut`; timeline waveforms and thumbnails on; a saved Notes layout in `/opt/cuw/layouts/` |
| Audacity | absent | **3.7.8**, the AppImage unpacked in `/opt/audacity`, launcher `/usr/local/bin/audacity`, mod-script-pipe on |
| melt (apt) | absent | absent: purged in the image (the owner agreed), so the only `melt` is Shotcut's own 7.41.0; frei0r plug-ins stay |
| HandBrake | absent | 1.5.1 (GTK `ghb` and `HandBrakeCLI`); an MP4 is named `.mp4` (`UseM4v: false`) |
| Dovecot | absent | 2.3.16 (dovecot-imapd), system service disabled (the owner runs its own `imap` binary) |
| tools | wmctrl, xprop, socat, curl, git 2.34.1 (no global git config), gdbus, gsettings, notify-send, xrandr, xwininfo, flock | the same plus xdotool, growpart |
| font families (`fc-list : family`) | 252 | 470 (Noto, Roboto, Open Sans, Lato, Inter, Fira Code, JetBrains Mono) |
| `/etc/hosts` | no `.test` names | `127.0.0.1 supplier.test crm.test intranet.test travel.test` |
| network | the VM reaches the internet (apt worked) | same; Computer use world scenarios use only local pages (D5) |
| boot to server ready | | 14 to 16 s |

What the image changes, and why each change is safe for OSWorld tasks:

1. Adds the Studio apps, fonts, xdotool, python3-websocket, python3-pygame and Dovecot. apt read only
 `/etc/apt/sources.list` (Ubuntu's mirrors, not Chrome's or VS Code's), and the build refuses any install that would
 upgrade an installed package: none was upgraded. The OSWorld apps are held (`apt-mark hold`).
2. Replaces the earlier apt Shotcut 22.01 and Audacity 2.4.2 by the versions the backends are written for (B07: Shotcut
 26.9.27 at `/opt/shotcut/Shotcut.app`; B08: Audacity 3.7.8 at `/opt/audacity`). The apt packages are purged and the
 settings of the old versions are deleted, so one version of each is on the machine.
3. Grows the root partition to the whole 50 GB disk (room for video renders).
4. Adds the site runtime: a router service (`cuw-sites`) on 127.0.0.1:80 and the four `.test` names (section 9).
5. Replaces the OSWorld server's `pyxcursor.py` with the pinned OSWorld clone's copy (sha256 87d09a46...), which closes
 its X display. The image's copy leaks one X client per `/screenshot` until the server dies at Xorg's 256 clients.
6. Turns off what pops up on its own: the snap-store "Software Updates Available to Download" banner and update-notifier,
 the unattended-upgrades service; VS Code's update toast and its "install the recommended Python extension"
 toast (two user settings; OSWorld's VS Code checkers read settings.json by containment and no OSWorld task names
 these keys); the git extension's "periodically run git fetch?" question (marked as asked in VS Code's global
 state, `vscode.git` in `globalStorage/state.vscdb`); Chrome's "New Chrome available" chip, which turns into "Finish
 update" (Chrome 130 judges itself outdated from its build date; `/usr/local/bin/google-chrome` and
 `google-chrome-stable`, first on PATH, run `/usr/bin/google-chrome[-stable]` with
 `--simulate-outdated-no-au='Tue, 31 Dec 2099 23:59:59 GMT'`, which sets the date that check uses. Measured: the chip
 shows within 20 s without it and never in 40 s with it. Chrome's binary, profile and policies are untouched).
7. Live-control settings for the Studio apps (section 5).
8. Audacity never asks how to import a music file; HandBrake names an MP4
 `.mp4` from its first start; apt's melt 7.4.0 purged.
9. GIMP opens an image with its own colour profile without asking "Convert to RGB Working
 Space?" (the owner; the question held a scenario's start); Chrome's profile preferences turn off its offers to save an
 address, a card or a password (S2 saw "Save address?" with the typed suite and a Singapore country over the site),
 set as profile preferences rather than a managed policy, which would add "Managed by your organization" to
 Chrome's menu; Chrome's download list starts empty (B04, B10: it listed seven downloads of OSWorld's own image
 build; the rows of History's `downloads` tables are deleted, browsing history and the files stay); and
 `/etc/cuw-image` names the disk. No OSWorld checker reads any of these keys (OSWorld's Chrome getters read
 the startup page, safe browsing, do-not-track, the profile name, bookmarks and history; its GIMP checkers read
 theme, undo levels and the new layer name).

What the image does not change on purpose: the dock favourites, default apps, Chrome's profile, LibreOffice's profile
(its "Help us make LibreOffice even better" and "donations" info bars still show, as in OSWorld), Thunderbird's
profiles, the time zone and the locale. VS Code still opens a folder with its Welcome tab beside the files (OSWorld's
state). GIMP's and VLC's user config were opened once during each build to check their control channels, then restored
byte for byte from the copy taken before.

## 5. Live control: how each app is reached

Every channel below answered a round trip in `scripts/vm_smoke.py` on cuw (29 of 29 image and app checks, 161 s,
2026-10-19 22:25, and again in loop 3, 29 of 29 in 163 s at 23:32, manifest, apt packages and purges, each seeded setting, the Chrome profile and its empty download
list, gimprc, the image marker, the router, clock skew 0.3 s, app_ops core with 156 ops and no load errors, and all
twelve apps);
the reference code is `src/vm/setup/app_ping.py`, which runs inside the VM. App owners own their modules; this table is
what the image provides.

| app | channel inside the VM | how it is opened | measured |
|---|---|---|---|
| calc, writer, impress | UNO socket 127.0.0.1:2002 | `soffice --calc --norestore "--accept=socket,host=127.0.0.1,port=2002;urp;"` (apps.yaml) | UNO resolve and desktop enumeration ok |
| chrome | DevTools 127.0.0.1:1337; host 19300+SLOT through `socat tcp-listen:9222,fork tcp:localhost:1337` | `google-chrome --remote-debugging-port=1337 URL` (the wrapper adds the build date switch) | `/json/version` ok in the VM and from the host |
| thunderbird | local mail server (Dovecot's `imap` plus an SMTP sink) and the CUW Bridge add-on | `thunderbird` after `thunderbird.load_seed` | seeded inbox shown, `thunderbird.wait_ready` ok |
| vscode | the CUW bridge extension (127.0.0.1, installed by `vscode.setup_bridge`), files, the `code` CLI | `code PATH` | bridge installed by the executor's ide step, window ok |
| os | typed into GNOME Terminal with xdotool, exit status from the cuw bash hook (`os.setup`); Files; Settings | `gnome-terminal --working-directory=DIR`, `nautilus PATH`, `gnome-control-center` | windows ok |
| shotcut | project file plus reload; the bundle's `melt` for export | `shotcut FILE` (`/usr/local/bin/shotcut`) | window ok, `/opt/shotcut/Shotcut.app/melt --version` = melt 7.41.0 |
| audacity | mod-script-pipe: `/tmp/audacity_script_pipe.to.1000` and `.from.1000` | `audacity FILE` (`/usr/local/bin/audacity`) | `BatchCommand finished: OK`, about 1.5 s per session |
| gimp | Script-Fu server 127.0.0.1:10008 | `gimp FILE` or `/usr/local/bin/cuw-gimp FILE` | `(car (gimp-version))` returns "2.10.30" |
| vlc | HTTP 8080, password `password` (OSWorld's vlcrc) | `vlc FILE` | `/requests/status.json` ok |
| handbrake | `HandBrakeCLI` 1.5.1 | `ghb` | window ok |

What the screens show (measured, for Basics and the app owners):
- **Shotcut 26.9.27.** Title "Untitled - Automatic - Shotcut" on an empty start, "<path> - 1280x720 25.00fps 2ch -
 Shotcut" on a project (Qt elides the left of a long path with "..."). The player's timecode is under the picture,
 "00:00:00.000 / 00:00:48.000"; the timeline ruler above the tracks reads "00:00:05", "00:00:10". Waveforms and
 thumbnails show on the timeline. With the Notes layout, the Notes panel is a tab beside Playlist, Filters and
 Properties on the left, and holds the project's notes. The audio meter moves while a clip plays (the VM has
 PulseAudio, so `SDL_AUDIODRIVER=dummy` is not needed here; ops still set it when PulseAudio is missing).
 A media file given on the command line opens in the Source player and plays to its end.
- **Audacity 3.7.8.** `/usr/local/bin/audacity` runs `/opt/audacity/AppRun`. Settings in `~/.config/audacity/audacity.cfg`,
 seeded: mod-script-pipe on, no update or usage prompt, no splash, keys (`[Warnings] Mix*=0`, no dither, the
 Noise Reduction shortcut Ctrl+Alt+Shift+N). **Start-up race:** the pipes exist 0.2 s after launch, long before the
 window; never write to the pipe until an `audacity.Audacity` window is up and no window title says "starting up"
 (`app_ping.wait_audacity_ready`, then a 1.5 s grace). A killed Audacity leaves an unsaved project in
 `[ActiveProjects]` and `/var/tmp/audacity-user/`, and the next start offers recovery: clean both. Its
 `crashpad_handler` runs beside it.
- **GIMP 2.10.30.** The title carries the image size ("[logo] (imported)-1.0 (RGB color 8-bit gamma integer, GIMP
 built-in sRGB, 1 layer) 1123x366" then GIMP's name); the splash is titled "GIMP Startup".
- **VLC 3.0.16.** Title "<file> - VLC media player". The time shows as minutes and seconds on both ends of the seek
 bar: elapsed "00:06" at the left, length "00:30" at the right; the volume showed 100% on the image. A file given at launch
 plays at once.
- **Thunderbird 115.6.0.** On a seeded mailbox: "Inbox - <address> - Mozilla Thunderbird", folder pane left, message
 list in the middle, an empty message pane on the right until a message is selected.
- **HandBrake 1.5.1.** Tabs Summary, Dimensions, Filters, Video, Audio, Subtitles, Chapters, Tags; "Save As: New
 Video.m4v" and "To: Videos" along the bottom; preset "Official > General > Fast 1080p30".
- **VS Code 1.85.1.** A folder opens with the Welcome tab plus the files; no workspace-trust prompt (OSWorld's settings),
 no update or recommendation toast.
- **LibreOffice 7.3.** Two info bars on every new document window, as in OSWorld; the status bar's language reads
 "English (Hong Kong)".
- **Chrome 130.** "Not secure" before an `http://<site>.test` address (plain HTTP; HTTPS is not set up,
 section 9).
- The desktop-icons extension has its own window (`gjs.Gjs`, title `@!0,0;BDHF`): ignore it when listing windows.

Measured WM_CLASS values (column 3 of `wmctrl -lx`): `libreoffice.libreoffice-calc`, `libreoffice.libreoffice-writer`,
`libreoffice.libreoffice-impress`, `google-chrome.Google-chrome`, `Mail.thunderbird`, `code.Code`,
`gnome-terminal-server.Gnome-terminal` (title `user@user-virtual-machine: ~` or the folder),
`org.gnome.Nautilus.Org.gnome.Nautilus` (title: the folder's name, "Trash" for `trash:///`),
`gnome-control-center.Gnome-control-center` (title "Settings"), `shotcut.Shotcut`, `audacity.Audacity`, `gimp.Gimp`,
`vlc.vlc`, `ghb.Ghb`.

## 6. Running app_ops in a VM

The setup executor uploads the app_ops package as `/home/user/.cuw/cuw_app_ops/` and `src/vm/mail/` as
`/home/user/.cuw/cuw_mail/` for every scenario, then checks `core.ping`. The package is **exactly the files the harness
pins**`): the top-level `*.py` of `src/vm/app_ops/`, none named `test*`
(`executor.app_ops_package_files`); the mail package goes without `dev/` and `tests/`. The setup report lists each
file's sha256 and the `table_sha256` core answered. Measured on cuw (22:30): the VM's table hash
`fc857c39...4c82` equals `data/apps/op_table.json`'s (156 ops, twelve apps, no load errors).

**A scenario app that did not load fails the setup.** `core.ping` reports `load_errors` (a module that failed to
import) and `missing_required` (an app without `locate` or `snapshot`). For each app of the scenario (its backend
module from `config/apps.yaml`), the app_ops step fails when the module is in `load_errors`, the app registered no
op, or it lacks a required op; an error in another app's module is only logged. So a syntax error in `gimp.py` stops
a Studio setup at once instead of surfacing as `unknown_op` on the agent's first GIMP tool.

```python
import sys; sys.path.insert(0, "src/vm/setup")
from vmclient import VMClient, slot_url
from executor import Executor
ex = Executor(VMClient(slot_url(23)), slot=23)
ex.report = {"steps": {}}
print(ex.install_app_ops())                       # upload both packages, core.ping
print(ex.app_op_reply("calc.snapshot", {}))       # any op; core's reply as it is
```

`Executor.app_op_reply` runs an op through `/execute` (120 s) rather than `/run_python` (30 s) and never raises;
`app_op` raises `SetupError` unless the reply is ok. That path is for the setup's own provisioning ops only: tool calls
in a replay go the agent's way, through `/run_python` (section 8). `/execute` sees the session's D-Bus. `/setup/upload` creates missing folders.

## 7. The setup executor

`src/vm/setup/executor.py` builds a scenario's `start` on a fresh VM, in this order:

1. **desktop**: waits for GNOME's window manager.
 **image**: reads `/etc/cuw/manifest.json` into the report (`report["image"]`: version, disk, build time) and
 measures the VM's clock against the host's. Then the **setup marker** `/home/user/.cuw/setup_done.json`: a VM that
 already ran a setup is refused ("this VM already ran a setup ... start a fresh one"), else the marker is written
 before anything else, so a setup that fails half way also marks the VM. Every setup therefore runs on a fresh VM
 (`vm_up.sh SLOT --fresh`, or `VMSession.reset` with its default `boot=True`); a second run would open every window
 twice. (`Executor(allow_reused_vm=True)` exists for tests and probes only.)
 **clock_sync** (without `start.clock`): a VM clock more than 0.25 s off the host's is set to the host's (sent-mail
 and site times are the VM's clock, the call's t0 the host's asked for 1 s). Measured on fresh VMs started
 0.05 to 0.9 s behind the host; after the step, 0.05 s behind (the request's own latency). The report's
 `clock_offset` is measured again at the end of every setup.
 **tz** (only with `start.tz`, an IANA zone such as `America/Los_Angeles`): the VM's time zone, set with
 `timedatectl` before the clock, so the top bar shows the story's zone (OSWorld's image is Asia/Hong_Kong, which
 fights an American or British story, ). Measured in loop 3: `start.tz: America/Los_Angeles` with
 `start.clock: 2026-10-19T09:30` gave `date` = "2026-10-19 09:30:11 PDT". The executor takes the key now; a
 scenario can use it once schema lists it in `START_OPTIONAL` (requested). The locale is not changed: a new
 locale needs a new GNOME session, and LibreOffice's number and date formats, which OSWorld's checkers compare,
 follow it.
 **clock** (only with `start.clock`, a local time in the VM's zone such as `2026-10-14T09:58`): network time off
 and the VM's clock set, so the top bar's date and the start files' times match the story. Measured: the top bar
 read "Oct 14 09:58" at the end of ide_single_1's setup, and "Oct 19 09:30" on pro_multi_1 in loop 3.
2. **files**: each source's sha256 checked on the host against the pin, uploaded (folders created), checked again
 inside the VM. Sources: `data/...` is world-relative, `library/...` is `data/media/library/...`, anything else is
 under `data/scenarios/<id>/`.
3. **sites**: uploads `src/sites/` (without `__pycache__`) to `/opt/cuw/sites/src/` and `data/sites/<site>/` to
 `/opt/cuw/sites/<site>/seed/` (plus the scenario's overlay, section 9), empties the state, starts the site and waits
 for its health page, directly on its port **and** by its name, `curl http://<site>.test<health>` inside the VM
 (both must answer 2xx or 3xx, else the step fails). The name is resolved through `/etc/hosts` the way Chrome
 resolves it.
 Measured: with `crm.test` taken out of `/etc/hosts`, the step failed with "site crm answers on port 8102 but not
 as http://crm.test (code '000': /etc/hosts or the router)" The site owners' answer keys stay on the host: the seed upload leaves out
 `ready/`, `ready_stages.yaml` (the owner; the sites read only `seed.json` and
 `overlay.json`).
4. **app_ops**: uploads `cuw_app_ops` and `cuw_mail` (section 6) and pings the dispatcher.
5. **mail**: flow. The seed (its `sha256` pin checked when the scenario gives one) is bundled on the host
 (`seed.build_bundle`, attachments inlined; an invalid seed fails the plan), uploaded as `/tmp/cuw/mail_bundle.json`,
 and written into a fresh mailbox and Thunderbird profile by `thunderbird.load_seed`.
 **mail_view**: while Thunderbird is still closed, `mailnews.default_view_flags: 0` goes
 into the seeded profile's `prefs.js` (through own `cuw_mail.profile.set_prefs`, which keeps every other
 line), so the message lists start flat, sorted by date, with no thread grouping. A reply delivered during the call
 (`via: email`) is then a new row of its own and never adds a thread arrow to an older row the user can see.
 Measured on pro_multi_1 in loop 3: after `thunderbird.deliver` of `jonah_suite_fix`, "Re: Larkspur Gresham
 clinic" is its own row under the 08:52 message, which shows no arrow
 (`var/cuw/b09/live_l3/thread_after_reply.png`).
6. **osworld**: OSWorld's own `SetupController`, unmodified, one step at a time (`src/vm/setup/osworld_steps.py`, in
 OSWorld's venv; downloads cached in `var/cuw/osworld_cache`). `googledrive`, `login`,
 `tidy_desktop`, `act`, `replay` and `proxy` steps are refused.
 **ide** (a scenario with `vscode` or `os` among its apps): provisioning ops, `os.setup` (the terminal's bash
 hook) and, with vscode, `vscode.setup_bridge` (the bridge extension, `force-renderer-accessibility` in argv.json,
 `editor.accessibilitySupport: off`), before VS Code starts. Measured 0.7 s.
7. **windows**, in order: the launch command from `config/apps.yaml` (`{path}` replaced by `open`, quoted; `open: ""` or
 no `open` starts the app alone), wait for a new window of that app that is **not a start-up window** ("Audacity is
 starting up...", "GIMP Startup"), confirm it is still there 3 s later (else launch once more), maximize it. Then:
 - `window`: which of the app's windows (`os`: terminal, files, settings);
 - `files`: more absolute paths handed to the same app by its launcher (`code FILE`; the executor waits until the
 file's name shows in the title, at most 6 s each);
 - `run`: one line typed (xdotool) into the window's terminal and Enter: GNOME Terminal, or VS Code's integrated
 terminal (opened with Ctrl+` first). Before the keys go, the window is activated and `xdotool getactivewindow`
 must name it (up to four tries, else the step fails), and again after Ctrl+` opens VS Code's terminal, so a
 dialog that took the focus never receives the line;
 - **Shotcut's Notes layout**: when Shotcut opens a `.mlt` from the start files whose `shotcut:projectNote` is not
 empty, the image's saved layout (`/opt/cuw/layouts/shotcut_notes.conf`) is copied in before Shotcut starts, so the
 Notes panel shows the producer's notes from the first frame (an editor who writes project notes keeps that panel
 open). A project without notes keeps Shotcut's default layout. On a disk without the saved layout
 `shotcut.show_panel {panel: Notes}` shows it once the window is up (measured: same screen).
 Chrome: the first launch's stderr goes to `/tmp/osworld_chrome_stderr.log` (OSWorld's Chrome steps wait for its
 "DevTools listening" line), the 9222 bridge is started, and a later Chrome URL opens as a tab over DevTools.
 After Thunderbird opens on a seeded mailbox: `thunderbird.wait_ready` (every folder synced, new-mail alerts on).
8. **front**: activates that app's window (looked up again by app) and checks it is the active one.
9. **pointer**: one motion inside the front window (LibreOffice 7.3 fixes its window origin on the first motion), then
 the pointer rests on an empty stretch of the top bar at (1400, 12), where nothing shows a tooltip (resting over an
 app showed one on Shotcut's Elements panel labelled the emoji under the pointer).
10. **settle**: waits until two screenshots a second apart match (windows finished drawing), at most 20 s.

`plan()` checks everything it can on the host first and lists every problem at once. Measured in loop 3 on cuw
(2026-10-19 23:23 to 23:42 UTC), each scenario file as it stood then, on a freshly booted pool VM (owner b09), every
setup step ok and `report["image"]` = cuw-vm in every report. The VM's date is what `date` said right after the
setup. Reports, the record, and start and end screenshots are in `var/cuw/b09/replay_l3/<id>/`:

| scenario | steps beyond desktop, image, files, app_ops, windows, front, settle | setup | the VM's date after setup |
|---|---|---|---|
| pro_single_1 | none | 8.2 s | host time (no `start.clock`) |
| pro_multi_1 | clock, sites (supplier, by name), mail, mail_view, mail_ready | 16.4 s | 2026-10-19 09:30 HKT |
| pro_multi_2 | clock, mail, mail_view, mail_ready | 18.7 s | 2026-10-19 09:30 HKT |
| pro_multi_3 | clock, sites (crm) | 16.2 s | 2026-10-19 09:30 HKT |
| ide_single_1 | clock, ide | 21.2 s | 2026-10-14 09:58 HKT |
| ide_multi_1 | clock_sync, ide, an OSWorld step | 27.0 s | host time (no `start.clock`) |
| ide_multi_2 | clock, ide | 26.1 s | 2026-10-30 15:40 HKT |
| ide_multi_3 | clock, ide | 25.9 s | 2026-10-30 15:40 HKT |
| studio_single_1 | the Notes layout | 9.0 s | host time (no `start.clock`) |
| studio_multi_1 | none | 18.9 s | host time |
| studio_multi_2 | none | 17.9 s | host time |
| studio_multi_3 | none | 16.5 s | host time |
| port_sheets_task1 | none | 9.4 s | host time |

One ide_multi_3 run stopped at the plan: four of its start files no longer matched their sha256 pins while
its owner (l2x) was editing them. That is the plan doing its job; the next run, after the owner re-pinned, set up.

The clock: a scenario without `start.clock` shows the host's real time in Hong Kong's zone (for example "Oct 20
07:27" at 23:27 UTC). Every scenario whose screen shows dates from its story (mail, sites, file times) now sets
`start.clock`; the Studio scenarios, pro_single_1, ide_multi_1 and the port do not. Whether their stories need a
fixed date is their owners' call; the executor sets any clock a scenario gives.

```bash
$PY src/vm/setup/executor.py --scenario pro_multi_1 --plan-only    # check only, no VM
$PY src/vm/setup/executor.py --slot 23 --scenario pro_multi_1       # prints the JSON report
```

## 8. Sessions: replays from Python (`src/vm/setup/session.py`)

`VMSession(slot, owner)` is what a replay needs: `boot()` (a fresh VM;
`slot=None` takes the first free pool slot), `reset(start, apps)` or `reset_scenario(id)` (boot, then the setup
executor), `run(calls)` (tool calls `{tool, args}` in order: each tool is mapped to its op through
`data/apps/op_table.json`, or by the contract's naming rule `<app>_<verb>` -> `<app>.<verb>` when the table lags;
host-side tools such as `zoom` come back as skipped; a long-running op is polled through the op its receipt names until
it ends, and its reply carries `final`), `op(op, args)`, `capture(path)` (a file's bytes), `snapshot(app)`, and
`down()`. Used as a `with` block, the VM is removed at the end (`keep=True` keeps it).

**Tool calls go the agent's way**. `run()` and `op()` send each request as the harness
does: `core.run` through OSWorld's `/run_python`, which kills the op's Python after 30 s, with the harness's 20 s lock
wait (`LOCK_WAIT_S`, `config/world.yaml`). A reply that never came (the 30 s kill, a dead server) comes back as
`{ok: false, error: {code: transport}, effect: unknown}`, the way the harness reads it. Each reply carries
`transport`. `run(calls, transport="execute")` sends them through `/execute` (up to 120 s) instead; `snapshot()`
always uses `/execute` (it is the checker's view, not an agent call), and so do the setup executor's own ops.

Measured in loop 3 on cuw (each scenario on a fresh pool VM, every oracle call of its three stages played in
order through `/run_python`, then own collector, `scoring.state.collect`, and scorer, `scoring.evaluate.score`,
on the end state and a written call record of those calls; script
`var/cuw/b09/tools/replay_l3.py`, results in `var/cuw/b09/replay_l3/`):

| scenario | oracle calls ok | stage checks ST1, ST2, ST3 | total, boot to verdict |
|---|---|---|---|
| pro_single_1 | 7 of 7 | pass, pass, pass | 31 s |
| pro_multi_1 | 17 of 17 | pass, pass, pass | 39 s |
| pro_multi_2 | 13 of 13 | pass, pass, pass | 45 s |
| pro_multi_3 | 19 of 19 | pass, pass, pass | 52 s |
| ide_single_1 | 6 of 6 | pass, pass, pass | 44 s |
| ide_multi_1 | 3 of 3 | pass, pass, pass | 51 s |
| ide_multi_2 | 5 of 5 | pass, **fail**, pass (see below) | 145 s |
| ide_multi_3 | 4 of 4 | pass, pass, pass | 47 s |
| studio_single_1 | 6 of 6 | pass, pass, pass | 84 s |
| studio_multi_1 | 7 of 7 | pass, pass, pass | 105 s |
| studio_multi_2 | 8 of 8 | pass, pass, pass | 249 s |
| studio_multi_3 | 7 of 7 | pass, pass, pass | 105 s |
| port_sheets_task1 | 7 of 7 | pass, pass, pass | 36 s |

Read it carefully:
- These are the stage checks only (`check_pass`), on oracles played back to back. Rubrics need the call's speech and
 pop-ups, which a replay of tool calls does not have; whole-scenario verdicts with counterfactuals are the cell
 owners' replays and certification.
- **ide_multi_2 ST2** fails in this replay for a timing reason, not a VM one: its oracle starts a 96 s build, the
 tool's receipt comes back at 60 s ("still running"), and the next two calls (the alias fix, the second build) follow
 at once. The end screenshot (`replay_l3/ide_multi_2/end.png`) shows it: the second build line was typed into the
 terminal while the first build ran, started only when the first ended, and was at route 1 of 12 when the end
 state was collected, although its `os_run_command` had come back completed after 37.7 s. An agent watching the
 screen waits; the oracle needs a wait, and a command typed into a busy terminal should not read as completed
 (requests to l2x in loop 3 log).
- **ide_multi_2 and ide_multi_3** are refused by the scorer's lint today (rubric kinds `agent_said` and
 `speech_cadence`, which B12 has not built yet), so their stage checks were scored with `force=True`.
- No call needed more than 30 s inside `/run_python`: long operations (exports, encodes, builds) return a receipt at
 once and are polled.

## 9. Local sites in the VM ()

- Chrome opens `http://<site>.test`; `/etc/hosts` maps the four names to 127.0.0.1; the router (`cuw-sites.service`,
 `/opt/cuw/sites/router.py`, stdlib, runs as `user`) listens on 127.0.0.1:80 and forwards by Host name to the site's
 own port: supplier 8101, crm 8102, intranet 8103, travel 8104 (`/opt/cuw/sites/routes.json`, re-read when it changes).
 Request bodies, cookies and headers pass through; it adds `X-Forwarded-For`, `X-Forwarded-Host` and
 `X-Forwarded-Proto` (the sites refuse `/__state` when they are present).
- The router answers 404 for `/__state` and anything under it. The checker calls the site's port directly inside the
 VM: `curl http://127.0.0.1:8101/__state/<query>`.
- A name with no running site gets a plain 502 page ("Site not available").
- How the executor starts a site: `src/sites/<site>/site.json` (all four have one), else the default:

```json
{"start": ["/usr/bin/python3", "{app}/server.py", "--host", "127.0.0.1", "--port", "{port}",
           "--state", "{state}", "--seed", "{seed}"],
 "reset": [],
 "health": "/",
 "health_timeout_s": 30}
```

 Placeholders: `{app}` (`/opt/cuw/sites/src/<site>`), `{sites_src}` (`/opt/cuw/sites/src`, the shared `sitekit`),
 `{port}`, `{state}` (emptied before each start), `{seed}` (a copy of `data/sites/<site>/`), `{host}`
 (`<site>.test`). The site runs as `user` with `/usr/bin/python3` 3.10 (stdlib and sqlite3); its log is
 `/opt/cuw/log/<site>.log`. Health means HTTP 2xx or 3xx on `health`.
- A scenario's few changed records: `data/scenarios/<id>/sites/<site>/overlay.json` is copied into the seed folder as
 `overlay.json` (the owner confirmed this is what sitekit reads).
- Measured on cuw: all four sites started in 4.6 s together (each healthy in 1 s, 200 directly and through the
 router) and rendered in four Chrome tabs (Tarnwick Supply, Quoralis, Fernlow Commons, Halcyra). On cuw,
 pro_multi_1's supplier site started through the same step and its 17 oracle calls ran on it.
- **Plain HTTP, on purpose for now.** The sites are served as `http://<site>.test`, so Chrome shows "Not secure"
 before the address, and Chrome blocks a plain-HTTP download started by a click on the page. The agent's
 `chrome_download` goes through DevTools and is not blocked (pro_multi_1's PDF download ran on the image). HTTPS (a TLS
 router with a local certificate authority trusted in the VM user's NSS database, plain HTTP redirected) needs no
 site change, but it changes every URL in the scenario files and their certified replays, so it is put to the
 lead as a decision for the maintainers; it is still open after loop 3, and no cuw was built for it.

## 10. Building the image

```bash
# image_spec.yaml says what goes in (the disk is cuw.qcow2)
$PY src/vm/provision/build_image.py create                   # the empty overlay
scripts/vm_up.sh 21 --disk cuw.qcow2 --provision --owner b09
$PY src/vm/provision/build_image.py render --slot 21
$PY src/vm/provision/build_image.py provision --slot 21 -v   # kit and bundles uploaded, root then user steps
$PY src/vm/provision/build_image.py firstrun --slot 21       # each Studio app once: window, live ping, close
$PY src/vm/provision/build_image.py layouts --slot 21        # Shotcut with View > Notes, closed, layout kept
$PY src/vm/provision/build_image.py facts --slot 21 --out facts_vN_before_freeze.json
$PY src/vm/provision/build_image.py finalize --slot 21 --keep-current   # manifest, power-off, freeze; CURRENT stays
$PY scripts/vm_smoke.py --slot 21 --boot --disk cuw.qcow2 # the new disk, every app; then the tests
echo cuw.qcow2 > var/vm/CURRENT    # only after both passed
```

- `provision` runs `provision_root.sh` (root) then `provision_user.sh` (user); both are idempotent and print a checklist
 (`== step ...`). Root steps: quiet, apt_hold, apt_install (every group under `apt.install`, each as
 `name=version` from `apt.versions`), apt_purge, bundles,
 grow_root, hosts, site_runtime, server_fix, gimp_launcher, chrome_wrappers, layouts_dir, fonts. User steps:
 update_notifier_off, software_updates_off, apt_leftovers, audacity, shotcut (the spec's `section/key` settings),
 handbrake (ghb preferences), gimp_profile (gimprc keys), chrome_quiet (profile preferences and the empty
 download list, with Chrome closed), vscode_quiet (settings.json keys and the git extension's global state), dirs.
- **Bundles are kept, not unpacked again**: each unpacked bundle holds its sha256 in `<dest>/.cuw_bundle_sha256`, and
 `render` marks a bundle `adopt` when the backing disk's manifest pins the same file and sha256 (it is then neither
 uploaded nor unpacked).
- `firstrun` opens each Studio app once (screenshot, WM_CLASS, the app_ping round trip) and restores the saved user
 config of GIMP, VLC, Audacity and Shotcut afterwards. `layouts` starts Shotcut on the seeded settings, maximizes it,
 presses View > Notes over AT-SPI (`src/vm/provision/shotcut_layout.py`), closes it so Shotcut writes `windowState2`,
 installs that settings file as `/opt/cuw/layouts/shotcut_notes.conf` and puts the seeded settings back.
- `finalize` writes `/etc/cuw/manifest.json`, removes firstrun's leftovers, powers the guest off from inside (6.3 s;
 a `docker stop` would lose the guest's unwritten cache), freezes the disk and points `CURRENT` at it. Facts, logs
 and screenshots land in `var/cuw/b09/`.
- `vm_smoke.py` also checks what the disk's own manifest says its spec put in: every apt package installed, the Chrome
 wrappers first on PATH with their switch, the VS Code keys, the saved layouts (an older disk is judged by its own
 spec).

## 11. Rules

- Only `vm_up.sh` and `vm_down.sh` start and remove these VMs, and only your own (`--owner`, an agent id). Never `docker stop`,
 `exec` or `rm` a container you did not start, including SheetsWorld's `tau2av-calcworld-vm-*` and `avfd-android`.
- Give your slot back (`vm_down.sh SLOT --owner <you>`) when you are done; the pool has seven slots for everyone.
- Everything listens on 127.0.0.1 on the host. Inside the VM, VLC's web interface (OSWorld's vlcrc) and the 9222 socat
 bridge (OSWorld's own Chrome recipe) listen on all of the VM's interfaces, which is what lets the container forward
 them; the VM sits behind the container's NAT and only the four ports above are published, on loopback.
- Never write a frozen disk or the base image. Use `--provision` only on a disk that is not frozen.
- Big files stay under `var/cuw/`.
- Never send an Audacity script command before its start-up is over (section 5).
