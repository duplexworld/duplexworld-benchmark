#!/usr/bin/env bash
#runs INSIDE the VM as root (build_image.py uploads it): the system part of the ComputerUseWorld image. Idempotent.
#
# Reads the rendered spec from $1 (default /tmp/cuw/provision/spec.json, made by build_image.py from image_spec.yaml)
# and the provision kit next to this script (site_router.py, the OSWorld clone's pyxcursor.py).
# Every step prints "== step <name>" so the log reads as a checklist.
set -euo pipefail
SPEC="${1:-/tmp/cuw/provision/spec.json}"
KIT="$(cd "$(dirname "$0")" && pwd)"
export DEBIAN_FRONTEND=noninteractive
spec() {  # spec KEY [KEY...]: one value of the rendered spec (a list prints space separated)
  /usr/bin/python3 - "$SPEC" "$@" <<'PY'
import json, sys
v = json.load(open(sys.argv[1]))
for k in sys.argv[2:]:
    v = v[k]
print(" ".join(map(str, v)) if isinstance(v, list) else v)
PY
}
spec_or() {  # spec_or DEFAULT KEY [KEY...]: like spec, or DEFAULT when a key is missing
  /usr/bin/python3 - "$SPEC" "$@" <<'PY'
import json, sys
v = json.load(open(sys.argv[1]))
for k in sys.argv[3:]:
    v = v.get(k) if isinstance(v, dict) else None
    if v is None:
        print(sys.argv[2]); sys.exit(0)
print(" ".join(map(str, v)) if isinstance(v, list) else v)
PY
}
APT_OPTS=(-o Dir::Etc::sourceparts=- -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold -q -y)

echo "== step quiet"
if [ "$(spec quiet disable_unattended_upgrades)" = "True" ]; then
  systemctl disable --now unattended-upgrades.service >/dev/null 2>&1 || true
fi
# wait for any running apt or dpkg (the image's boot can start one)
for _ in $(seq 1 60); do
  if pgrep -x apt-get >/dev/null || pgrep -x dpkg >/dev/null || pgrep -f unattended-upgrade >/dev/null; then sleep 2; else break; fi
done

echo "== step apt_hold"
# shellcheck disable=SC2046
apt-mark hold $(spec apt hold) >/dev/null
apt-mark showhold | tr '\n' ' '; echo

echo "== step apt_install"
apt-get update "${APT_OPTS[@]}" >/dev/null
# every group under apt.install (studio, tools, fonts, mail, ide, ...), each as name=version when apt.versions pins it
# (the versions cuw measured): a later build gets the same packages, or apt stops with "Version ... was not found"
# when the mirror dropped one, instead of a silently different disk
PKGS="$(/usr/bin/python3 -c "import json; a = json.load(open('$SPEC'))['apt']; v = a.get('versions') or {}; print(' '.join(p + ('=' + v[p] if p in v else '') for g in a['install'].values() for p in g))")"
echo "packages: $PKGS"
# a simulated run first: refuse to upgrade anything already installed (an OSWorld app must keep its version)
upgrades="$(apt-get -s install "${APT_OPTS[@]}" $PKGS 2>/dev/null | grep -E '^Inst [^ ]+ \[' || true)"
if [ -n "$upgrades" ]; then
  echo "provision: refusing, the install would upgrade installed packages:"; echo "$upgrades"; exit 10
fi
# shellcheck disable=SC2086
apt-get install "${APT_OPTS[@]}" $PKGS
apt-get clean
for svc in $(spec apt disable_services); do systemctl disable --now "$svc.service" >/dev/null 2>&1 || true; done

echo "== step apt_purge"
PURGE="$(spec apt purge 2>/dev/null || true)"
if [ -n "$PURGE" ]; then
  # shellcheck disable=SC2086
  sim="$(apt-get -s purge "${APT_OPTS[@]}" $PURGE 2>/dev/null | grep -E '^(Purg|Remv) ' || true)"
  extra="$(echo "$sim" | awk '{print $2}' | grep -vxF -f <(echo "$PURGE" | tr ' ' '\n') || true)"
  if [ -n "$extra" ]; then
    echo "provision: refusing, purging $PURGE would also remove:"; echo "$extra"; exit 11
  fi
  if [ -n "$sim" ]; then
    # shellcheck disable=SC2086
    apt-get purge "${APT_OPTS[@]}" $PURGE >/dev/null
  fi
  echo "purged: $(echo "$sim" | awk '{print $2}' | tr '\n' ' ')"
