# First day back with the deck

A lot changed while the deck was switched off, and it was all tested on pretend hardware. This gets the real one up to date and finds whatever pretend hardware couldn't. Allow about half an hour; most of it is downloads.

## 1. Update

On the deck, press **Q** to leave CYBERDECK, then:

```bash
bash ~/Mini-Cyberdeck/install.sh --update
```

If it says there's no such file, your copy is somewhere else or older than the installer. This downloads it first, then does the same:

```bash
curl -fsSL https://raw.githubusercontent.com/notthepotato/Mini-Cyberdeck/master/install.sh | bash -s -- --update
```

This updates the app, and VESPER if it's installed. At the end it says what it updated. If it says "couldn't pull", check the internet connection and run it again. If the VESPER part fails, it goes back to the version that worked; just run it again. No VESPER yet? `bash ~/Mini-Cyberdeck/install.sh --only vesper` sets it up.

## 2. Let the deck test itself

Plug in the T-Beam first, and leave CYBERDECK closed so the fan and the T-Beam are free to test.

```bash
cyberdeck --check
```

If it says "command not found", log out and back in once, or run `bash ~/Documents/UI/launch-cyberdeck.sh --check`.

It tries the power, fan, network, T-Beam, VESPER, the local model, printers and voice, and prints what to do about anything that's wrong:

```
Mesh radio
   OK   T-Beam         TB1, firmware 2.8.4, 2 other node(s) known
   OK   MeshBoost      version 1.7.0, battery 87%

VESPER
   OK   VESPER         running, auto mode
  FIX   VESPER's clock it says 9:12 AM, this deck says 12:12 PM
                       -> put your time zone in ~/Vesper/.env (VESPER_TIMEZONE=, now America/Los_Angeles), ...
```

It sends nothing on the mesh, asks Claude nothing and changes no settings. The output has no passwords in it, but it does show your network's name and address.

## 3. Settings worth a look

In `~/Vesper/.env` (then `sudo systemctl restart vesper`):

| Setting | Why |
|---|---|
| `VESPER_TIMEZONE` | Older installs start on Los Angeles time. If that isn't you, every reminder is off by hours. |
| `VESPER_HOME_LAT`, `_LON`, `_LABEL` | Where "what's the weather" and "good morning" look. Starts as Las Vegas. |
| `VESPER_CALENDARS` | Your phone's calendar, if you want it. [Where to find the link](https://github.com/notthepotato/Vesper#calendar) |

## 4. Voice, if you have a USB microphone and speaker

```bash
bash ~/Vesper/voice.sh
```

It downloads about 200 MB, says something, and repeats back what it hears. Afterwards **V** starts listening on any page.

## 5. Try these

Start CYBERDECK again (`cyberdeck`) and press **0** for the VESPER page. The mesh ones need it open, with the T-Beam plugged in.

![The VESPER page with a timer running](10_vesper_today.png)

| Say or type | What should happen |
|---|---|
| "good morning" | the date, weather, today's calendar and reminders |
| "set a one minute timer" | it counts down on the VESPER page, then pops up; **Z** snoozes it |
| "remind me every weekday at 8 to take my vitamins" | it says when the next one is |
| "add dentist to my calendar Friday at 3" | it repeats the day and time |
| "any new mesh messages?" | it reads them out |
| "tell everyone on the mesh testing" | it reads it back and sends only after your "yes" |

With MeshBoost 1.3 or newer on the T-Beam, the MESH page (**9**) also lists who each held message is for. `bash ~/Mini-Cyberdeck/UI/install-mesh.sh --flash` puts the newest one on it. **Before you say yes to a "full install", save your channels' link from the Meshtastic app:** it erases the T-Beam's channels, settings and keys. Never turn the T-Beam on without its antenna.

![The MESH page with a held message](11_mesh_outbox.png)

## 6. What to watch for

These could only be guessed at without the hardware:

- **Your voice.** All the tuning was done on computer-made voices. If it mishears the same thing twice, the VESPER page shows what it heard; those exact words are what's needed to fix it.
- **"Hey Vesper" going off by itself.** `VESPER_WAKE_WORD=off` in `.env` leaves just the V key.
- **Memory**, with the local model and voice both on. `cyberdeck --check` shows what's free and how fast the model answers.
- **The fan reading**, if it looks impossibly high: start with `cyberdeck --debounce 100`.

## 7. Your PC, if you want VESPER to work it

Run `bash ~/Vesper/pc.sh` on the deck (if it asks to let other devices on your network connect, say yes, or the PC can't reach it), open [VesperPC.exe](https://github.com/notthepotato/Vesper/releases/latest/download/VesperPC.exe) on your PC, paste the code into it and press **Pair**. Then try "how's my PC doing?", "open Discord" and "lock my PC". Commands stay off until you tick **Allow commands** in the app, and VESPER shows you each one first. [What it can do and what keeps it safe](https://github.com/notthepotato/Vesper#your-pc)

## 8. The room sensor, if your Human Detector is on your Wi-Fi

Update the detector, put it on your home Wi-Fi, then run `bash ~/Vesper/room.sh` on the deck. If it asks for a password, it's on the detector's screen: tap the gear, **Wi-Fi**, **Open on your phone**. Ask "is anyone in my room?", and VESPER repeats alerts you missed when you come back. [How it works](https://github.com/notthepotato/Vesper#room-sensor)

## 9. Make a backup

Once it's set up the way you like, run `bash ~/Vesper/backup.sh` and copy the file it makes off the deck. It holds VESPER's notes, reminders, lists, calendar and settings, passwords included, and puts them back on a new SD card.

If something breaks, copy the output of `cyberdeck --check` and `journalctl -u vesper -n 50` before restarting anything.
