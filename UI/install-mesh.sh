#!/usr/bin/env bash
# MESH add-on setup: use a Meshtastic node (a LILYGO T-Beam running MeshBoost) from CYBERDECK.
#   bash ~/Documents/UI/install-mesh.sh           set up (safe to re-run; every step asks first)
#   bash ~/Documents/UI/install-mesh.sh --flash   just (re)flash MeshBoost; repairs a T-Beam that won't start
#   bash ~/Documents/UI/install-mesh.sh --log     record the T-Beam's startup log to ~/meshboost-boot.log
#                                                 (--log 90 records for 90 seconds; the default is 40)
#
# Setup does:
#   1. checks the MESH page files are here (meshlink.py next to cyberdeck.py)
#   2. lets you open USB serial ports without sudo (the 'dialout' group)
#   3. looks for the T-Beam on USB
#   4. optionally connects the MESH page to it automatically at start
#   5. optionally flashes the latest MeshBoost firmware onto it, then checks that it starts
#
# Undo step 4 by deleting cyberdeck.conf next to this script.
set -uo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONF="$DIR/cyberdeck.conf"
RELEASE="https://github.com/notthepotato/MeshBoost/releases/download/firmware-latest"
VENV="$HOME/.local/share/cyberdeck/esptool-venv"
LOG_FILE="$HOME/meshboost-boot.log"

say() { printf '%s\n' "$*"; }
ask() {   # ask "question" default(y|n) -> 0 for yes
    local ans
    read -r -p "$1 " ans || ans=""
    ans="${ans:-$2}"
    [[ "$ans" =~ ^[yY] ]]
}

FROM_AUTOSTART=0
MODE=setup
LOG_SECS=40
while [ $# -gt 0 ]; do
    case "$1" in
        --from-autostart) FROM_AUTOSTART=1 ;;
        --flash | --reflash) MODE=flash ;;
        --log)
            MODE=log
            if [[ "${2:-}" =~ ^[0-9]+$ ]]; then LOG_SECS="$2"; shift; fi
            ;;
        -h | --help) sed -n '2,6p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) say "unknown option: $1 (try --help)"; exit 1 ;;
    esac
    shift
done

if [ "$(id -u)" -eq 0 ]; then
    say "Run this as your normal user (not with sudo); it asks for sudo itself."
    exit 1
fi

# ---- helpers ---------------------------------------------------------------------------

# The port of the first thing on USB that looks like a Meshtastic node (judged by meshlink's
# USB name hints). With -v it also lists every serial port on stderr.
find_port() {
    (cd "$DIR" && python3 - "${1:-}" <<'PY'
import glob, sys
import meshlink
ports = sorted(glob.glob("/dev/ttyUSB*") + glob.glob("/dev/ttyACM*"))
if sys.argv[1:] == ["-v"]:
    for p in ports:
        print(f"      {p}  {meshlink.usb_label(p) or '(unknown adapter)'}", file=sys.stderr)
print(meshlink.find_node_port(ports) or "")
PY
    )
}

# The firmware version a running node reports over its serial API ("2.7.15.567b8ea"), or
# nothing if it doesn't answer within about 10 s.
node_firmware() {
    (cd "$DIR" && timeout 20 python3 - "$1" <<'PY'
import sys, time
import meshlink
m = meshlink.MeshLink()
if m.connect(sys.argv[1]):
    end = time.time() + 10
    while time.time() < end and not m.fw:
        time.sleep(0.2)
    m.disconnect(quiet=True)
print(m.fw)
PY
    ) 2>/dev/null
}

fw_is_2_8_or_newer() {   # MeshBoost is built on Meshtastic 2.8, which changed how settings are stored
    local maj min
    IFS=. read -r maj min _ <<<"$1"
    [[ "$maj" =~ ^[0-9]+$ && "$min" =~ ^[0-9]+$ ]] || return 1
    [ "$maj" -gt 2 ] || { [ "$maj" -eq 2 ] && [ "$min" -ge 8 ]; }
}

wait_for_port() {   # wait_for_port SECONDS -> prints the port, or nothing on timeout
    local end=$((SECONDS + $1)) p=""
    while [ "$SECONDS" -lt "$end" ]; do
        p="$(find_port)"
        [ -n "$p" ] && { echo "$p"; return 0; }
        sleep 1
    done
    return 1
}

download_mode_help() {
    say "      To force it into download mode: hold BOOT, press and release RST, then let go"
    say "      of BOOT (or hold BOOT while you plug the USB cable in). The screen can show"
    say "      leftover junk while it's in download mode; that's fine."
}