fi

echo "== step local_debs"
# .debs from the kit (local_debs), each sha256 checked; apt installs them from the files with the same refusal
# as apt_install: nothing already installed may be upgraded (python3.10-venv must match the image's python3.10)
DEBS=""
for f in $(/usr/bin/python3 -c "import json; print(' '.join(sorted((json.load(open('$SPEC')).get('local_debs') or {}).get('files') or {})))"); do
  want="$(/usr/bin/python3 -c "import json, sys; print(json.load(open('$SPEC'))['local_debs']['files'][sys.argv[1]])" "$f")"
  got="$(sha256sum "$KIT/debs/$f" | cut -d' ' -f1)"
  if [ "$got" != "$want" ]; then echo "provision: $f: sha256 $got, the spec pins $want"; exit 15; fi
  DEBS="$DEBS $KIT/debs/$f"
done
if [ -n "$DEBS" ]; then
  # shellcheck disable=SC2086
  upgrades="$(apt-get -s install "${APT_OPTS[@]}" $DEBS 2>/dev/null | grep -E '^Inst [^ ]+ \[' || true)"
  if [ -n "$upgrades" ]; then
    echo "provision: refusing, the local debs would upgrade installed packages:"; echo "$upgrades"; exit 16
  fi
  # shellcheck disable=SC2086
  apt-get install "${APT_OPTS[@]}" $DEBS >/dev/null
  apt-get clean
  # shellcheck disable=SC2086
  dpkg-query -W -f '${Package} ${Version}\n' $(for d in $DEBS; do dpkg-deb -f "$d" Package; done)
fi

echo "== step bundles"
# portable builds: check the uploaded file's sha256, unpack into dest (replacing an older unpack), add a launcher
# and a desktop entry; /usr/local/bin comes before /usr/bin on PATH, so `shotcut` and `audacity` start these
for b in $(/usr/bin/python3 -c "import json; print(' '.join(k for k, v in json.load(open('$SPEC')).get('bundles', {}).items() if isinstance(v, dict)))"); do
  file="$KIT/bundles/$(spec bundles "$b" file)"; want="$(spec bundles "$b" sha256)"; dest="$(spec bundles "$b" dest)"
  exe="$(spec bundles "$b" exe)"; launcher="$(spec bundles "$b" launcher)"; kind="$(spec bundles "$b" kind)"
  marker="$dest/.cuw_bundle_sha256"
  if [ -x "$exe" ] && { [ "$(cat "$marker" 2>/dev/null)" = "$want" ] || [ "$(spec_or False bundles "$b" adopt)" = "True" ]; }; then
    # already unpacked from this exact file (its marker, or the backing disk's manifest): keep it, rewrite nothing
    [ -f "$marker" ] || echo "$want" > "$marker"
    echo "$b: kept, $dest holds $want"
  else
    got="$(sha256sum "$file" | cut -d' ' -f1)"
    if [ "$got" != "$want" ]; then echo "provision: $b: sha256 $got, the spec pins $want"; exit 12; fi
    rm -rf "$dest" "$dest.new"; mkdir -p "$dest.new"
    case "$kind" in
      txz) tar xJf "$file" -C "$dest.new" ;;
      appimage)
        tmp="$(mktemp -d /tmp/cuw_appimage.XXXX)"; cp "$file" "$tmp/app.AppImage"; chmod +x "$tmp/app.AppImage"
        (cd "$tmp" && ./app.AppImage --appimage-extract >/dev/null)
        cp -a "$tmp/squashfs-root/." "$dest.new/"; rm -rf "$tmp" ;;
      *) echo "provision: $b: unknown bundle kind $kind"; exit 13 ;;
    esac
    echo "$want" > "$dest.new/.cuw_bundle_sha256"
    mv "$dest.new" "$dest"; chown -R root:root "$dest"; chmod -R a+rX,go-w "$dest"
  fi
  test -x "$exe" || { echo "provision: $b: $exe missing after unpack"; exit 14; }
  case "$b" in
    shotcut)
      cat > "$launcher" <<SH
