#!/usr/bin/env bash
# Start CYBERDECK full screen.
#
#  * From the text console (what the Pi shows at boot after running
#    install-autostart.sh): runs inside a tiny kiosk (cage + foot) that fills
#    the whole display with no desktop, taskbar or window borders.
#  * From a desktop terminal or over SSH: just runs in that terminal.
#
# Extra arguments are passed to cyberdeck.py, e.g.
#     bash launch-cyberdeck.sh --saver 10
#
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Local settings written by the installers (CYBERDECK_MESH, CYBERDECK_VESPER,
# CYBERDECK_FONT_SIZE, CYBERDECK_MARGIN...); not in git. A variable you set
# yourself when launching (CYBERDECK_MARGIN=4 cyberdeck) wins over the file.
if [ -f "$DIR/cyberdeck.conf" ]; then
    while IFS='=' read -r key val || [ -n "$key" ]; do
        [[ "$key" =~ ^[A-Z_][A-Z0-9_]*$ ]] || continue
        val="${val%\"}"; val="${val#\"}"
        [ -n "${!key+x}" ] || export "$key=$val"
    done < "$DIR/cyberdeck.conf"
fi

# Text size in kiosk mode: bigger number = bigger text, fewer columns.
# Change it here, set CYBERDECK_FONT_SIZE, or use the installer's display settings.
FONT_SIZE="${CYBERDECK_FONT_SIZE:-11}"

# Safe-area margin (cells kept clear on every edge). Small displays often crop
# the outer edge of the picture (HDMI "overscan"); a margin keeps the UI inside
# the visible area. Bump CYBERDECK_MARGIN (e.g. to 3 or 4) if text is still cut
# off at the edges on your screen; set it to 0 if your display shows everything.
MARGIN="${CYBERDECK_MARGIN:-2}"

APP="$DIR/cyberdeck.py"

# The self-test is plain text: it needs no kiosk, and has to stay on screen.
if [ "${1:-}" = "--check" ]; then
    shift
    exec python3 "$DIR/selfcheck.py" "$@"
fi

# Already inside a desktop session or an SSH login: use this terminal, no margin.
if [ -n "${WAYLAND_DISPLAY:-}${DISPLAY:-}${SSH_CONNECTION:-}" ]; then
    cd "$DIR" || exit 1
    exec python3 "$APP" "$@"
fi

# On the bare console: full-screen kiosk if it's installed.
if command -v cage >/dev/null 2>&1 && command -v foot >/dev/null 2>&1; then
    started=$(date +%s)
    cage -s -- foot \
        --term=xterm-256color \
        --font="monospace:size=${FONT_SIZE}" \
        --working-directory="$DIR" \
        -o colors.background=000000 \
        -o colors.foreground=e0e0e0 \
        python3 "$APP" --margin "$MARGIN" "$@"
    status=$?
    # Normal exit (Q, or it ran for a while): we're done.
    if [ "$status" -eq 0 ] || [ $(( $(date +%s) - started )) -gt 5 ]; then
        exit "$status"
    fi
    echo "Full-screen kiosk could not start (exit $status), so running on the text console instead."
    sleep 2
fi

# Fallback: straight on the text console (fewer colours, but it works).
cd "$DIR" || exit 1
exec python3 "$APP" --margin "$MARGIN" "$@"