port_busy() {
    command -v fuser >/dev/null 2>&1 && fuser "$1" >/dev/null 2>&1
}

dialout_note() {
    if ! id -nG | tr ' ' '\n' | grep -qx dialout; then
        say "      note: you're not in the dialout group yet, so the port may say permission"
        say "      denied. Run this script without options once, then log out and back in."
    fi
}

ESPTOOL=""
ensure_esptool() {
    if [ -x "$VENV/bin/esptool" ]; then
        ESPTOOL="$VENV/bin/esptool"
    else
        say "      installing esptool into $VENV ..."
        if python3 -m venv "$VENV" >/dev/null 2>&1 && "$VENV/bin/pip" install -q "esptool>=5,<6"; then
            ESPTOOL="$VENV/bin/esptool"
        elif sudo apt-get install -y esptool >/dev/null 2>&1; then
            ESPTOOL="$(command -v esptool || command -v esptool.py)"
        fi
    fi
    if [ -z "$ESPTOOL" ]; then
        say "      couldn't install esptool (no internet?)"
        return 1
    fi
    # esptool 5 spells its commands with dashes; older versions with underscores
    FLASH_ID="flash-id"; READ_FLASH="read-flash"; WRITE_FLASH="write-flash"; ERASE_FLASH="erase-flash"
    STAY="no-reset"
    if "$ESPTOOL" version 2>/dev/null | grep -q "v4\|^4\."; then
        FLASH_ID="flash_id"; READ_FLASH="read_flash"; WRITE_FLASH="write_flash"; ERASE_FLASH="erase_flash"
        STAY="no_reset"
    fi
    return 0
}

# Records what the board prints on USB for SECONDS into FILE. It resets the board first (same
# as pressing RST) so the log starts at power-on, follows the port when the board restarts and
# drops off USB, and notes which ESP32 / USB-serial devices are plugged in as that changes.
#   record_log SECONDS FILE QUIET(0|1)
record_log() {
    local py=python3
    [ -x "$VENV/bin/python" ] && py="$VENV/bin/python"
    if ! "$py" -c "import serial" 2>/dev/null; then
        ensure_esptool >/dev/null || true   # esptool brings pyserial with it
        [ -x "$VENV/bin/python" ] && py="$VENV/bin/python"
    fi
    if ! "$py" -c "import serial" 2>/dev/null; then
        say "      couldn't load pyserial; install it with: sudo apt-get install python3-serial"
        return 1
    fi
    MESH_DIR="$DIR" "$py" - "$1" "$2" "$3" <<'PY'
import glob, os, re, sys, time
import serial
sys.path.insert(0, os.environ["MESH_DIR"])
import meshlink

secs, path, quiet = float(sys.argv[1]), sys.argv[2], sys.argv[3] == "1"
ansi = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
out = open(path, "w", buffering=1)
t0 = time.time()

def note(msg):
    line = f"[{time.time() - t0:5.1f}s] {msg}"
    out.write(line + "\n")
    if not quiet:
        print(line, flush=True)

def usb_devices():
    """Espressif (ESP32-S3 native USB), Silicon Labs CP210x and WCH CH34x/CH910x devices."""
    found = []
    for d in sorted(glob.glob("/sys/bus/usb/devices/*")):
        try:
            vid = open(d + "/idVendor").read().strip()
            pid = open(d + "/idProduct").read().strip()
        except OSError:
            continue
        if vid not in ("303a", "10c4", "1a86"):
            continue
        try:
            prod = open(d + "/product").read().strip()
        except OSError:
            prod = ""
        found.append(f"{vid}:{pid} {prod}".strip())
    return found

note(f"recording for {secs:.0f} s")
ser, last_usb, did_reset, buf, bad = None, None, False, b"", set()
started = re.compile(r"MeshBoost \d")
end = t0 + secs
while time.time() < end:
    usb = usb_devices()
    if usb != last_usb:
        note("usb: " + ("; ".join(usb) if usb else "no ESP32 or USB-serial device connected"))
        last_usb = usb
    if ser is None:
        port = meshlink.find_node_port(sorted(glob.glob("/dev/ttyACM*") + glob.glob("/dev/ttyUSB*")))
        if not port:
            time.sleep(0.25)
            continue
        try:
            s = serial.Serial()
            s.port, s.baudrate, s.timeout = port, 115200, 0.2
            s.dtr = False   # DTR low keeps BOOT released, so a reset starts the firmware
            s.rts = False
            s.open()
        except (serial.SerialException, OSError) as e:
            if port not in bad:
                note(f"can't open {port}: {e}")
                bad.add(port)
            time.sleep(0.5)
            continue
        ser = s
        note(f"listening on {port}")
        if not did_reset:
            did_reset = True
            try:
                s.rts = True    # RTS pulls EN low: the same as pressing RST
                time.sleep(0.1)
                s.rts = False
                note("reset the board, so the log starts from power-on")
            except (serial.SerialException, OSError):
                note("couldn't reset it over USB; press RST on the board now")
    try:
        data = ser.read(4096)
    except (serial.SerialException, OSError):
        note("serial port went away (the board restarted or dropped off USB)")
        try:
            ser.close()
        except Exception:
            pass
        ser = None
        continue
    if data:
        buf += data
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            text = ansi.sub("", line.decode("utf-8", "replace")).rstrip("\r")
            note("| " + text)
            if quiet and started.search(text):
                end = min(end, time.time() + 3)   # it's up: a few more lines, then stop
if buf.strip():
    note("| " + ansi.sub("", buf.decode("utf-8", "replace")).rstrip())
note("done")
PY
}

