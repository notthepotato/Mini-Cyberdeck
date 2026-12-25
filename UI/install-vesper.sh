#!/usr/bin/env bash
# VESPER add-on setup: run VESPER, the deck's Claude-powered assistant, on this deck and
# chat with it from CYBERDECK (press 0).
#   Run with:   bash ~/Documents/UI/install-vesper.sh      (safe to re-run: it updates VESPER)
#
# What it does:
#   1. checks the VESPER page files are here and that this is a 64-bit system
#   2. downloads VESPER from github.com/notthepotato/Vesper (or updates it)
#   3. runs VESPER's own installer (Python packages + the vesper service)
#   4. logs VESPER in to your Claude Pro account (a link you can finish on your phone)
#   5. optionally sets up the on-device brain (Ollama + an abliterated Qwen3.5), so everyday
#      questions are answered on the deck and don't count toward your Claude plan
#   6. optionally sets up talking to it on the deck (microphone, speaker, "Hey Vesper")
#   7. decides who can reach it (just the deck, or your iPhone too) and starts it
#   8. points the CYBERDECK page at it
#
# VESPER lives in ~/Vesper (set VESPER_DIR to put it somewhere else).
# Undo: sudo systemctl disable --now vesper, delete ~/Vesper, and remove the
# CYBERDECK_VESPER line from cyberdeck.conf next to this script.
set -uo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONF="$DIR/cyberdeck.conf"
REPO="${VESPER_REPO:-https://github.com/notthepotato/Vesper.git}"
VDIR="${VESPER_DIR:-$HOME/Vesper}"
FROM_AUTOSTART=0
[ "${1:-}" = "--from-autostart" ] && FROM_AUTOSTART=1

say() { printf '%s\n' "$*"; }
ask() {   # ask "question" default(y|n) -> 0 for yes
    local ans
    read -r -p "$1 " ans || ans=""
    ans="${ans:-$2}"
    [[ "$ans" =~ ^[yY] ]]
}
env_value() {   # env_value KEY -> value from VESPER's .env (empty if unset)
    [ -f "$VDIR/.env" ] || return 0
    sed -n "s/^$1=//p" "$VDIR/.env" | tail -n 1 | tr -d '"'"'"
}
set_env() {     # set_env KEY VALUE in VESPER's .env (in place if the line exists)
    if [ -n "$(tail -c 1 "$VDIR/.env")" ]; then echo >> "$VDIR/.env"; fi     # a last line without its line break
    if grep -q "^$1=" "$VDIR/.env"; then
        sed -i "s|^$1=.*|$1=$2|" "$VDIR/.env"
    else
        echo "$1=$2" >> "$VDIR/.env"
    fi
}

if [ "$(id -u)" -eq 0 ]; then
    say "Run this as your normal user (not with sudo); it asks for sudo itself."
    exit 1
fi

say "== CYBERDECK VESPER add-on =="

# -- 1 ----------------------------------------------------------------------------
say "[1/8] Checking files and system..."
for f in cyberdeck.py vesperlink.py; do
    if [ ! -f "$DIR/$f" ]; then
        say "      $f is missing from $DIR. Copy it from the repo's UI folder (git pull), then re-run."
        exit 1
    fi
done
case "$(uname -m)" in
    aarch64 | x86_64) say "      cyberdeck.py and vesperlink.py are here, 64-bit $(uname -m)" ;;
    *)
        say "      VESPER needs a 64-bit OS (this is $(uname -m)). Flash 64-bit Raspberry Pi OS first."
        exit 1
        ;;
esac
if ! command -v git >/dev/null 2>&1; then
    say "      installing git..."
    sudo apt-get install -y -qq git >/dev/null || { say "      couldn't install git (no internet?)"; exit 1; }
fi

