#!/usr/bin/env bash
# MESH add-on setup: use a Meshtastic node (a LILYGO T-Beam running MeshBoost) from CYBERDECK.
#   Run with:   bash ~/Documents/UI/install-mesh.sh      (safe to re-run; every step asks first)
#
# What it does:
#   1. checks the MESH page files are here (meshlink.py next to cyberdeck.py)
#   2. lets you open USB serial ports without sudo (the 'dialout' group)
#   3. looks for the T-Beam on USB
#   4. optionally connects the MESH page to it automatically at start
#   5. optionally flashes the latest MeshBoost firmware onto it (keeps its settings)
#
# Undo step 4 by deleting cyberdeck.conf next to this script.
set -uo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONF="$DIR/cyberdeck.conf"
RELEASE="https://github.com/notthepotato/MeshBoost/releases/download/firmware-latest"
VENV="$HOME/.local/share/cyberdeck/esptool-venv"
FROM_AUTOSTART=0
[ "${1:-}" = "--from-autostart" ] && FROM_AUTOSTART=1

say() { printf '%s\n' "$*"; }
ask() {   # ask "question" default(y|n) -> 0 for yes
    local ans
    read -r -p "$1 " ans || ans=""
    ans="${ans:-$2}"
    [[ "$ans" =~ ^[yY] ]]
}

if [ "$(id -u)" -eq 0 ]; then
    say "Run this as your normal user (not with sudo); it asks for sudo itself."
    exit 1
fi

say "== CYBERDECK MESH add-on =="

# -- 1 ----------------------------------------------------------------------------
say "[1/5] Checking files..."
for f in cyberdeck.py meshlink.py; do
    if [ ! -f "$DIR/$f" ]; then
        say "      $f is missing from $DIR. Copy it from the repo's UI folder (git pull), then re-run."
        exit 1
    fi
done
say "      cyberdeck.py and meshlink.py are here"

# -- 2 ----------------------------------------------------------------------------
say "[2/5] USB serial permission..."
NEED_RELOGIN=0
if id -nG | tr ' ' '\n' | grep -qx dialout; then
    say "      you're already in the dialout group"
else
    if sudo usermod -aG dialout "$(id -un)"; then
        NEED_RELOGIN=1
        say "      added you to dialout (takes effect after you log out and in, or reboot)"
    else
        say "      couldn't add you to dialout; run: sudo usermod -aG dialout $(id -un)"
    fi
fi

# -- 3 ----------------------------------------------------------------------------
say "[3/5] Looking for the T-Beam on USB..."
PORT=$(cd "$DIR" && python3 - <<'PY'
import glob, sys
import meshlink
ports = sorted(glob.glob("/dev/ttyUSB*") + glob.glob("/dev/ttyACM*"))
for p in ports:
    print(f"      {p}  {meshlink.usb_label(p) or '(unknown adapter)'}", file=sys.stderr)
print(meshlink.find_node_port(ports) or "")
PY
)
if [ -n "$PORT" ]; then
    say "      found it on $PORT"
else
    say "      no Meshtastic node found. Plug the T-Beam in with a data USB cable to set up"
    say "      flashing; the MESH page will still find it later on its own."
fi

# -- 4 ----------------------------------------------------------------------------
say "[4/5] Auto-connect..."
if ask "      Connect the MESH page to the T-Beam automatically when CYBERDECK starts? [Y/n]" y; then
    touch "$CONF"
    sed -i '/^CYBERDECK_MESH=/d' "$CONF"
    echo "CYBERDECK_MESH=auto" >> "$CONF"
    say "      saved to $CONF (used by launch-cyberdeck.sh and the autostart)"
else
    say "      skipped; press 9 then O in CYBERDECK to connect by hand"
fi

