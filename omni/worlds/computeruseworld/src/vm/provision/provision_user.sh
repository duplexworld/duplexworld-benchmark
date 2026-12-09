#!/usr/bin/env bash
#runs INSIDE the VM as "user" (build_image.py uploads it): per-user settings of the ComputerUseWorld image. Idempotent.
#
# Only settings no OSWorld task reads: banners that pop up on their own, and the Studio apps' first-run prompts and
# live-control switches. Each app owner confirms its own lines (docs/VM.md, "Live control").
set -euo pipefail
export DISPLAY="${DISPLAY:-:0}"
SPEC="${1:-$(cd "$(dirname "$0")" && pwd)/spec.json}"

echo "== step update_notifier_off"
mkdir -p ~/.config/autostart
f=~/.config/autostart/update-notifier.desktop
if [ -f "$f" ] && ! grep -q '^Hidden=true' "$f"; then echo 'Hidden=true' >> "$f"; fi
[ -f "$f" ] || printf '[Desktop Entry]\nType=Application\nName=update-notifier\nExec=update-notifier\nHidden=true\n' > "$f"
pkill -x update-notifier 2>/dev/null || true

echo "== step software_updates_off"
# The image's snap-store (GNOME Software) raises a critical "Software Updates Available to Download" banner that stays
# up and holds GNOME's single banner slot (SheetsWorld's prep kills it on every boot). Off for good: its update
# monitor (allow-updates false, written to dconf directly since the schema lives inside the snap) and its autostart.
dconf write /org/gnome/software/allow-updates false
dconf write /org/gnome/software/download-updates false
dconf write /org/gnome/software/download-updates-notify false
for a in ~/snap/snap-store/*/.config/autostart/ubuntu-software-service.desktop; do
  [ -e "$a" ] || continue
  # the snap links this file into its read-only squashfs: replace the link by a copy we can edit
  if [ -L "$a" ]; then cp --remove-destination "$(readlink -f "$a")" "$a"; chmod u+w "$a"; fi
  grep -q '^Hidden=true' "$a" || echo 'Hidden=true' >> "$a"
done
pkill -f '/snap/[s]nap-store/' 2>/dev/null || true  # [s]: never matches this script's own command line
dconf read /org/gnome/software/allow-updates

echo "== step apt_leftovers"
# the image opened the apt Audacity 2.4.2 and Shotcut 22.01 once; their settings are not the bundles'
rm -rf ~/.audacity-data ~/.config/Meltytech ~/.local/share/Meltytech

echo "== step audacity"
# Audacity 3.7.8 keeps its settings in ~/.config/audacity/audacity.cfg. A first start writes the defaults; then:
# mod-script-pipe on (a new module starts as 4, "ask", and the pipe stays closed), ModulePath and ModuleDateTime
# matching the .so (local time, as Audacity writes it), no update or usage prompt, no splash, and settings
# for scripted work: no mix-down warning on export, no dither, the Noise Reduction shortcut (app_ops audacity).
INI="/usr/bin/python3 $(cd "$(dirname "$0")" && pwd)/ini_set.py"
cfg=~/.config/audacity/audacity.cfg
mod=/opt/audacity/lib/audacity/modules/mod-script-pipe.so
aud_stop() {
  for w in $(wmctrl -lx | awk 'tolower($3) ~ /audacity/ {print $1}'); do wmctrl -ic "$w"; done
  sleep 2
  pkill -f '[o]pt/audacity/bin/audacity' 2>/dev/null || true
  pkill -f '[o]pt/audacity/bin/crashpad_handler' 2>/dev/null || true
  sleep 1
}
if [ ! -x /usr/local/bin/audacity ] || [ ! -f "$mod" ]; then
  echo "audacity: the 3.7.8 bundle is not installed (provision_root.sh bundles)"; exit 20
fi
if [ ! -s "$cfg" ]; then
  (cd /tmp && setsid /usr/local/bin/audacity > /tmp/cuw_audacity_first.log 2>&1 < /dev/null &)
  for _ in $(seq 1 40); do
    [ -s "$cfg" ] && wmctrl -lx | grep -qi 'audacity\.audacity' && break
    sleep 1
  done
  sleep 4
  aud_stop
  [ -s "$cfg" ] || { echo "audacity: no audacity.cfg after a first start"; exit 21; }
fi
mtime="$(date -d "@$(stat -c %Y "$mod")" +%Y-%m-%dT%H:%M:%S)"
$INI "$cfg" GUI ShowSplashScreen 0 \
  Update UpdateNoticeShown 1 Update DefaultUpdatesChecking 0 \
  Module mod-script-pipe 1 ModulePath mod-script-pipe "$mod" ModuleDateTime mod-script-pipe "$mtime" \
  Warnings MixMono 0 Warnings MixStereo 0 Warnings MixUnknownChannels 0 \
  Quality HQDitherAlgorithmChoice None Quality DitherAlgorithmChoice None \
  NewKeys "Effect_Audacity_Audacity_Noise Reduction_Built-in Effect: Noise Reduction" "Ctrl+Alt+Shift+N"
# the spec's own audacity settings ("section/key": value), [FileFormats] import answers
aud_keys="$(/usr/bin/python3 -c "
import json, shlex
s = (json.load(open('$SPEC')).get('audacity') or {}).get('settings') or {}
print(' '.join('%s %s %s' % (k.split('/', 1)[0], k.split('/', 1)[1], shlex.quote(str(v))) for k, v in sorted(s.items())))")"
# shellcheck disable=SC2086
[ -z "$aud_keys" ] || $INI "$cfg" $aud_keys
# the first start left an unsaved empty project: without this, the next start offers crash recovery
sed -i '/^\[ActiveProjects\]/,/^\[/{/^\[ActiveProjects\]/d;/^[0-9]*=/d}' "$cfg"
rm -rf /var/tmp/audacity-user/* /tmp/audacity_script_pipe.* 2>/dev/null || true
grep -A1 '^\[Module\]' "$cfg" >/dev/null && grep -n 'mod-script-pipe' "$cfg"

echo "== step shotcut"
# Shotcut 26.9.27 starts without a first-run dialog (measured); --noupgrade in the launcher hides the upgrade prompt.
# The spec's settings ("section/key": value) are pinned too: the timeline's waveforms and thumbnails stay on.
$INI ~/.config/Meltytech/Shotcut.conf General askUpgradeAutomatic false General checkUpgradeAutomatic false \
  $(/usr/bin/python3 -c "
import json, shlex
s = (json.load(open('$SPEC')).get('shotcut') or {}).get('settings') or {}
print(' '.join('%s %s %s' % (k.split('/', 1)[0], k.split('/', 1)[1], shlex.quote(str(v))) for k, v in sorted(s.items())))")
grep -A3 '^\[timeline\]' ~/.config/Meltytech/Shotcut.conf || true

echo "== step handbrake"
# ghb 1.5.1 keeps its preferences in ~/.config/ghb/preferences.json under "Preferences"; the spec's keys are merged in
# (UseM4v off, so an MP4 is named .mp4 from the first start), every other preference is kept as ghb wrote it
/usr/bin/python3 - "$SPEC" <<'PY'
import json, os, sys
want = (json.load(open(sys.argv[1])).get("handbrake") or {}).get("preferences") or {}
path = os.path.expanduser("~/.config/ghb/preferences.json")
doc = {}
if os.path.exists(path):
    with open(path, encoding="utf-8") as f:
        doc = json.load(f)
if want:
    doc.setdefault("Preferences", {}).update(want)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=4)
print("ghb preferences:", json.dumps({k: doc.get("Preferences", {}).get(k) for k in want}))
PY

echo "== step gimp_profile"
# the spec's gimprc keys, one "(key value)" line each, replacing a line of the same key; GIMP keeps the file's
# other lines and writes its own on quit
/usr/bin/python3 - "$SPEC" <<'PY'
import json, os, re, sys
want = (json.load(open(sys.argv[1])).get("gimp") or {}).get("gimprc") or {}
path = os.path.expanduser("~/.config/GIMP/2.10/gimprc")
lines = []
if os.path.exists(path):
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
for key, value in sorted(want.items()):
    lines = [ln for ln in lines if not re.match(r"^\(%s[\s)]" % re.escape(key), ln)]
    lines.append("(%s %s)" % (key, value))
if want:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("gimprc:", "; ".join("(%s %s)" % kv for kv in sorted(want.items())))
PY

echo "== step chrome_quiet"
# Chrome's profile preferences (dotted paths, merged) and an empty download list, written while Chrome is closed
# (a running Chrome rewrites Preferences on exit)
if pgrep -x chrome >/dev/null; then echo "chrome_quiet: Chrome is running; close it first"; exit 22; fi
/usr/bin/python3 - "$SPEC" <<'PY'
import json, os, sqlite3, sys
c = json.load(open(sys.argv[1])).get("chrome") or {}
prof = os.path.expanduser("~/.config/google-chrome/Default")
prefs = c.get("prefs") or {}
if prefs:
    path = os.path.join(prof, "Preferences")
    with open(path, encoding="utf-8") as f:
        doc = json.load(f)
    for dotted, value in sorted(prefs.items()):
        node = doc
        parts = dotted.split(".")
        for k in parts[:-1]:
            node = node.setdefault(k, {})
        node[parts[-1]] = value
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, separators=(",", ":"))
    print("Preferences:", ", ".join("%s=%s" % kv for kv in sorted(prefs.items())))
if c.get("clear_downloads"):
    con = sqlite3.connect(os.path.join(prof, "History"))
    n = con.execute("SELECT count(*) FROM downloads").fetchone()[0]
    for table in ("downloads_url_chains", "downloads_slices", "downloads"):
        if con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
            con.execute("DELETE FROM %s" % table)
    con.commit()
    con.execute("VACUUM")
    con.close()
    print("downloads cleared:", n, "rows")
PY

echo "== step vscode_quiet"
# OSWorld's VS Code: its settings.json keys stay, the spec's quiet keys are added (strict JSON, as OSWorld's
# checkers parse it); the git extension's "periodically run git fetch" question is marked as asked
/usr/bin/python3 - "$SPEC" <<'PY'
import json, os, sqlite3, sys
spec = json.load(open(sys.argv[1])).get("vscode") or {}
path = os.path.expanduser("~/.config/Code/User/settings.json")
data = {}
if os.path.exists(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)        # OSWorld's file is strict JSON; a parse error stops the build
data.update(spec.get("settings") or {})
os.makedirs(os.path.dirname(path), exist_ok=True)
with open(path, "w", encoding="utf-8") as f:
    json.dump(data, f, indent=4)
    f.write("\n")
print("settings.json:", ", ".join(sorted(data)))
db = os.path.expanduser("~/.config/Code/User/globalStorage/state.vscdb")
if spec.get("global_state") and os.path.exists(db):
    con = sqlite3.connect(db)
    for key, values in spec["global_state"].items():
        row = con.execute("SELECT value FROM ItemTable WHERE key = ?", (key,)).fetchone()
        cur = json.loads(row[0]) if row and row[0] else {}
        cur.update(values)
        con.execute("INSERT OR REPLACE INTO ItemTable (key, value) VALUES (?, ?)", (key, json.dumps(cur)))
        print("state.vscdb:", key, "=", json.dumps(cur))
    con.commit()
    con.close()
PY

echo "== step git_identity"
# the spec's git keys (user.name, user.email) in ~/.gitconfig, so `git commit` never stops to ask who you are
/usr/bin/python3 -c "
import json
for k, v in sorted((json.load(open('$SPEC')).get('git') or {}).items()):
    print(k + '\t' + str(v))" | while IFS="$(printf '\t')" read -r k v; do git config --global "$k" "$v"; done
git config --global -l

echo "== step dirs"
mkdir -p ~/Videos ~/Music ~/Pictures ~/Documents ~/Desktop
echo "== done"