# One word about a recorded log: running, crash, noapp, output, silent, blocked, noport or nousb.
log_verdict() {
    local f="$1"
    if grep -q "can't open" "$f" && ! grep -q "listening on" "$f"; then
        echo blocked
    elif grep -Eq "Guru Meditation|Backtrace:|abort\(\) was called|assert failed|Brownout detector" "$f"; then
        echo crash
    elif grep -q "| .*MeshBoost [0-9]" "$f"; then
        echo running
    elif grep -Eq "invalid header|No bootable app|Failed to verify|ota data partition invalid|image at 0x" "$f"; then
        echo noapp
    elif grep -q "^\[ *[0-9.]*s\] | ." "$f"; then
        echo output
    elif grep -q "listening on" "$f"; then
        echo silent
    elif grep -q "usb: [0-9a-f]\{4\}:" "$f"; then
        echo noport
    else
        echo nousb
    fi
}

explain_verdict() {   # explain_verdict VERDICT
    case "$1" in
        running)
            say "      MeshBoost started fine ($(grep -o "MeshBoost [0-9][^:]*" "$LOG_FILE" | head -1))."
            say "      In CYBERDECK press 9, then O if the MESH page isn't connected yet." ;;
        crash)
            say "      The firmware crashed while starting. The log has the crash report:"
            say "      $LOG_FILE  (send it over so the crash can be fixed)"
            grep -E "Guru Meditation|Backtrace:|abort\(\)|assert failed|Brownout" "$LOG_FILE" | head -3 | sed 's/^/        /' ;;
        noapp)
            say "      The chip couldn't find a firmware it can start. Do a full install:"
            say "      bash $DIR/install-mesh.sh --flash" ;;
        output)
            say "      The board printed a startup log but never got to MeshBoost. Last lines:"
            grep "^\[ *[0-9.]*s\] | ." "$LOG_FILE" | tail -4 | sed 's/^/        /'
            say "      Full log: $LOG_FILE" ;;
        silent)
            say "      Its serial port opened but stayed silent, so it's stuck before the firmware"
            say "      starts (or it's sitting in download mode). Do a full install:"
            say "      bash $DIR/install-mesh.sh --flash" ;;
        blocked)
            say "      Its serial port wouldn't open:"
            grep "can't open" "$LOG_FILE" | head -1 | sed 's/^\[[^]]*\] /        /'
            say "      'Permission denied' means the dialout group isn't active yet (log out and back"
            say "      in); 'busy' means CYBERDECK or another program has the port open." ;;
        noport)
            say "      The board is on USB but has no serial port, so it's running something"
            say "      else (often LilyGO's TinyUF2 bootloader). Do a full install:"
            say "      bash $DIR/install-mesh.sh --flash" ;;
        nousb)
            say "      Nothing showed up on USB. Try another cable (some only charge) or USB port;"
            say "      on battery, press PWR to switch the T-Beam on." ;;
    esac
}