#!/bin/sh
# ComputerUseWorld: Shotcut from its portable bundle ($dest). Shotcut's own start script changes to its install
# folder, so relative file arguments are made absolute first. The accessibility bridge stays on (app_ops shotcut
# reads Shotcut's state over AT-SPI) and --noupgrade hides the upgrade prompt.
export QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1
n=\$#
while [ "\$n" -gt 0 ]; do
  a="\$1"; shift; n=\$((n - 1))
  case "\$a" in -*|/*|*://*) ;; *) [ -e "\$a" ] && a="\$(readlink -f "\$a")" ;; esac
  set -- "\$@" "\$a"
done
exec $exe --noupgrade "\$@"
SH
      ;;
    *)
      printf '#!/bin/sh\n# ComputerUseWorld: %s from its bundle (%s)\nexec %s "$@"\n' "$b" "$dest" "$exe" > "$launcher" ;;
  esac
  chmod 0755 "$launcher"
  desk="/usr/local/share/applications/$(spec bundles "$b" desktop)"; icon="$(spec bundles "$b" icon)"
  install -d /usr/local/share/applications
  case "$b" in
    shotcut) name="Shotcut"; generic="Video Editor"; cats="AudioVideo;Video;AudioVideoEditing;" ;;
    audacity) name="Audacity"; generic="Sound Editor"; cats="AudioVideo;Audio;AudioVideoEditing;" ;;
    *) name="$b"; generic=""; cats="AudioVideo;" ;;
  esac
  printf '[Desktop Entry]\nType=Application\nName=%s\nGenericName=%s\nExec=%s %%F\nIcon=%s\nTerminal=false\nCategories=%s\nStartupWMClass=%s\n' \
    "$name" "$generic" "$launcher" "$icon" "$cats" "$b" > "$desk"
  echo "$b: $(du -sh "$dest" | cut -f1) in $dest, launcher $launcher"
done
update-desktop-database /usr/local/share/applications >/dev/null 2>&1 || true

echo "== step grow_root"
if [ "$(spec grow_root)" = "True" ]; then
  root_dev="$(findmnt -n -o SOURCE /)"
  disk="/dev/$(lsblk -no PKNAME "$root_dev")"; part="${root_dev##*[!0-9]}"
  growpart "$disk" "$part" || echo "growpart: nothing to grow (exit $?)"
  resize2fs "$root_dev" >/dev/null 2>&1 || true
  df -h / | tail -1
fi

echo "== step hosts"
sed -i '/^# cuw sites begin$/,/^# cuw sites end$/d' /etc/hosts
{
  echo "# cuw sites begin"
  /usr/bin/python3 -c "import json; [print(ip, ' '.join(names)) for ip, names in json.load(open('$SPEC'))['hosts'].items()]"
  echo "# cuw sites end"
} >> /etc/hosts
grep -A3 '^# cuw sites begin' /etc/hosts

echo "== step site_runtime"
SITES_ROOT="$(spec sites root)"
install -d -o user -g user "$SITES_ROOT" "$(dirname "$SITES_ROOT")/log"
install -o user -g user -m 0644 "$KIT/site_router.py" "$SITES_ROOT/router.py"
/usr/bin/python3 -c "import json; s=json.load(open('$SPEC'))['sites']; json.dump({'port': s['router_port'], 'routes': s['ports']}, open('$SITES_ROOT/routes.json','w'), indent=1)"
chown user:user "$SITES_ROOT/routes.json"
cat > /etc/systemd/system/cuw-sites.service <<UNIT
[Unit]
Description=ComputerUseWorld site router (Host header to each local site's port)
After=network.target

[Service]
User=user
ExecStart=/usr/bin/python3 $SITES_ROOT/router.py --config $SITES_ROOT/routes.json
AmbientCapabilities=CAP_NET_BIND_SERVICE
Restart=on-failure
RestartSec=2

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now cuw-sites.service >/dev/null 2>&1
sleep 1; systemctl is-active cuw-sites.service

echo "== step server_fix"
if [ "$(spec server pyxcursor_fix)" = "True" ] && [ -s "$KIT/pyxcursor.py" ]; then
  install -o user -g user -m 0664 "$KIT/pyxcursor.py" /home/user/server/pyxcursor.py
  sha256sum /home/user/server/pyxcursor.py
fi

echo "== step gimp_launcher"
cat > /usr/local/bin/cuw-gimp <<'SH'
#!/bin/sh
# ComputerUseWorld: GIMP with its Script-Fu server on 127.0.0.1:10008 (app_ops gimp talks to it). Arguments are files.
exec gimp -b '(plug-in-script-fu-server 1 "127.0.0.1" 10008 "/tmp/cuw-gimp-script-fu.log")' "$@"
SH
chmod 0755 /usr/local/bin/cuw-gimp

echo "== step chrome_wrappers"
# Chrome as OSWorld starts it, plus the spec's switches: a wrapper per name in /usr/local/bin (first on PATH)
/usr/bin/python3 - "$SPEC" <<'PY'
import json, os, shlex, sys
c = json.load(open(sys.argv[1])).get("chrome") or {}
flags = " ".join(shlex.quote(f) for f in c.get("flags") or [])
for name in c.get("wrappers") or []:
    real = "/usr/bin/" + name
    if not os.path.exists(real):
        sys.exit("chrome_wrappers: %s is missing" % real)
    path = "/usr/local/bin/" + name
    with open(path, "w") as f:
        f.write("#!/bin/sh\n# ComputerUseWorld: %s as OSWorld starts it, plus switches that keep Chrome's own update "
                "notice off the screen (image_spec.yaml chrome)\nexec %s %s \"$@\"\n" % (name, real, flags))
    os.chmod(path, 0o755)
    print(path, "->", real, flags)
PY

echo "== step layouts_dir"
# saved app layouts (build_image.py layouts writes them after firstrun; the setup executor copies one into place)
install -d -m 0755 /opt/cuw/layouts
ls /opt/cuw/layouts

echo "== step fonts"
fc-cache -f >/dev/null 2>&1 || true
fc-list : family | sort -u | wc -l

echo "== step venv"
# the project venv (spec venv), from the uploaded wheelhouse only (--no-index, --require-hashes against the lock).
# Kept when it already holds this lock (its sha256 in <path>/.cuw_lock_sha256), else made again from nothing.
VENV="$(spec_or '' venv path)"
if [ -n "$VENV" ]; then
  LOCK="$KIT/$(spec venv lock)"; VOWNER="$(spec venv owner)"
  want="$(sha256sum "$LOCK" | cut -d' ' -f1)"
  if [ -x "$VENV/bin/python" ] && [ "$(cat "$VENV/.cuw_lock_sha256" 2>/dev/null)" = "$want" ]; then
    echo "venv: kept, $VENV holds lock $want"
  else
    rm -rf "$VENV"; install -d -m 0755 "$(dirname "$VENV")"
    /usr/bin/python3 -m venv "$VENV"
    PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 "$VENV/bin/python" -m pip install -q --no-index \
      --find-links "$KIT/wheels" --require-hashes -r "$LOCK"
    backend="$(spec_or '' venv matplotlib_backend)"
    if [ -n "$backend" ]; then
      rc="$("$VENV/bin/python" -c 'import matplotlib, os; print(os.path.join(os.path.dirname(matplotlib.__file__), "mpl-data", "matplotlibrc"))')"
      sed -i '/^#* *backend *:/d' "$rc"; echo "backend: $backend" >> "$rc"
    fi
    echo "$want" > "$VENV/.cuw_lock_sha256"
  fi
  # shellcheck disable=SC2046
  MPLCONFIGDIR=/tmp/cuw_mpl "$VENV/bin/python" -W ignore::DeprecationWarning - $(spec venv imports) <<'PY'
import importlib, sys
vers = {m: getattr(importlib.import_module(m), "__version__", "?") for m in sys.argv[1:]}
import matplotlib, torch
print("venv:", sys.version.split()[0], " ".join("%s=%s" % kv for kv in vers.items()),
      "backend=%s" % matplotlib.get_backend(), "cuda=%s" % torch.cuda.is_available())
PY
  rm -rf /tmp/cuw_mpl
  chown -R "$VOWNER:$VOWNER" "$VENV"   # after the check, so any cache the imports wrote belongs to the owner too
  du -sh "$VENV"
fi

echo "== step user_session"
# the GNOME session already runs the systemd user instance (cuw, measured); lingering only when the spec asks
if [ "$(spec_or False user_session linger)" = "True" ]; then loginctl enable-linger user; else loginctl disable-linger user || true; fi
loginctl show-user user -p Linger -p State

install -d -m 0755 /etc/cuw
echo "== done"