# -- 5 ----------------------------------------------------------------------------
say "[5/5] MeshBoost firmware (optional)..."
flash_meshboost() {
    if [ -z "$PORT" ]; then
        say "      no T-Beam found, skipping"
        return 1
    fi
    if command -v fuser >/dev/null 2>&1 && fuser "$PORT" >/dev/null 2>&1; then
        say "      $PORT is in use (CYBERDECK or another program has it open). Quit it and re-run."
        return 1
    fi

    local esptool=""
    if [ -x "$VENV/bin/esptool" ]; then
        esptool="$VENV/bin/esptool"
    else
        say "      installing esptool into $VENV ..."
        if python3 -m venv "$VENV" >/dev/null 2>&1 && "$VENV/bin/pip" install -q "esptool>=5,<6"; then
            esptool="$VENV/bin/esptool"
        elif sudo apt-get install -y esptool >/dev/null 2>&1; then
            esptool="$(command -v esptool || command -v esptool.py)"
        fi
    fi
    if [ -z "$esptool" ]; then
        say "      couldn't install esptool (no internet?)"
        return 1
    fi
    # esptool 5 spells its commands with dashes; older versions with underscores
    local flash_id="flash-id" write_flash="write-flash" erase_flash="erase-flash"
    if "$esptool" version 2>/dev/null | grep -q "v4\|^4\."; then
        flash_id="flash_id"; write_flash="write_flash"; erase_flash="erase_flash"
    fi

    say "      asking the board what chip it has..."
    local info board
    info=$("$esptool" --port "$PORT" "$flash_id" 2>&1)
    if echo "$info" | grep -qi "ESP32-S3"; then
        board="tbeam-s3-core"; say "      ESP32-S3: T-Beam Supreme"
    elif echo "$info" | grep -qi "ESP32"; then
        board="tbeam"; say "      ESP32: T-Beam v1.x"
    else
        say "      couldn't talk to the board:"
        echo "$info" | tail -4 | sed 's/^/        /'
        say "      Hold the BOOT (middle) button while plugging it in, then re-run."
        return 1
    fi

    local mode="update" offset="0x10000"
    if ask "      Keep the T-Beam's settings (channels, region, name)? Recommended. [Y/n]" y; then
        mode="update"; offset="0x10000"
    else
        mode="factory"; offset="0x0"
        say "      full install: this ERASES the T-Beam's settings and node list"
        ask "      Sure? [y/N]" n || return 1
    fi

    local tmp file
    tmp="$(mktemp -d)"
    file="meshboost-$board-$mode.bin"
    say "      downloading $file ..."
    if ! curl -fsSL -o "$tmp/$file" "$RELEASE/$file" || ! curl -fsSL -o "$tmp/SHA256SUMS" "$RELEASE/SHA256SUMS"; then
        say "      download failed. Check the internet connection, or that"
        say "      $RELEASE exists yet."
        rm -rf "$tmp"
        return 1
    fi
    if ! (cd "$tmp" && grep " $file\$" SHA256SUMS | sha256sum -c - >/dev/null 2>&1); then
        say "      checksum mismatch, not flashing"
        rm -rf "$tmp"
        return 1
    fi
    say "      checksum OK"

    local ok=1
    if [ "$mode" = "factory" ]; then
        "$esptool" --port "$PORT" "$erase_flash" || ok=0
    fi
    if [ "$ok" = 1 ]; then
        say "      flashing (about a minute)..."
        if ! "$esptool" --port "$PORT" --baud 460800 "$write_flash" "$offset" "$tmp/$file"; then
            say "      retrying at a slower speed..."
            "$esptool" --port "$PORT" --baud 115200 "$write_flash" "$offset" "$tmp/$file" || ok=0
        fi
    fi
    rm -rf "$tmp"
    if [ "$ok" = 1 ]; then
        say "      done: the T-Beam restarts into MeshBoost (its screen shows Link and Battery pages)"
        return 0
    fi
    say "      flashing failed; the T-Beam still has its old firmware if the write never started."
    say "      Retry, or use flasher.meshtastic.org from a PC to recover it."
    return 1
}
if ask "      Flash the latest MeshBoost build onto the T-Beam now? [y/N]" n; then
    flash_meshboost || true
else
    say "      skipped (re-run this script any time to flash)"
fi

say ""
say "MESH add-on ready. In CYBERDECK press 9 for the MESH page."
if [ "$NEED_RELOGIN" = 1 ] && [ "$FROM_AUTOSTART" = 0 ]; then
    say "Log out and back in (or reboot) first, so the serial permission applies."
fi
exit 0