# ---- flashing --------------------------------------------------------------------------
PORT=""
flash_meshboost() {
    if [ -z "$PORT" ]; then
        say "      no T-Beam on USB right now."
        download_mode_help
        say "      waiting up to 90 s for it to show up (Ctrl+C to stop)..."
        PORT="$(wait_for_port 90)" || PORT=""
        if [ -z "$PORT" ]; then
            say "      still nothing. Try another USB cable (some only charge) or another port."
            return 1
        fi
        say "      found it on $PORT"
    fi
    if port_busy "$PORT"; then
        say "      $PORT is in use (CYBERDECK or another program has it open). Quit it and re-run."
        return 1
    fi
    say "      asking the node which firmware it runs..."
    local fw
    fw="$(node_firmware "$PORT")"
    if [ -n "$fw" ]; then
        say "      it runs Meshtastic $fw"
    else
        say "      it isn't answering as a Meshtastic node (not running, or stuck restarting)"
    fi
    ensure_esptool || return 1

    say "      asking the board what chip it has..."
    local info board
    info=$("$ESPTOOL" --port "$PORT" --after "$STAY" "$FLASH_ID" 2>&1)
    if ! echo "$info" | grep -qi "ESP32"; then
        say "      couldn't talk to the board:"
        echo "$info" | tail -3 | sed 's/^/        /'
        download_mode_help
        say "      waiting up to 60 s for you to do that..."
        sleep 3
        PORT="$(wait_for_port 60)" || PORT=""
        [ -n "$PORT" ] || { say "      it didn't come back on USB; re-run with --flash when it's plugged in"; return 1; }
        info=$("$ESPTOOL" --port "$PORT" --after "$STAY" "$FLASH_ID" 2>&1)
        if ! echo "$info" | grep -qi "ESP32"; then
            say "      still can't talk to it:"
            echo "$info" | tail -3 | sed 's/^/        /'
            return 1
        fi
    fi
    if echo "$info" | grep -qi "ESP32-S3"; then
        board="tbeam-s3-core"; say "      ESP32-S3: T-Beam Supreme"
    else
        board="tbeam"; say "      ESP32: T-Beam v1.x"
    fi

    local tmp factory="meshboost-$board-factory.bin" update="meshboost-$board-update.bin"
    tmp="$(mktemp -d)"
    say "      downloading $factory ..."
    if ! curl -fsSL -o "$tmp/$factory" "$RELEASE/$factory" || ! curl -fsSL -o "$tmp/SHA256SUMS" "$RELEASE/SHA256SUMS"; then
        say "      download failed. Check the internet connection, or that"
        say "      $RELEASE exists yet."
        rm -rf "$tmp"
        return 1
    fi
    if ! (cd "$tmp" && grep " $factory\$" SHA256SUMS | sha256sum -c - >/dev/null 2>&1); then
        say "      checksum mismatch, not flashing"
        rm -rf "$tmp"
        return 1
    fi
    say "      checksum OK"

    # A settings-keeping update only replaces the app at 0x10000, so it can only start if the
    # board already has the same partition table (0x8000) as MeshBoost. Boards that came with
    # LilyGO's factory firmware, TinyUF2, SoftRF or an old Meshtastic are laid out differently.
    say "      checking how the board's flash is laid out..."
    local layout=unknown
    if "$ESPTOOL" --port "$PORT" --after "$STAY" "$READ_FLASH" 0x8000 0xc00 "$tmp/board-pt.bin" >/dev/null 2>&1 \
        && [ "$(stat -c %s "$tmp/board-pt.bin" 2>/dev/null)" = 3072 ]; then
        tail -c +$((0x8000 + 1)) "$tmp/$factory" | head -c 3072 >"$tmp/meshboost-pt.bin"
        if cmp -s "$tmp/board-pt.bin" "$tmp/meshboost-pt.bin"; then layout=same; else layout=different; fi
    fi

    # Keeping settings is only safe on the same layout AND a firmware that already stores its
    # settings the 2.8 way. Updating a 2.7-or-older node in place leaves the old settings files,
    # and 2.8 can crash on them at every start (a boot loop: static on the screen, nothing on USB).
    local mode
    if [ "$layout" = different ]; then
        say "      its flash is laid out for other firmware (LilyGO's factory firmware, TinyUF2,"
        say "      SoftRF or a very old Meshtastic), so a settings-keeping update can't start."
        say "      It needs a full install, which erases everything on the board."
        ask "      Do the full install? [Y/n]" y || { rm -rf "$tmp"; return 1; }
        mode=factory
    elif [ "$layout" = same ] && [ -n "$fw" ] && fw_is_2_8_or_newer "$fw"; then
        say "      it already has the Meshtastic 2.8 / MeshBoost layout and settings format"
        if ask "      Keep the T-Beam's settings (channels, region, name)? Recommended. [Y/n]" y; then
            mode=update
        else
            mode=factory
            say "      full install: this ERASES the T-Beam's settings and node list"
            ask "      Sure? [y/N]" n || { rm -rf "$tmp"; return 1; }
        fi
    elif [ -n "$fw" ]; then
        say "      MeshBoost is built on Meshtastic 2.8, which stores settings in a new format."
        say "      Updating a $fw node and keeping its settings makes it restart over and"
        say "      over, so it needs a full install (erases its settings and node list)."
        ask "      Do the full install? [Y/n]" y || { rm -rf "$tmp"; return 1; }
        mode=factory
    else
        say "      it isn't running a firmware that answers, so a full install is the fix"
        say "      (it erases the T-Beam's settings and node list)."
        if ask "      Do the full install? [Y/n]" y; then
            mode=factory
        elif [ "$layout" = same ]; then
            mode=update
        else
            rm -rf "$tmp"
            return 1
        fi
    fi

    local args=()
    if [ "$mode" = update ]; then
        say "      downloading $update ..."
        if ! curl -fsSL -o "$tmp/$update" "$RELEASE/$update" \
            || ! (cd "$tmp" && grep " $update\$" SHA256SUMS | sha256sum -c - >/dev/null 2>&1); then
            say "      download failed or checksum mismatch, not flashing"
            rm -rf "$tmp"
            return 1
        fi
        # Blank otadata too, so the bootloader starts the app we just wrote (app0) and not a
        # leftover OTA loader in app1.
        head -c 8192 /dev/zero | tr '\0' '\377' >"$tmp/otadata-blank.bin"
        args=(0xe000 "$tmp/otadata-blank.bin" 0x10000 "$tmp/$update")
    else
        args=(0x0 "$tmp/$factory")
    fi

    local ok=1
    if [ "$mode" = factory ]; then
        say "      erasing the flash..."
        "$ESPTOOL" --port "$PORT" --after "$STAY" "$ERASE_FLASH" || ok=0
    fi
    if [ "$ok" = 1 ]; then
        say "      flashing (about a minute)..."
        if ! "$ESPTOOL" --port "$PORT" --baud 460800 "$WRITE_FLASH" "${args[@]}"; then
            say "      retrying at a slower speed..."
            "$ESPTOOL" --port "$PORT" --baud 115200 "$WRITE_FLASH" "${args[@]}" || ok=0
        fi
    fi
    rm -rf "$tmp"
    if [ "$ok" != 1 ]; then
        say "      flashing failed. Put it in download mode and run this again with --flash:"
        download_mode_help
        return 1
    fi

    say "      flashed. Checking that it starts (about 30 s; the first start after a"
    say "      full install also formats its storage)..."
    sleep 2
    record_log 30 "$LOG_FILE" 1 || return 0
    local verdict
    verdict="$(log_verdict "$LOG_FILE")"
    explain_verdict "$verdict"
    if [ "$verdict" = running ] && [ "$mode" = factory ]; then
        say "      It starts with no region, so its radio stays off until you set one: in the"
        say "      Meshtastic app, set LoRa > Region (US), then re-add your channels."
    fi
    [ "$verdict" = running ]
}