# -- 2 ----------------------------------------------------------------------------
say "[2/8] Getting VESPER..."
FIRST_INSTALL=1
before="$(git -C "$VDIR" rev-parse HEAD 2>/dev/null || true)"
[ -f "$VDIR/.env" ] && FIRST_INSTALL=0
if [ -d "$VDIR/.git" ]; then
    if git -C "$VDIR" pull --ff-only -q; then
        say "      updated $VDIR to $(git -C "$VDIR" log -1 --format='%h %s')"
    else
        say "      couldn't update $VDIR (no internet, or you changed files there); using what's there"
    fi
elif [ -e "$VDIR" ]; then
    say "      $VDIR already exists and isn't a VESPER checkout. Move it, or run with"
    say "      VESPER_DIR=/some/other/folder bash $0"
    exit 1
else
    if ! git clone -q "$REPO" "$VDIR"; then
        say "      download failed. Check the internet connection and that $REPO exists."
        exit 1
    fi
    say "      downloaded to $VDIR"
fi

# -- 3 ----------------------------------------------------------------------------
say "[3/8] Installing VESPER (Python packages, vesper service)..."
say "      this takes a few minutes the first time; it may ask for your sudo password"
if ! (cd "$VDIR" && bash install.sh >/tmp/vesper-install.log 2>&1); then
    say "      VESPER's installer failed. Last lines of /tmp/vesper-install.log:"
    tail -n 8 /tmp/vesper-install.log | sed 's/^/        /'
    [ -n "$before" ] && git -C "$VDIR" reset -q --keep "$before" && say "      Went back to the version that was working."
    exit 1
fi
say "      done ($(grep -m1 'Claude Code CLI' /tmp/vesper-install.log | sed 's/^ *//'))"

# -- 4 ----------------------------------------------------------------------------
say "[4/8] Claude login..."
LOGGED_IN=0
if [ -n "$(env_value CLAUDE_CODE_OAUTH_TOKEN)" ]; then
    LOGGED_IN=1
    if ask "      VESPER is already logged in. Log in again? [y/N]" n; then
        (cd "$VDIR" && bash login.sh) || say "      login didn't finish; keeping the old one"
    fi
else
    say "      VESPER uses your Claude Pro plan (no API key, nothing extra to pay)."
    say "      It shows a link: open it on your phone, sign in, and paste the code and"
    say "      then the token back here."
    if ask "      Log in now? [Y/n]" y; then
        if (cd "$VDIR" && bash login.sh); then
            LOGGED_IN=1
        else
            say "      not logged in yet; run: bash $VDIR/login.sh"
        fi
    else
        say "      skipped; run bash $VDIR/login.sh before asking it anything"
    fi
fi

# -- 5 ----------------------------------------------------------------------------
say "[5/8] On-device brain..."
local_model="$(env_value VESPER_LOCAL_MODEL)"
mem_gb="$(awk '/MemTotal/ {printf "%.1f", $2 / 1048576}' /proc/meminfo)"
if [ -n "$local_model" ]; then
    say "      using $local_model; brain mode $(env_value VESPER_BRAIN || true)"
    if ask "      Update Ollama and the model? [y/N]" n; then
        (cd "$VDIR" && bash local.sh) || say "      local model setup didn't finish; re-run: bash $VDIR/local.sh"
    fi
else
    say "      A small abliterated Qwen3.5 running on the deck answers chat, weather, printers and"
    say "      notes for free and offline; Claude only gets what it can't handle. ${mem_gb} GB RAM here:"
    say "      the 4B model needs 8 GB (the 2B fits in 4 GB). It downloads a few GB once."
    if ask "      Set it up now? [Y/n]" y; then
        (cd "$VDIR" && bash local.sh) || say "      local model setup didn't finish; re-run: bash $VDIR/local.sh"
    else
        say "      skipped; everything goes to Claude (run bash $VDIR/local.sh any time)"
    fi
fi

say "[6/8] Voice..."
if [ "$(env_value VESPER_VOICE)" = on ]; then
    say "      on (V to talk$([ "$(env_value VESPER_WAKE_WORD)" = on ] && echo ', or say its name')). To change it: bash $VDIR/voice.sh"
