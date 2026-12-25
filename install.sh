#!/usr/bin/env bash
# CYBERDECK installer: one script with a menu for everything.
#
#   On the Pi, no clone needed (downloads the repo to ~/Mini-Cyberdeck first):
#       curl -fsSL https://raw.githubusercontent.com/notthepotato/Mini-Cyberdeck/master/install.sh | bash
#   From a clone:
#       bash install.sh                 menu
#       bash install.sh --quick         app + GPIO + network tools + boot into CYBERDECK, no menu
#       bash install.sh --all           the quick setup plus the MESH and VESPER add-ons
#       bash install.sh --only app,mesh pick parts: app deps tools kit boot mesh vesper
#       bash install.sh --update        pull the latest code and update what's installed
#       bash install.sh --status        what's installed
#   Other options: --dir DIR (where the app goes, default ~/Documents/UI), --text (no menus,
#   plain questions), --help. Safe to run again any time.
set -uo pipefail

REPO_URL="${CYBERDECK_REPO_URL:-https://github.com/notthepotato/Mini-Cyberdeck.git}"
CLONE_DIR="${CYBERDECK_REPO:-$HOME/Mini-Cyberdeck}"

# ---- bootstrap: piped from curl, so there's no repo next to this script yet ------------
SELF="${BASH_SOURCE[0]:-}"
SRC=""
if [ -n "$SELF" ] && [ -f "$(dirname "$SELF")/UI/cyberdeck.py" ]; then
    SRC="$(cd "$(dirname "$SELF")" && pwd)"
fi
if [ -z "$SRC" ]; then
    echo "== CYBERDECK installer: downloading the code to $CLONE_DIR =="
    if ! command -v git >/dev/null 2>&1; then
        sudo apt-get update -qq && sudo apt-get install -y -qq git || { echo "Couldn't install git."; exit 1; }
    fi
    if [ -d "$CLONE_DIR/.git" ]; then
        git -C "$CLONE_DIR" pull --ff-only -q || echo "(couldn't update $CLONE_DIR; using what's there)"
    else
        git clone -q "$REPO_URL" "$CLONE_DIR" || { echo "Download failed. Check the internet connection."; exit 1; }
    fi
    # stdin is the curl pipe; give the menus the keyboard back
    if (exec </dev/tty) 2>/dev/null; then
        exec bash "$CLONE_DIR/install.sh" "$@" </dev/tty
    fi
    exec bash "$CLONE_DIR/install.sh" "$@"
fi

UI_SRC="$SRC/UI"
TARGET="${CYBERDECK_DIR:-$HOME/Documents/UI}"
TARGET_GIVEN="${CYBERDECK_DIR:-}"
VDIR="${VESPER_DIR:-$HOME/Vesper}"
TEXT_MODE=0
ACTION=""
PICKS=""
BACK_TO_MENU=0
STALE=0

usage() { sed -n '2,14p' "$SRC/install.sh" | sed 's/^# \{0,1\}//'; }

while [ $# -gt 0 ]; do
    case "$1" in
        --quick) ACTION=install; PICKS="app deps tools boot" ;;
        --all) ACTION=install; PICKS="app deps tools boot mesh vesper" ;;
        --only) ACTION=install; PICKS="$(echo "${2:-}" | tr ',' ' ')"; shift ;;
        --update) ACTION=update ;;
        --after-update) ACTION=after-update ;;
        --stale) STALE=1 ;;
        --menu) BACK_TO_MENU=1 ;;
        --status) ACTION=status ;;
        --dir) TARGET="${2:?--dir needs a folder}"; TARGET_GIVEN=1; shift ;;
        --text) TEXT_MODE=1 ;;
        -h | --help) usage; exit 0 ;;
        *) echo "Unknown option: $1 (see --help)"; exit 1 ;;
    esac
    shift
done
if [ "$(id -u)" -eq 0 ] && [ "$ACTION" != status ]; then
    echo "Run this as your normal user (not with sudo); it asks for sudo itself."
    exit 1
