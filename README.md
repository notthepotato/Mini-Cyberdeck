# Mini-Cyberdeck

A neon, keyboard-driven terminal command deck for a Raspberry Pi: a live
Noctua fan tachometer on GPIO2, system dashboards, a recon & reference
console, a USB serial terminal, a Meshtastic mesh-radio dashboard, a chat
screen for [VESPER](https://github.com/notthepotato/Vesper) (my Claude-powered
assistant that runs on the deck), and a pile of tools — all in one TUI that
runs on anything from a 40×12 window to a full-screen monitor. On screen it
boots up as **CYBERDECK**.

Printables: <https://www.printables.com/model/1882946-mini-cyber-deck>

**[Try it in your browser](https://notthepotato.github.io/cyberdeck/)**, phone or
computer: the real code, with pretend hardware.

![Mini-Cyberdeck title screen](docs/00_title.png)

## Screenshots

| Dashboard | Fan tachometer |
|---|---|
| ![Dashboard](docs/01_dashboard.png) | ![Fan tachometer](docs/02_fan.png) |

| Pen-test · LAN recon | Pen-test · wireless survey |
|---|---|
| ![LAN recon](docs/03_recon.png) | ![Wireless survey](docs/04_wireless.png) |

| Pen-test · kit inventory | Serial console |
|---|---|
| ![Kit inventory](docs/05_kit.png) | ![Serial console](docs/06_serial.png) |

| Tools (stopwatch · timer · notes · keygen) | Mesh radio (Meshtastic / MeshBoost) |
|---|---|
| ![Tools](docs/07_tools.png) | ![Mesh radio](docs/08_mesh.png) |

| VESPER (AI assistant) | |
|---|---|
| ![VESPER](docs/10_vesper_today.png) | |

## Pictures 

| ![](docs/IMG_3489.jpg) | ![](docs/IMG_3490.jpg) |
| ![](docs/IMG_3486.jpg) | ![](docs/IMG_3487.jpg) |
| ![](docs/IMG_3488.jpg) | |

## Bill of materials (BOM)

The parts in this build. **Fill in the Price column with what you paid** — the
links are the exact items used. Quantities and part names are easy to edit.

### Core build

| # | Component | Part / model | Qty | Price | Link |
|---|-----------|--------------|-----|-------|------|
| 1 | Single-board computer | Raspberry Pi 5 | 1 |  | — |
| 2 | microSD card | 32 GB+ A2, Raspberry Pi OS 64-bit | 1 |  | — |
| 3 | Display | Hosyond 5" IPS DSI touchscreen, 800×480 (driver-free) | 1 | $34.99 | [Amazon](https://www.amazon.com/dp/B0CXTFN8K9) |
| 4 | Cooling fan | Noctua NF-A4x10 5V, 40 mm, 3-pin (with tach) | 1 | $15.95 | [Amazon](https://www.amazon.com/dp/B00NEMGCIA) |
| 5 | Keyboard | K808 mini Bluetooth keyboard + touchpad, backlit | 1 | $19.99 | [Amazon](https://www.amazon.com/dp/B0797Q97FK) |
| 6 | Power switch | Nilight 90014E rocker toggle, 12 V 20 A (5-pack) | 1 | $11.99 | [Amazon](https://www.amazon.com/dp/B07QKFD7Z7) |
| 7 | Case | MEIJIA IP67 waterproof hard case, 8.12×6.56×3.56 in, foam insert | 1 | $23.99 | [Amazon](https://www.amazon.com/dp/B07S1K184L) |

### Power — battery → buck → GPIO pins

The Pi is powered through its **5 V GPIO pins**, not the USB-C port.

| # | Component | Part / model | Qty | Price | Link |
|---|-----------|--------------|-----|-------|------|
| 8 | Battery | 12 V cell | 2 |  | — |
| 9 | Buck converter | reg24d (D36V50F5) step-down to 5V, 5.5V continuous (size for a Pi 5, ~5 A) | 1 | $39.95 | [Pololu](https://www.pololu.com/product/4091) |

### USB & cables

| # | Component | Part / model | Qty | Price | Link |
|---|-----------|--------------|-----|-------|------|
| 10 | USB-C PD cable | DbillionDa 90°, 60 W, 3.3 ft | 1 | $9.99 | [Amazon](https://www.amazon.com/dp/B0CCJLS4R5) |
| 11 | USB-C short cable | aceyoon 90°, 0.6 ft (3-pack) | 1 | $8.49 | [Amazon](https://www.amazon.com/dp/B096VYVR17) |
| 12 | USB hub board | xiwai USB-C 1→3 ports PCBA | 1 | $12.99 | [Amazon](https://www.amazon.com/dp/B0F2MK23DW) |
| 13 | USB hub board | xiwai USB-C / 4-pin 1→7 ports PCBA | 1 | $12.99 | [Amazon](https://www.amazon.com/dp/B0F2MM5F53) |

### Fan tach circuit

| # | Component | Part / model | Qty | Price | Link |
|---|-----------|--------------|-----|-------|------|
| 14 | Resistor | 100 kΩ — tach pull-up to 3V3 | 1 |  | — |
| 15 | Jumper wires | female–female Dupont | few |  | — |

### Fasteners & enclosure hardware

| # | Component | Part / model | Qty | Price | Link |
|---|-----------|--------------|-----|-------|------|
| 16 | Screws | M3 | — |  | assorted lengths |
| 17 | Heat-set inserts | M3 | — |  | brass, for 3D prints |
| 18 | Screws | M2.5 | — |  | assorted lengths |
| 19 | Heat-set inserts | M2.5 | — |  | brass, for 3D prints |
| 20 | 3D-printed parts | mounting plates / bezel / internal frame | 1 set |  | fit inside the hard case |

**Plug-in devices (optional, not part of the deck):** the SERIAL tab talks to a
Bus Pirate, M5Stack Cardputer, Arduino/ESP32 or any USB-UART adapter; the MESH
tab talks to a Meshtastic node such as a LILYGO T-Beam (ideally running
[MeshBoost](https://github.com/notthepotato/MeshBoost)); the PTEST
field kit can use a monitor-mode USB Wi-Fi adapter, a USB-Ethernet adapter, a
logic analyzer or an RTL-SDR.

<!-- Add rows as you buy parts; fill in the Price column and a running total. -->

## Install

On the Pi (64-bit Raspberry Pi OS), one command downloads the repo to
`~/Mini-Cyberdeck` and opens the installer menu:

    curl -fsSL https://raw.githubusercontent.com/notthepotato/Mini-Cyberdeck/master/install.sh | bash

Already have a clone? Run `bash install.sh` in it. The menu (arrow keys,
Space to tick, Enter to go):

| Option | What it does |
|---|---|
| **Quick setup** | copies the app to `~/Documents/UI`, installs the GPIO library for the fan readout and the network tools, and makes the Pi boot straight into CYBERDECK |
| **Choose what to install** | tick any of: the app, the GPIO library, the network tools, the full security kit for the PTEST page, booting into CYBERDECK, the **MESH** add-on (T-Beam), the **VESPER** add-on (AI assistant) |
| **Display** | the kiosk's text size and safe margin |
| **Update** | pulls the latest code, updates the app (changed files are backed up in `~/Documents/UI/.backup/`) and VESPER |
| **Status** | what's installed and whether it's up to date |
| **T-Beam** | flash MeshBoost onto a T-Beam (this also repairs one that won't start), or record its startup log to `~/meshboost-boot.log` |
| **Remove** | stop booting into CYBERDECK, stop VESPER, remove the `cyberdeck` command |

It also adds a `cyberdeck` command, so you can start it from any terminal.
Everything is safe to run again; your `cyberdeck.conf` and notes are never
overwritten. No menus needed:

    bash install.sh --quick             # the quick setup
    bash install.sh --all               # quick setup + MESH + VESPER (they still ask their own questions)
    bash install.sh --only app,tools    # pick parts: app deps tools kit boot mesh vesper
    bash install.sh --update            # pull and update
    bash install.sh --status
    bash install.sh --dir ~/deck        # put the app somewhere other than ~/Documents/UI
    bash install.sh --text              # plain questions instead of menus

## Run it

On the Pi this lives in `~/Documents/UI`; a fresh clone works too:

    git clone https://github.com/notthepotato/Mini-Cyberdeck.git
    cd Mini-Cyberdeck
    python3 cyberdeck.py

Open a terminal and run:

    cd ~/Documents/UI
    python3 cyberdeck.py

Other ways to run it:

    python3 cyberdeck.py --sim        # fake fan signal, to preview without hardware
    python3 cyberdeck.py --no-boot    # skip the startup animation and title screen
    python3 cyberdeck.py --help       # all options

To test the hardware (power, fan, network, T-Beam, VESPER, voice) and see what
needs fixing, quit CYBERDECK and run `cyberdeck --check`. Coming back to a deck
that's been off for a while? Start with [First day back](docs/FIRST_DAY.md).

Startup has two stops, and each waits for you to press **Enter**:

1. **Hardware check:** the BIOS-style list of checks ends with
   `PRESS [ENTER] TO BOOT`.
2. **Title screen:** the CYBERDECK logo shows `PRESS [ENTER] TO JACK IN`.

Pressing Enter while either animation is still playing jumps to that stage's
prompt, so you never skip a stage by accident. **Q** at either prompt exits.

Any terminal size works, from a small 40x12 screen up to a full-screen
monitor. The logo, the RPM readout and the timers grow with the window. On
small screens, panels shrink or drop out in order of importance. You can
resize the window while it's running.

## Boot straight into CYBERDECK (no desktop)

The installer's **Quick setup** does this. To do only this part by hand, run
this once in a terminal on the Pi (it needs internet and asks for your password):

    bash ~/Documents/UI/install-autostart.sh

After a reboot, the Pi skips the desktop and opens CYBERDECK across the whole
screen, with no taskbar or window borders.

* **Q** quits to a text prompt. Type `cyberdeck` to start it again,
  `desktop` to open the normal desktop, or `sudo reboot`.
* **Text size:** the installer's **Display** option, or change `FONT_SIZE`
  near the top of `launch-cyberdeck.sh` (default 11; bigger number = bigger
  text, fewer columns).
* **SSH** logins are left alone and get a normal shell.
* **Undo:** `bash ~/Documents/UI/uninstall-autostart.sh` boots to the desktop again.
* **MESH add-on:** step 4 offers to set up the MESH page for a T-Beam
  (the same as running `install-mesh.sh`, see the MESH section).
* **VESPER add-on:** step 5 offers to install VESPER, the Claude-powered
  assistant (the same as running `install-vesper.sh`, see the VESPER section).

### Small screens & text cut off at the edges (e.g. a 5" 800×480 panel)

Some small panels don't show the very outer edge of the picture, so the header
and footer can run off-screen even though the app is drawing them. The kiosk
launcher leaves a 2-cell safe border by default. If text is still cut off at the
edges, increase it:

    CYBERDECK_MARGIN=4 cyberdeck        # bigger safe border, try 3–6

Set it permanently by changing `MARGIN` near the top of `launch-cyberdeck.sh`,
or run it by hand with `python3 cyberdeck.py --margin 3`.

On an **HDMI** display this is usually overscan, which you can instead turn off
in `sudo raspi-config` → Display Options (or `disable_overscan=1` in
`/boot/firmware/config.txt`), then set `CYBERDECK_MARGIN=0`. The 5" **DSI**
panel in this build is driver-free and pixel-exact, so the margin is the fix
there.

How it works: the Pi boots to the text console and logs in automatically.
Your login profile then starts `launch-cyberdeck.sh`, which runs CYBERDECK
inside *cage* (a one-app full-screen kiosk) and *foot* (a terminal), so you
get full colours and fonts without the desktop. If those two programs aren't
installed, it runs on the plain text console instead, with fewer colours.

The Claude desktop app only runs inside the desktop. While you're in
CYBERDECK mode, type `desktop` first if you want Claude to work with your Pi.

## Wiring & power

### Power (through the GPIO pins)

This build runs the Pi from a battery, not the USB-C port:

    2 × 12 V cells  →  buck converter (set to 5 V)  →  Pi 5 V pins (2 or 4) + GND

A rocker switch breaks the battery line, and the 5 V Noctua fan runs off the
same 5 V rail. Feeding 5 V straight into the GPIO header skips the Pi's own
input protection, so set the buck to a clean 5.0–5.1 V **before** connecting it,
and make sure it can supply the Pi's draw (a Pi 5 can pull up to ~5 A).

### Fan tachometer (Noctua, 3-pin)

| Fan wire        | Goes to                        |
|-----------------|--------------------------------|
| Green (tach)    | GPIO2 = physical pin 3         |
| Black (ground)  | any GND, e.g. physical pin 6   |
| Yellow (+5 V)   | the 5 V rail (pin 2 or 4)      |

* The tach line is pulled up to 3V3 — this build uses a **100 kΩ** resistor.
  GPIO2 also has a ~1.8 kΩ pull-up on the Pi itself, so it's held high either
  way, and never sees more than 3.3 V.
* GPIO2 is also the I2C data pin. Keep I2C **off**
  (`sudo raspi-config` → Interface Options → I2C → No), or the pin will be busy.
* Noctua fans give 2 pulses per revolution (the default `--ppr 2`).
* If the RPM reads high or jumps around, add `--debounce 100`.

## Pages

| Key | Page  | What's on it |
|-----|-------|--------------|
| 1   | DASH  | CPU cores, memory/disk, system info, fan, temperature, network, top processes |
| 2   | FAN   | Big RPM readout, spinning rotor, min/avg/max, pulse count, speed gauge, RPM history graph |
| 3   | NET   | Interfaces and IPs, Wi-Fi signal, RX/TX graphs, **D** = gateway/uplink/DNS diagnostics |
| 4   | PROC  | Full process table, **S** switches between CPU and memory sort |
| 5   | TOOLS | Stopwatch with laps, countdown timer, notes (saved to `deck_notes.txt`), password/PIN/UUID generator |
| 6   | TERM  | Run shell commands with **!**, plus an event log of alerts and actions |
| 7   | PTEST | Recon & reference console for your own systems (see below) |
| 8   | SERIAL| Serial terminal for USB devices like a Bus Pirate or Cardputer (see below) |
| 9   | MESH  | Meshtastic node dashboard: chat, nodes with link margin, MeshBoost controls (see below) |
| 0   | VESPER| Chat with VESPER, the deck's Claude-powered assistant, and see its status (see below) |

Global keys: **Tab** or the arrows switch pages, **M** starts the matrix screensaver,
**P** opens the power menu (reboot/shutdown), **?** shows help, **Q** quits.
You can also click or tap the page tabs.

## PTEST — recon & reference (page 7)

A reconnaissance and reference console for **your own** systems. It runs standard
tools you already have installed and inventories them; it contains no attack or
exploit code, and network scans only touch the private subnet this device is on.
Switch sections with **[** and **]**; press **S** to scan/refresh the active one.

* **RECON** — **S** discovers live hosts on your own subnet (uses `nmap` or
  `arp-scan` if installed, otherwise a built-in ping sweep). **F** also scans
  common TCP ports on each host found. Shows IP, MAC, vendor and open ports.
* **WIRELESS** — **S** lists nearby Wi-Fi access points (SSID, signal, channel,
  security) via `nmcli`, and nearby Bluetooth devices via `bluetoothctl`.
  Read-only; it just observes.
* **KIT** — checks which common recon/audit/serial tools are installed, with an
  `apt install` hint for the missing ones. A quick "is my kit ready" view.
  Press **I** to install every missing tool at once; it asks you to press **I**
  again to confirm, then streams apt's output live in the panel.
* **REF** — pentest methodology phases and a physical field-kit packing list.

Scanning tools aren't required — install what you want. The **I** key in the KIT
section installs all the missing ones for you, or run it yourself, e.g.
`sudo apt install nmap arp-scan network-manager bluez`. The RECON ping-sweep
fallback works with no extra tools.

The in-app installer needs passwordless `sudo` (the default for the first user
on Raspberry Pi OS). If it isn't set up, the panel prints the exact
`sudo apt install …` line to paste into a terminal instead.

## SERIAL — USB serial console (page 8)

A dependency-free terminal for talking to a Bus Pirate, M5Stack Cardputer,
Arduino, ESP32, FTDI cable — anything that shows up as USB serial. It auto-lists
`/dev/ttyUSB*`, `/dev/ttyACM*` and the Pi's own UART, and defaults to **115200 8N1**
(the Bus Pirate default; change with `--baud`).

| Key | Does |
|-----|------|
| **[** / **]** | select a port |
| **O** | open (connect to) the selected port |
| **D** | disconnect |
| **Enter** | type a line and send it to the device (Enter sends, Esc leaves) |
| **B** | cycle baud rate (reconnects live) |
| **E** | cycle line ending sent with each line (CRLF / CR / LF / none) |
| **X** | toggle hex / ASCII view of incoming bytes |
| **W** | wipe the scrollback · **R** rescan ports · **↑↓/PgUp/PgDn** scroll |

If a port says *permission denied*, add yourself to the serial group once:
`sudo usermod -aG dialout $USER`, then log out and back in.

## MESH — Meshtastic node dashboard (page 9)

Plug a Meshtastic node into the deck by USB, and the deck becomes its screen and
keyboard. It's built for a LILYGO T-Beam running
[MeshBoost](https://github.com/notthepotato/MeshBoost), but any Meshtastic node
works. It speaks the Meshtastic API directly (`meshlink.py`, standard library
only), so there's nothing to pip install.

* **MESSAGES** — the primary channel, plus DMs. Your messages show a receipt:
  **✓** a neighbor relayed it, **✓✓** the other node confirmed it, **✗** it
  failed. With MeshBoost, a failed DM that's held in the outbox flips to **✓✓**
  when it's delivered later. With MeshBoost 1.1+, messages you type in the
  Meshtastic phone app show up here too, marked **ME·PHONE**. The chat
  is kept across restarts in
  `UI/mesh_history.jsonl` (the last 300 messages; **W** wipes it), and DMs to you
  also show up in the deck's log.
* **NODES** — everyone the node has heard, direct neighbors first. Each one shows
  its hop count and age, and direct neighbors get their **link margin**: how
  many dB of fade the link can take before packets stop decoding, measured
  against the real decode floor of your modem preset. The bottom line shows the
  selected node's full name, ID and battery.
* **RADIO** — node name and ID, region, preset, hop limit and firmware. With
  MeshBoost 1.1+ it also shows which other apps are connected (for example the
  Meshtastic app on your phone over Bluetooth).
* **MESHBOOST** — live link margin with its average and worst value, battery
  level and estimated time left, and the battery saver, DM outbox and hop
  stretch switches. With MeshBoost 1.3+ and a tall enough screen it also lists
  who each held DM is for, how long it has waited and where it's up to. On stock firmware this box says so and the rest still works.

| Key | Does |
|-----|------|
| **[** / **]**, **O** | pick the node's port and open it (**R** rescans) |
| **Enter** | write a message (Enter sends, Esc leaves) |
| **↑↓** | select a node · **T** DM the selected node / back to the channel |
| **S** · **X** · **J** | MeshBoost: battery saver · DM outbox · hop stretch on/off |
| **C** | clear MeshBoost's outbox |
| **D** | disconnect · **Y** resync · **W** wipe the chat · **PgUp/PgDn** scroll |

**Set it up in one go:** `bash UI/install-mesh.sh` (it's also offered at the end
of `install-autostart.sh`). It checks serial permissions, finds the T-Beam, can
make the MESH page connect on its own, and can flash the latest
[MeshBoost](https://github.com/notthepotato/MeshBoost/releases/tag/firmware-latest)
build onto the T-Beam with esptool. Re-run it any time.

Before flashing it asks the T-Beam which firmware it runs and reads its
partition table. MeshBoost is built on Meshtastic 2.8, which stores settings in a
new format, so it only keeps the settings (channels, region, name) on a node
that already runs 2.8 or MeshBoost. A node on Meshtastic 2.7 or older, one laid
out for other firmware (LilyGO's factory firmware, TinyUF2, SoftRF), or one that
doesn't answer gets a full install (erase + flash); updating those in place
leaves a node that restarts over and over. After a full install, set the region
again in the Meshtastic app. After flashing it watches the T-Beam start and tells
you whether MeshBoost came up, crashed, or never started.

    bash UI/install-mesh.sh --flash     # just flash (also repairs a T-Beam that won't start)
    bash UI/install-mesh.sh --log       # record its startup log to ~/meshboost-boot.log

Both are also under **T-Beam** in the installer menu.

Auto-connect is `--mesh auto`: the deck connects whenever a T-Beam is plugged in,
and reconnects after you unplug and replug it (**D** stops that until you press
**O**). The installer saves `CYBERDECK_MESH=auto` in `UI/cyberdeck.conf`, which
the launcher reads. You can also name a port (`--mesh /dev/ttyACM0`), or a node's
Wi-Fi address (`--mesh 192.168.1.50`, Meshtastic's TCP API on port 4403). A T-Beam v1.x
appears as a CP210x or CH9102 USB adapter (`/dev/ttyACM0` or `/dev/ttyUSB0`).
The Supreme appears as Espressif USB JTAG. Don't have the same port open on the
SERIAL page at the same time.

## VESPER — AI assistant (page 0)

[VESPER](https://github.com/notthepotato/Vesper) is my own assistant:
questions, web search, weather, exact math, world time, Wikipedia, my Klipper
printers (status, pause/resume, and cancel after a spoken "yes"), reminders, the
deck's own health, and notes it remembers. It runs on the deck as a service, and my iPhone can talk to the same
brain from anywhere with a Siri Shortcut over Tailscale. Everyday questions are
answered on the deck by a local model (an abliterated Qwen3.5 in Ollama), so
they're free and work offline; only questions that need the web or real smarts
go to Claude on a Pro plan (no API key). This page is its chat screen. It talks to VESPER's
HTTP API (`vesperlink.py`, standard library only) on a background thread, so
the deck never freezes while it thinks.

* **VESPER** box — online/offline, the service state, the brain mode and
  whether the local model is up, how many answers came from the local model,
  from plain code ("instant") and from Claude, the last reply's time (and its
  estimated cost when Claude answered; on Pro that only counts toward your usage
  limits), saved notes, and what it can do (tools, printers).
* **COMMS** — the conversation. Under each reply: who answered (instant,
  on-device or claude) and, for Claude, why it was sent there. Follow-ups within
  10 minutes keep context. Start a message with "ask Claude" to send it straight
  to Claude.
* **Alerts** — timers and reminders you set ("set a 10 minute timer", "remind me in 20
  minutes to check the print"; press **Z** when one pops up to snooze it)
  and printers finishing, failing or being cancelled show up in COMMS marked
  **!!**, go to the log, and make the deck beep until you press a key, on any
  page (VESPER 0.3+). The installer can also send them to your phone with the
  free ntfy app.
* **Calendar** — VESPER (0.5+) keeps a calendar and can read the one on your
  phone. The box shows the next event, and a heads-up pops up 15 minutes before.
* **Voice** — with a USB microphone and a speaker, press **V** on any page and
  talk; it answers out loud, and what was said shows in COMMS. "Hey Vesper"
  works too if you turn it on. No audio leaves the deck. Set it up with
  `bash ~/Vesper/voice.sh` (VESPER 0.6+; the installer offers it).
* **Mesh** — with a T-Beam connected on the MESH page, VESPER (0.4+) can read
  the mesh chat ("any new mesh messages?", "who's on the mesh?") and send for
  you ("tell Dave on the mesh I'm on my way"). It repeats the message and the
  recipient first and only sends after you say yes. From your iPhone too.

| Key | Does |
|-----|------|
| **Enter** | ask something (Enter sends, Esc leaves) |
| **N** | start a new conversation (its saved notes stay) |
| **W** | wipe the screen · **PgUp/PgDn** scroll |
| **V** | talk (from any page); again to cancel or interrupt |
| **R** | re-check: picks up a fresh install or a new login |

**Set it up in one go:** `bash UI/install-vesper.sh` (it's also step 5 of
`install-autostart.sh`). It downloads VESPER to `~/Vesper`, installs it,
walks you through the Claude login (a link you can finish on your phone),
offers to set up the local model (Ollama plus a 4B model on an 8 GB Pi, 2B on
4 GB; a few GB to download once), asks whether your iPhone should reach it too
and whether alerts should reach your phone (ntfy),
starts the `vesper` service and points this page at it. Re-run it any time to update VESPER. VESPER needs a
64-bit OS (64-bit Raspberry Pi OS on the Pi 5).

The page finds VESPER in `~/Vesper` on its own. `--vesper /path` (or
`CYBERDECK_VESPER` in `UI/cyberdeck.conf`, which the installer writes) points
it somewhere else; `--vesper http://host:8765` plus `CYBERDECK_VESPER_TOKEN`
uses a VESPER running on another machine.

A red alert bar flashes if the fan stalls (no pulses for 3 seconds),
the CPU passes 80°C, or the Pi reports under-voltage.

## Useful options

    --max-rpm 5000     fix the gauge's full scale (default: auto)
    --debounce 100     filter electrical noise if RPM reads too high
    --saver 10         matrix screensaver after 10 idle minutes
    --pin 18           tach on a different GPIO
    --baud 115200      default baud for the SERIAL tab
    --mesh auto        connect the MESH tab to a T-Beam whenever it's plugged in
                       (or a port like /dev/ttyACM0, or a node's Wi-Fi IP)
    --vesper DIR|URL   where VESPER is (default: ~/Vesper)
    --margin 3         inset the UI by N cells (for displays that crop the edge)
    --no-mouse         keep normal text selection in the terminal

## Troubleshooting

* **FAN page says OFFLINE / GPIO busy**: I2C is probably on (see above).
* **No module named lgpio**: `sudo apt install python3-lgpio`
* **RPM jumps around or reads double**: try `--debounce 100`.
* **Boxes look like question marks**: your terminal font lacks the
  block characters. The default Raspberry Pi OS terminal is fine.
* **Text cut off at the edges**: the panel isn't showing the outer edge — raise
  `CYBERDECK_MARGIN` (see "Small screens" above).
* **Power menu (P) does nothing**: it needs permission to reboot/shut down.
  It tries `systemctl` then `sudo`; if both are blocked it shows the error in
  the menu. Run `sudo systemctl reboot` from the TERM tab to confirm it works,
  or enable passwordless sudo for the first user.
* **MESH stays on SYNCING**: another program (the SERIAL tab, the Meshtastic
  CLI, a web client) has the node's port open. Close it, then press **D** and
  **O**. If the port says *permission denied*, run the same `dialout` fix as
  SERIAL.
* **The phone app and the deck each miss messages**: on stock Meshtastic and
  MeshBoost 1.0, every message goes to whichever app reads it first. Update the
  T-Beam to MeshBoost 1.1 or newer and both get everything.
* **T-Beam screen shows static and the deck can't find it**: the firmware
  isn't starting (static is the display's memory before anything has drawn on
  it). This is what a Meshtastic 2.7 node does after a settings-keeping update
  to MeshBoost. Run `bash UI/install-mesh.sh --flash` and let it do the full
  install. If
  it says it can't talk to the board, hold **BOOT**, press and release **RST**,
  let go of **BOOT**, and it carries on. If MeshBoost still won't start,
  `bash UI/install-mesh.sh --log` saves what the board printed to
  `~/meshboost-boot.log`.
* **"Install all" in KIT sits on "working"**: apt can be slow or waiting on the
  package lock; press **I** again to cancel. It also gives up after 30 minutes.
* **VESPER says OFFLINE**: `systemctl status vesper`, then
  `journalctl -u vesper -n 30`. "isn't running" means the service is stopped
  (`sudo systemctl start vesper`). If replies say the Claude login isn't
  working, run `bash ~/Vesper/login.sh`, then press **R** on the page.

## Development

The tests drive `meshlink.py` against a fake MeshBoost node built from the
official Meshtastic protobufs, and run `cyberdeck.py` in a pseudo-terminal
through every page at 80×24 and 132×40. GitHub Actions runs them, plus
ShellCheck on the scripts, on every push.

    pip install meshtastic pyte
    python -m unittest discover -s tests -v

`demo/` is the browser version. It runs `cyberdeck.py` and VESPER unchanged in
[Pyodide](https://pyodide.org) (Python for the browser, MPL-2.0) and swaps in
made-up hardware (`deck_web.py`). To rebuild it, with VESPER cloned next to this folder:

    npm pack pyodide@0.28.3 && tar xzf pyodide-0.28.3.tgz
    pip download --no-deps tzdata
    python3 demo/build.py --vesper ../Vesper --pyodide package --tzdata tzdata-*.whl --out site

## License

MIT, see [LICENSE](LICENSE).