elif [ -f "$VDIR/voice.sh" ]; then
    say "      With a USB microphone and a speaker you can talk to VESPER on the deck: press V, or say"
    say "      \"Hey Vesper\". It all runs here; no audio leaves the deck. About 200 MB to download."
    if ask "      Set up voice now? [y/N]" n; then
        (cd "$VDIR" && bash voice.sh) || say "      voice setup didn't finish; re-run: bash $VDIR/voice.sh"
    else
        say "      skipped (run bash $VDIR/voice.sh any time)"
    fi
fi

say "[7/8] Network and service..."
host_now="$(env_value VESPER_HOST)"
default=n
[ "$FIRST_INSTALL" = 0 ] && [ "$host_now" = "0.0.0.0" ] && default=y
hint="[y/N]"; [ "$default" = y ] && hint="[Y/n]"
if ask "      Should your iPhone reach VESPER too (over Tailscale)? $hint" "$default"; then
    set_env VESPER_HOST 0.0.0.0
    say "      listening on the network on port $(env_value VESPER_PORT); still needs its password (VESPER_TOKEN)"
    if command -v tailscale >/dev/null 2>&1; then
        say "      Tailscale is installed; the deck's address is $(tailscale ip -4 2>/dev/null | head -n1 || echo '(run: sudo tailscale up)')"
    else
        say "      Tailscale isn't installed yet. See \"Reach it from anywhere\" in $VDIR/README.md"
    fi
    say "      The iPhone Shortcut setup is in the same README."
else
    set_env VESPER_HOST 127.0.0.1
    say "      only this deck can reach it (re-run this script to change that)"
fi

ntfy_now="$(env_value VESPER_NTFY_URL)"
if [ -n "$ntfy_now" ]; then
    say "      phone alerts go to the ntfy topic ${ntfy_now##*/}"
else
    say "      VESPER can push reminders and \"print finished\" alerts to your phone with the free"
    say "      ntfy app (they always show on the deck)."
    if ask "      Set up phone alerts? [y/N]" n; then
        topic="vesper-$(python3 -c 'import secrets; print(secrets.token_hex(6))')"
        set_env VESPER_NTFY_URL "https://ntfy.sh/$topic"
        say "      In the ntfy app on your iPhone, tap + and subscribe to this topic:"
        say "          $topic"
        say "      (keep the name private: anyone who knows it can read the alerts)"
    fi
fi

if sudo systemctl enable --now vesper >/dev/null 2>&1 && sudo systemctl restart vesper; then
    up=0
    port="$(env_value VESPER_PORT)"
    for _ in $(seq 1 20); do
        if curl -fsS "http://127.0.0.1:${port:-8765}/health" >/dev/null 2>&1; then
            up=1
            break
        fi
        sleep 0.5
    done
    if [ "$up" = 1 ]; then
        say "      vesper service running (starts on every boot)"
    else
        say "      the service started but isn't answering yet; check: journalctl -u vesper -n 30"
    fi
else
    say "      couldn't start the service; check: journalctl -u vesper -n 30"
fi

if { [ "$LOGGED_IN" = 1 ] || [ -n "$(env_value VESPER_LOCAL_MODEL)" ]; } &&
    ask "      Send VESPER a quick test message now? [Y/n]" y; then
    (cd "$VDIR" && .venv/bin/python -m vesper.cli "Say hello in under ten words." 2>/dev/null) | sed 's/^/      /' ||
        say "      the test didn't work; see Troubleshooting in $VDIR/README.md"
fi

# -- 6 ----------------------------------------------------------------------------
say "[8/8] CYBERDECK page..."
touch "$CONF"
sed -i '/^CYBERDECK_VESPER=/d' "$CONF"
echo "CYBERDECK_VESPER=$VDIR" >> "$CONF"
say "      saved to $CONF (used by launch-cyberdeck.sh and the autostart)"

say ""
say "VESPER add-on ready. In CYBERDECK press 0 for the VESPER page, then ENTER to ask."
[ "$FROM_AUTOSTART" = 0 ] && say "If CYBERDECK is already running, quit it (Q) and start it again to pick this up."
exit 0