fi
if [ -z "$TARGET_GIVEN" ] && [ ! -f "$TARGET/cyberdeck.py" ]; then
    # not in the usual place: the 'cyberdeck' command and the autostart know where it is
    for f in "$HOME/.local/bin/cyberdeck" "$HOME/.bash_profile" "$HOME/.profile"; do
        [ -f "$f" ] || continue
        d="$(sed -n 's|.*bash "\(/[^"]*\)/launch-cyberdeck\.sh".*|\1|p' "$f" | head -n1)"
        if [ -n "$d" ] && [ -f "$d/cyberdeck.py" ]; then TARGET="$d"; break; fi
    done
fi
case "$TARGET" in /*) ;; *) TARGET="$PWD/$TARGET" ;; esac
[ -d "$TARGET" ] && TARGET="$(cd "$TARGET" && pwd)"
CONF="$TARGET/cyberdeck.conf"
for p in $PICKS; do
    case "$p" in
        app | deps | tools | kit | boot | mesh | vesper) ;;
        *) echo "Unknown part '$p'. Parts: app deps tools kit boot mesh vesper"; exit 1 ;;
    esac
done

APP_FILES="cyberdeck.py meshlink.py vesperlink.py selfcheck.py launch-cyberdeck.sh install-autostart.sh \
uninstall-autostart.sh install-mesh.sh install-vesper.sh"
TOOLS_PKGS="nmap arp-scan fping iw network-manager bluez netcat-openbsd socat curl minicom screen git"
KIT_PKGS="masscan tcpdump tshark aircrack-ng nikto gobuster sqlmap hydra john hashcat flashrom openocd"
BEGIN_MARK="# >>> cyberdeck autostart >>>"

# ---- small helpers ------------------------------------------------------------------------
# Menus need whiptail (part of Raspberry Pi OS) and a terminal of at least 60x18; decided once
# here, because inside $(...) stdout is a pipe even though the menus still reach the screen.
MENUS=0
if [ "$TEXT_MODE" = 0 ] && command -v whiptail >/dev/null 2>&1 && [ -t 0 ] && [ -t 1 ] &&
    [ "$(tput cols 2>/dev/null || echo 0)" -ge 60 ] && [ "$(tput lines 2>/dev/null || echo 0)" -ge 18 ]; then
    MENUS=1
fi
use_menus() { [ "$MENUS" = 1 ]; }
box_size() {   # sets H W for whiptail from the terminal size
    local cols lines
    cols="$(tput cols 2>/dev/null || echo 80)"
    lines="$(tput lines 2>/dev/null || echo 24)"
    H=$((lines - 4)); [ "$H" -gt 24 ] && H=24
    W=$((cols - 6)); [ "$W" -gt 78 ] && W=78
}
say() { printf '%s\n' "$*"; }
header() { printf '\n\033[1;36m== %s ==\033[0m\n' "$*"; }
ask_yes() {   # ask_yes "question" default(y|n)
    local ans hint="[y/N]"
    [ "$2" = y ] && hint="[Y/n]"
    if use_menus; then
        box_size
        if [ "$2" = y ]; then
            whiptail --title "CYBERDECK" --yesno "$1" 10 "$W"
        else
            whiptail --title "CYBERDECK" --defaultno --yesno "$1" 10 "$W"
        fi
        return
    fi
    read -r -p "$1 $hint " ans || ans=""
    ans="${ans:-$2}"
    [[ "$ans" =~ ^[yY] ]]
}
show() {   # show "title" "text": a message box, or plain text
    if use_menus; then
        box_size
        local n h
        n="$(printf '%s\n' "$2" | wc -l)"
        h=$((n + 7))
        if [ "$h" -le "$H" ]; then
            whiptail --title "$1" --msgbox "$2" "$h" "$W"
        else
            whiptail --title "$1" --scrolltext --msgbox "$2" "$H" "$W"   # Tab to OK, arrows scroll
        fi
    else
        header "$1"
        printf '%s\n' "$2"
    fi
}
conf_get() { [ -f "$CONF" ] && sed -n "s/^$1=//p" "$CONF" | tail -n1 | tr -d '"'; }
conf_set() {
    touch "$CONF"
    if grep -q "^$1=" "$CONF"; then
        sed -i "s|^$1=.*|$1=$2|" "$CONF"
    else
        echo "$1=$2" >> "$CONF"
    fi
}
pkg_installed() { dpkg -s "$1" >/dev/null 2>&1; }
APT_READY=0
apt_install() {   # installs the packages that exist in this OS's repos and aren't installed yet
    local want=() missing=() p
    for p in "$@"; do pkg_installed "$p" || want+=("$p"); done
    [ ${#want[@]} -eq 0 ] && { say "      already installed"; return 0; }
    if [ "$APT_READY" = 0 ]; then
        say "      updating package lists..."
        sudo apt-get update -qq || { say "      apt-get update failed (no internet?)"; return 1; }
        APT_READY=1
    fi
    local avail=()
    for p in "${want[@]}"; do
        if grep -q "Candidate: [^(]" <<<"$(apt-cache policy "$p" 2>/dev/null)"; then avail+=("$p"); else missing+=("$p"); fi
    done
    [ ${#missing[@]} -gt 0 ] && say "      not available on this OS, skipped: ${missing[*]}"
    [ ${#avail[@]} -eq 0 ] && return 0
    say "      installing: ${avail[*]}"
    # shellcheck disable=SC2024  # the log is ours, in /tmp
    sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq -o DPkg::Lock::Timeout=120 "${avail[@]}" >/tmp/cyberdeck-apt.log 2>&1 && return 0
    say "      apt-get failed; last lines of /tmp/cyberdeck-apt.log:"
    tail -n 5 /tmp/cyberdeck-apt.log | sed 's/^/        /'
    return 1
}
count_installed() { local n=0 p; for p in "$@"; do pkg_installed "$p" && n=$((n + 1)); done; echo "$n"; }

keep_display() {   # a text size or margin typed into the old launch script moves to cyberdeck.conf
    local name old
    for name in FONT_SIZE MARGIN; do
        old="$(sed -n "s/^$name=[^0-9]*\([0-9][0-9]*\)[^0-9]*\$/\1/p" "$TARGET/launch-cyberdeck.sh" 2>/dev/null | head -n1)"
        [ -n "$old" ] && [ -z "$(conf_get "CYBERDECK_$name")" ] || continue
        case "$name$old" in FONT_SIZE11 | MARGIN2) continue ;; esac     # the defaults
        conf_set "CYBERDECK_$name" "$old"
        say "      kept your $([ "$name" = MARGIN ] && echo margin || echo 'text size') of $old"
    done
}

# ---- the parts ---------------------------------------------------------------------------
do_app() {
    header "CYBERDECK app -> $TARGET"
    if [ "$TARGET" = "$(cd "$UI_SRC" && pwd)" ]; then
        say "      running straight from the repo, nothing to copy"
    else
        local stamp backup changed=0 f
        mkdir -p "$TARGET"
        stamp="$(date +%Y%m%d-%H%M%S)"
        backup="$TARGET/.backup/$stamp"
        keep_display
        for f in $APP_FILES; do
            [ -f "$UI_SRC/$f" ] || continue
            if [ -f "$TARGET/$f" ] && ! cmp -s "$UI_SRC/$f" "$TARGET/$f"; then
                mkdir -p "$backup" && cp -p "$TARGET/$f" "$backup/"
                changed=$((changed + 1))
            fi
            cp "$UI_SRC/$f" "$TARGET/$f"
        done
        chmod +x "$TARGET"/*.sh
        say "      copied the app files (your cyberdeck.conf and notes are kept)"
        [ "$changed" = 1 ] && say "      1 changed file was backed up to $backup"
        [ "$changed" -gt 1 ] && say "      $changed changed files were backed up to $backup"
    fi
    # a 'cyberdeck' command that works from any terminal
    mkdir -p "$HOME/.local/bin"
    cat >"$HOME/.local/bin/cyberdeck" <<EOF
#!/usr/bin/env bash
exec bash "$TARGET/launch-cyberdeck.sh" "\$@"
EOF
    chmod +x "$HOME/.local/bin/cyberdeck"
    say "      'cyberdeck' command: $HOME/.local/bin/cyberdeck (works after your next login)"
}

do_deps() {
    header "GPIO library for the fan RPM readout"
    if python3 -c "import lgpio" 2>/dev/null; then
        say "      lgpio is already there"
        return 0
    fi
    apt_install python3-lgpio python3-gpiozero
}

do_tools() {
    header "Network tools (NET and PTEST pages)"
    # shellcheck disable=SC2086
    apt_install $TOOLS_PKGS
}

do_kit() {
    header "Full security kit (PTEST kit panel)"
    say "      for testing your own gear only; this is a few hundred MB"
    # tshark asks whether non-root users may capture; answer "no" so it installs unattended
    echo "wireshark-common wireshark-common/install-setuid boolean false" | sudo debconf-set-selections 2>/dev/null
    # shellcheck disable=SC2086
    apt_install $KIT_PKGS
}

do_boot() {
    header "Boot straight into CYBERDECK"
    bash "$TARGET/install-autostart.sh" --no-addons --no-reboot || return 1
    BOOT_CHANGED=1
    if [ -t 0 ] && ask_yes "Adjust the text size or the safe margin for your screen now? (You can do it later from the menu.)" n; then
        do_display
    fi
}

do_mesh() {
    header "MESH add-on"
    bash "$TARGET/install-mesh.sh" --from-autostart
}

do_vesper() {
    header "VESPER add-on"
    bash "$TARGET/install-vesper.sh" --from-autostart
}

do_display() {
    local font margin
    font="$(conf_get CYBERDECK_FONT_SIZE)"; font="${font:-11}"
    margin="$(conf_get CYBERDECK_MARGIN)"; margin="${margin:-2}"
    if use_menus; then
        box_size
        font="$(whiptail --title "Text size" --inputbox \
            "Kiosk font size. Bigger = bigger text and fewer columns.\nAbout 11 suits a 5\" 800x480 screen." 11 "$W" "$font" 3>&1 1>&2 2>&3)" || return 0
        margin="$(whiptail --title "Safe margin" --inputbox \
            "Blank cells kept on every edge, for screens that crop the edges.\n0 = none, 2 = default, try 3-6 if text is cut off." 11 "$W" "$margin" 3>&1 1>&2 2>&3)" || return 0
    else
        read -r -p "Text size (bigger = bigger text) [$font]: " ans && font="${ans:-$font}"
        read -r -p "Safe margin in cells (0-8) [$margin]: " ans && margin="${ans:-$margin}"
    fi
    if ! [[ "$font" =~ ^[0-9]+$ ]] || [ "$font" -lt 6 ] || [ "$font" -gt 40 ]; then
        show "Text size" "Text size must be a number from 6 to 40. Nothing changed."
        return 0
    fi
    if ! [[ "$margin" =~ ^[0-9]+$ ]] || [ "$margin" -gt 12 ]; then
        show "Safe margin" "The margin must be a number from 0 to 12. Nothing changed."
        return 0
    fi
    conf_set CYBERDECK_FONT_SIZE "$font"
    conf_set CYBERDECK_MARGIN "$margin"
    if use_menus; then
        show "Display" "Saved: text size $font, margin $margin.
They take effect the next time CYBERDECK starts in full-screen mode."
    else
        say "      saved: text size $font, margin $margin (takes effect next time CYBERDECK starts)"
    fi
}

status_text() {
    local app boot kiosk gpio mesh vesper vstate model font margin
    if [ -f "$TARGET/cyberdeck.py" ]; then
        if cmp -s "$UI_SRC/cyberdeck.py" "$TARGET/cyberdeck.py"; then app="installed in $TARGET, up to date"
        else app="installed in $TARGET, OLDER than this repo (run Update)"; fi
    else
        app="not installed"
    fi
    if grep -qsF "$BEGIN_MARK" "$HOME/.profile" "$HOME/.bash_profile"; then boot="on"; else boot="off"; fi
    if command -v cage >/dev/null 2>&1 && command -v foot >/dev/null 2>&1; then kiosk="installed"; else kiosk="not installed"; fi
    if python3 -c "import lgpio" 2>/dev/null; then gpio="lgpio ready"; else gpio="lgpio missing"; fi
    # shellcheck disable=SC2086
    local ntools nkit; ntools="$(count_installed $TOOLS_PKGS)"; nkit="$(count_installed $KIT_PKGS)"
    mesh="$(conf_get CYBERDECK_MESH)"; mesh="${mesh:-not set up}"
    if [ -f "$VDIR/.env" ]; then
        vstate="$(systemctl is-active vesper 2>/dev/null || true)"
        model="$(sed -n 's/^VESPER_LOCAL_MODEL=//p' "$VDIR/.env" | tail -n1)"
        vesper="installed in $VDIR, service ${vstate:-unknown}, local model ${model:-none}"
    else
        vesper="not installed"
    fi
    font="$(conf_get CYBERDECK_FONT_SIZE)"; margin="$(conf_get CYBERDECK_MARGIN)"
    local wc_tools wc_kit
    wc_tools="$(echo "$TOOLS_PKGS" | wc -w)"; wc_kit="$(echo "$KIT_PKGS" | wc -w)"
    cat <<EOF
Repo:            $SRC ($(git -C "$SRC" log -1 --format='%h, %cd' --date=short 2>/dev/null || echo "not a git clone"))
App:             $app
Boot into deck:  $boot
Kiosk:           cage + foot $kiosk
Fan GPIO:        $gpio
Network tools:   $ntools of $wc_tools installed
Security kit:    $nkit of $wc_kit installed
MESH:            $mesh
VESPER:          $vesper
Display:         text size ${font:-11 (default)}, margin ${margin:-2 (default)}
EOF
}

do_update() {
    header "Updating"
    if [ -d "$SRC/.git" ]; then
        if git -C "$SRC" pull --ff-only -q; then
            say "      repo now at $(git -C "$SRC" log -1 --format='%h %s')"
        else
            say "      couldn't download the new version; carrying on with the copy that's here"
            PULL_FAILED=1
        fi
    fi
    # the installer itself may have changed: carry on with the new copy
    local args=(--after-update --dir "$TARGET")
    [ "${PULL_FAILED:-0}" = 1 ] && args+=(--stale)
    [ "$TEXT_MODE" = 1 ] && args+=(--text)
    [ "$BACK_TO_MENU" = 1 ] && args+=(--menu)
    exec bash "$SRC/install.sh" "${args[@]}"
}

after_update() {
    local did=()
    if [ -f "$TARGET/cyberdeck.py" ] || [ "$TARGET" = "$(cd "$UI_SRC" && pwd)" ]; then
        do_app && did+=("app")
    fi
    if [ -d "$VDIR/.git" ]; then
        header "VESPER"
        local before
        before="$(git -C "$VDIR" rev-parse HEAD)"
        if ! git -C "$VDIR" pull --ff-only -q 2>/dev/null; then
            say "      couldn't download the update (no internet, or you changed files in $VDIR); VESPER stays as it is"
        elif (cd "$VDIR" && bash install.sh >/tmp/vesper-update.log 2>&1); then
            say "      updated to $(git -C "$VDIR" log -1 --format='%h %s')"
            if systemctl is-active --quiet vesper 2>/dev/null; then sudo systemctl restart vesper && say "      service restarted"; fi
            did+=("VESPER")
        else
            # new code without its packages might not start after a reboot, so go back (--keep: never over your own edits)
            git -C "$VDIR" reset -q --keep "$before" && say "      went back to the version that was working"
            say "      VESPER update didn't finish; run the update again. Details: /tmp/vesper-update.log"
        fi
    fi
    if [ ${#did[@]} -eq 0 ] && [ ! -f "$TARGET/cyberdeck.py" ] && [ ! -d "$VDIR/.git" ]; then
        show "Nothing to update" "CYBERDECK isn't in $TARGET.

If it's in another folder, name it:
  bash $SRC/install.sh --update --dir THE/FOLDER
If this deck doesn't have it yet, set it up:
  bash $SRC/install.sh"
        return 0
    fi
    if [ "$STALE" = 1 ]; then
        show "CYBERDECK is NOT up to date" "Couldn't download the new version. Either there's no internet, or files in
$SRC were changed. To see which:
  git -C $SRC status --short
Then run the update again."
        return 0
    fi
    show "Update done" "Updated: ${did[*]:-nothing}.

To flash newer MeshBoost firmware onto the T-Beam, run the MESH add-on again from the menu.
Restart CYBERDECK (Q, then 'cyberdeck') to use the new version.
To test every part of the deck: cyberdeck --check"
}

do_uninstall() {
    local picks=""
    if use_menus; then
        box_size
        picks="$(whiptail --title "Remove" --separate-output --checklist \
            "What should be removed? Your files, notes and settings stay." "$H" "$W" 3 \
            boot "Boot into CYBERDECK (go back to the desktop)" OFF \
            vesper "Stop VESPER and don't start it at boot" OFF \
            command "The 'cyberdeck' command" OFF 3>&1 1>&2 2>&3)" || return 0
    else
        ask_yes "Stop booting into CYBERDECK (back to the desktop)?" n && picks+=" boot"
        ask_yes "Stop VESPER and don't start it at boot?" n && picks+=" vesper"
        ask_yes "Remove the 'cyberdeck' command?" n && picks+=" command"
    fi
    for p in $picks; do
        case "$p" in
            boot) bash "$TARGET/uninstall-autostart.sh" --no-reboot && BOOT_CHANGED=1 ;;
            vesper) sudo systemctl disable --now vesper && say "VESPER stopped (its files are still in $VDIR)" ;;
            command) rm -f "$HOME/.local/bin/cyberdeck" && say "Removed ~/.local/bin/cyberdeck" ;;
        esac
    done
}

# ---- running a set of parts --------------------------------------------------------------
BOOT_CHANGED=0
RESULTS=()
run_parts() {   # run_parts "app deps ..." in a fixed, safe order
    local part
    for part in app deps tools kit boot mesh vesper; do
        [[ " $1 " == *" $part "* ]] || continue
        if [ "$part" != app ] && [ "$part" != deps ] && [ "$part" != tools ] && [ "$part" != kit ] &&
            [ ! -f "$TARGET/install-autostart.sh" ]; then
            RESULTS+=("$part: skipped (install the app first)")
            continue
        fi
        if "do_$part"; then RESULTS+=("$part: done"); else RESULTS+=("$part: DIDN'T FINISH (see above)"); fi
    done
    show "Finished" "$(printf '%s\n' "${RESULTS[@]}")

$(status_text)"
    RESULTS=()
}

pick_parts() {   # checklist; prints the chosen tags
    local app_on=ON boot_on=ON deps_on=ON tools_on=ON SHORT_TARGET="$TARGET"
    python3 -c "import lgpio" 2>/dev/null && deps_on=OFF
    # shellcheck disable=SC2086
    [ "$(count_installed $TOOLS_PKGS)" = "$(echo "$TOOLS_PKGS" | wc -w)" ] && tools_on=OFF
    case "$TARGET" in "$HOME"/*) SHORT_TARGET="~${TARGET#"$HOME"}" ;; esac
    [ -f "$TARGET/cyberdeck.py" ] && cmp -s "$UI_SRC/cyberdeck.py" "$TARGET/cyberdeck.py" && app_on=OFF
    grep -qsF "$BEGIN_MARK" "$HOME/.profile" "$HOME/.bash_profile" && boot_on=OFF
    if use_menus; then
        box_size
        whiptail --title "Choose what to install" --separate-output --checklist \
            "Space ticks/unticks, Enter starts. Everything is safe to re-run." "$H" "$W" 7 \
            app "CYBERDECK app -> $SHORT_TARGET" "$app_on" \
            deps "GPIO library for the fan RPM readout" "$deps_on" \
            tools "Network tools for the NET / PTEST pages" "$tools_on" \
            kit "Full security kit (big: tshark, aircrack-ng...)" OFF \
            boot "Boot straight into CYBERDECK, full screen" "$boot_on" \
            mesh "MESH add-on: Meshtastic T-Beam (page 9)" OFF \
            vesper "VESPER add-on: AI assistant (page 0)" OFF 3>&1 1>&2 2>&3
        return
    fi
    local out=""
    ask_yes "Install/update the CYBERDECK app in $TARGET?" y && out+=" app"
    ask_yes "Install the GPIO library for the fan readout?" y && out+=" deps"
    ask_yes "Install the network tools (nmap, arp-scan, iw...)?" y && out+=" tools"
    ask_yes "Install the full security kit (big)?" n && out+=" kit"
    ask_yes "Boot straight into CYBERDECK?" y && out+=" boot"
    ask_yes "Set up the MESH add-on (Meshtastic T-Beam)?" n && out+=" mesh"
    ask_yes "Set up the VESPER add-on (AI assistant)?" n && out+=" vesper"
    echo "$out"
}

do_tbeam() {   # flash or repair the T-Beam, or record its startup log
    local c
    if use_menus; then
        box_size
        c="$(whiptail --title "T-Beam (MeshBoost)" --cancel-button "Back" --menu \
            "Plug the T-Beam into the deck with a data USB cable first." 10 "$W" 2 \
            1 "Flash MeshBoost (also repairs a T-Beam that won't start)" \
            2 "Record its startup log (shows why it won't start)" 3>&1 1>&2 2>&3)" || return 0
    else
        header "T-Beam (MeshBoost)"
        say "  1) Flash MeshBoost (also repairs a T-Beam that won't start)"
        say "  2) Record its startup log (shows why it won't start)"
        read -r -p "Choose 1-2 (Enter to go back): " c || c=""
    fi
    case "$c" in
        1) bash "$UI_SRC/install-mesh.sh" --flash ;;
        2) bash "$UI_SRC/install-mesh.sh" --log ;;
        *) return 0 ;;
    esac
    read -r -p "Press Enter to go back to the menu " _ || true
}

main_menu() {
    local choice picks
    BACK_TO_MENU=1
    while true; do
        if use_menus; then
            box_size
            choice="$(whiptail --title "CYBERDECK installer" --cancel-button "Exit" --menu \
                "$(git -C "$SRC" log -1 --format='Repo at %h (%cd)' --date=short 2>/dev/null)" "$H" "$W" 8 \
                1 "Quick setup: app, fan GPIO, network tools, boot into it" \
                2 "Choose what to install..." \
                3 "Display: text size and safe margin" \
                4 "Update: pull the latest code and update" \
                5 "Status: what's installed" \
                6 "T-Beam: flash or repair MeshBoost..." \
                7 "Remove..." \
                8 "Exit" 3>&1 1>&2 2>&3)" || choice=8
        else
            header "CYBERDECK installer"
            say "  1) Quick setup: app, fan GPIO, network tools, boot into it"
            say "  2) Choose what to install"
            say "  3) Display: text size and safe margin"
            say "  4) Update: pull the latest code and update"
            say "  5) Status: what's installed"
            say "  6) T-Beam: flash or repair MeshBoost"
            say "  7) Remove"
            say "  8) Exit"
            read -r -p "Choose 1-8: " choice || choice=8
        fi
        case "$choice" in
            1) run_parts "app deps tools boot" ;;
            2) picks="$(pick_parts)" && [ -n "${picks//[[:space:]]/}" ] && run_parts "$(echo "$picks" | tr '\n' ' ')" ;;
            3) do_display ;;
            4) do_update ;;
            5) show "Status" "$(status_text)" ;;
            6) do_tbeam ;;
            7) do_uninstall ;;
            8 | "") break ;;
        esac
    done
}

finish() {
    if [ "$BOOT_CHANGED" = 1 ] && ask_yes "The boot setup changed. Reboot now?" n; then
        sudo reboot
    fi
    say "Done. Run 'bash $SRC/install.sh' any time to change things."
}

case "$ACTION" in
    install) run_parts "$PICKS"; finish ;;
    update) do_update ;;
    after-update) after_update; [ "$BACK_TO_MENU" = 1 ] && main_menu; finish ;;
    status) status_text ;;
    *) main_menu; finish ;;
esac