# ---- --log -----------------------------------------------------------------------------
if [ "$MODE" = log ]; then
    say "== T-Beam startup log =="
    dialout_note
    p="$(find_port)"
    if [ -n "$p" ] && port_busy "$p"; then
        say "      $p is in use (CYBERDECK or another program has it open). Quit it and re-run."
        exit 1
    fi
    [ -n "$p" ] || say "      no T-Beam serial port yet; recording anyway (plug it in now)"
    record_log "$LOG_SECS" "$LOG_FILE" 0 || exit 1
    say ""
    say "Saved to $LOG_FILE"
    explain_verdict "$(log_verdict "$LOG_FILE")"
    exit 0
fi

# ---- --flash ---------------------------------------------------------------------------
if [ "$MODE" = flash ]; then
    say "== Flash MeshBoost onto the T-Beam =="
    dialout_note
    PORT="$(find_port -v)"
    [ -n "$PORT" ] && say "      found it on $PORT"
    flash_meshboost
    exit $?
fi

# ---- setup -----------------------------------------------------------------------------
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
PORT="$(find_port -v)"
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
if ask "      Flash the latest MeshBoost build onto the T-Beam now? [y/N]" n; then
    flash_meshboost || true
else
    say "      skipped (run this with --flash any time to flash)"
fi

say ""
say "MESH add-on ready. In CYBERDECK press 9 for the MESH page."
say "If the T-Beam won't start: bash $DIR/install-mesh.sh --flash  (or --log to see why)"
if [ "$NEED_RELOGIN" = 1 ] && [ "$FROM_AUTOSTART" = 0 ]; then
    say "Log out and back in (or reboot) first, so the serial permission applies."
fi
exit 0
