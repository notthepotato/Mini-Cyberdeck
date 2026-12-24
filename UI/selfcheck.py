#!/usr/bin/env python3
"""cyberdeck --check: tries every part of the deck on the real hardware and says what to do about what's wrong.

It only looks and listens. Nothing is transmitted on the mesh, no setting changes, and Claude isn't asked anything.
Quit CYBERDECK first, so the fan wire and the T-Beam are free to test.
"""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cyberdeck as cd  # noqa: E402

try:
    import meshlink
except ImportError:
    meshlink = None
try:
    import vesperlink
except ImportError:
    vesperlink = None

FAN_S = 4.0
MESH_S = 20.0
MODEL_S = 180.0
COLORS = {"ok": "32", "look": "33", "fix": "31;1", "off": "2"}
WORDS = {"ok": " OK ", "look": "LOOK", "fix": "FIX ", "off": " -- "}


class Report:
    def __init__(self, out=sys.stdout):
        self.out = out
        self.rows = []
        self.color = out.isatty()

    def head(self, title):
        print(f"\n{title}", file=self.out)

    def busy(self, text):
        if self.color:
            print(f"  ....  {text}", end="\r", file=self.out, flush=True)

    def add(self, level, what, detail="", fix=""):
        self.rows.append((level, what))
        tag = WORDS[level]
        if self.color:
            tag = f"\033[{COLORS[level]}m{tag}\033[0m"
            print("\033[K", end="", file=self.out)
        print(f"  {tag}  {what:<14} {detail}", file=self.out, flush=True)
        if fix:
            print(f"        {'':<14} -> {fix}", file=self.out, flush=True)

    def end(self):
        n = {k: sum(1 for lv, _ in self.rows if lv == k) for k in WORDS}
        fix = ", ".join(w for lv, w in self.rows if lv == "fix")
        look = ", ".join(w for lv, w in self.rows if lv == "look")
        print(f"\n{n['ok']} fine, {n['look']} to look at, {n['fix']} to fix, {n['off']} not set up.", file=self.out)
        if fix:
            print(f"Fix: {fix}", file=self.out)
        if look:
            print(f"Look at: {look}", file=self.out)
        return 1 if n["fix"] else 0


def deck_running():
    """Is CYBERDECK open? It holds the fan wire and the T-Beam."""
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                args = f.read().split(b"\0")
        except OSError:
            continue
        if int(pid) != os.getpid() and b"python" in os.path.basename(args[0]) and any(a.endswith(b"cyberdeck.py") for a in args[1:3]):
            return True
    return False


# ---- the parts -------------------------------------------------------------------------------

def check_deck(r):
    s = cd.SysMon()
    r.add("ok", "Computer", f"{s.model}, {s.os_name}, {s.arch}")
    gb = s.mem.get("MemTotal", 0) / 1048576
    free = s.mem.get("MemAvailable", 0) / 1048576
    r.add("ok" if free > 0.4 else "look", "Memory", f"{free:.1f} of {gb:.1f} GB free",
          "" if free > 0.4 else "nearly full: a smaller local model helps (bash ~/Vesper/local.sh 0.8B)")
    if s.disk:
        left = s.disk.free / 1e9
        r.add("ok" if left > 3 else "fix" if left < 0.5 else "look", "Storage", f"{left:.0f} GB free",
              "" if left > 3 else "make some room on the SD card")
    if s.temp is None:
        r.add("off", "Temperature", "no sensor found")
    else:
        r.add("ok" if s.temp < 70 else "look" if s.temp < 80 else "fix", "Temperature", f"{s.temp:.0f}°C",
              "" if s.temp < 70 else "hot: check that the fan is spinning and nothing blocks the air")
    if s.throttled is None:
        r.add("off", "Power", "can't tell on this computer (no vcgencmd)")
    elif s.throttled & 0xF:
        r.add("fix", "Power", ", ".join(n for b, n in cd.THROTTLE_NOW if s.throttled & (1 << b)),
              "use the 27 W Pi 5 supply or a battery board that gives 5 V at 5 A, and a short thick cable")
    elif s.throttled:
        r.add("look", "Power", "fine now, but since it started: " + ", ".join(n for b, n in cd.THROTTLE_PAST if s.throttled & (1 << b)),
              "if this comes back, try a stronger supply or a shorter cable")
    else:
        r.add("ok", "Power", "steady since it started")
    return s


def check_fan(r, pin, ppr, running, seconds=FAN_S):
    if running:
        return r.add("off", "Fan speed", "skipped, CYBERDECK is using it", "quit CYBERDECK (Q) and run this again")
    r.busy("counting fan pulses")
    t = cd.Tach(pin, ppr)
    try:
        if not t.online:
            return r.add("fix", "Fan speed", f"can't read GPIO{pin}: {cd.clip(t.error or '', 90)}",
                         "bash ~/Mini-Cyberdeck/install.sh --only deps")
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            t.update()
            time.sleep(0.1)
        if t.total_pulses < 3:
            r.add("fix", "Fan speed", f"no pulses on GPIO{pin}",
                  f"is it spinning? The fan's tach wire goes to GPIO{pin}, and fan and Pi must share a ground")
        elif t.rpm > 10000:
            r.add("look", "Fan speed", f"{t.rpm:.0f} RPM is too high to be true", "start with: cyberdeck --debounce 100")
        else:
            r.add("ok", "Fan speed", f"{t.rpm:.0f} RPM on GPIO{pin}")
    finally:
        t.close()


def check_network(r, s):
    if not s.ips:
        return r.add("fix", "Network", "no address", "connect to Wi-Fi: sudo nmtui")
    r.add("ok", "Network", ", ".join(f"{n} {ip}" for n, ip in s.ips.items()) + (f" on {s.ssid}" if s.ssid else ""))
    if s.wifi and s.wifi[1] < -75:
        r.add("look", "Wi-Fi signal", f"{s.wifi[1]:.0f} dBm is weak", "move closer to the router")
    r.busy("checking the internet")
    try:
        t0 = time.monotonic()
        socket.create_connection(("github.com", 443), timeout=6).close()
        r.add("ok", "Internet", f"reached github.com in {(time.monotonic() - t0) * 1000:.0f} ms")
    except OSError as e:
        r.add("look", "Internet", f"can't reach github.com ({e})", "timers, reminders and the mesh still work without it")


def in_group(name):
    import grp
    try:
        return grp.getgrnam(name).gr_gid in os.getgroups() or os.geteuid() == 0
    except KeyError:
        return True


def check_mesh(r, target, running, seconds=MESH_S):
    if meshlink is None:
        return r.add("fix", "T-Beam", "meshlink.py is missing", "bash ~/Mini-Cyberdeck/install.sh --only app")
    ports = cd.list_serial_ports()
    if target in ("", "auto"):
        found = meshlink.find_node_port(ports)
        if not found:
            if target == "auto" or ports:
                return r.add("fix" if target == "auto" else "off", "T-Beam", "not found on USB" + (f" (I see {', '.join(ports)})" if ports else ""),
                             "plug it in with a data cable (some USB cables only charge) and turn it on")
            return r.add("off", "T-Beam", "none plugged in")
        target = found
    if running:
        return r.add("off", "T-Beam", f"{target} is there; not tested, CYBERDECK is using it", "quit CYBERDECK (Q) and run this again")
    r.busy(f"talking to the T-Beam on {target}")
    m = meshlink.MeshLink()
    try:
        if not m.connect(target):
            return r.add("fix", "T-Beam", m.error or "couldn't connect",
                         "" if in_group("dialout") else "sudo usermod -aG dialout $USER, then log out and back in")
        end = time.monotonic() + seconds
        while time.monotonic() < end and not (m.synced and m.meshboost_view()):
            if m.synced and time.monotonic() > end - seconds + 8:
                break                       # stock firmware never answers the MeshBoost question
            m.poll(2.0)
            time.sleep(0.1)
        if not m.synced:
            return r.add("fix", "T-Beam", f"{target} opens but doesn't answer",
                         "press its reset button; if that doesn't help: bash ~/Mini-Cyberdeck/UI/install-mesh.sh --log")
        r.add("ok", "T-Beam", f"{m.name(m.my_num) if m.my_num not in m.nodes else m.nodes[m.my_num].label}, firmware {m.fw or '?'}, "
                              f"{len(m.sorted_nodes())} other node(s) known")
        mb = m.meshboost_view()
        if mb:
            r.add("ok", "MeshBoost", f"version {mb['version']}" + (f", battery {mb['battery']}%" if mb["has_battery"] else ", no battery"))
        else:
            r.add("off", "MeshBoost", "this T-Beam has the standard firmware")
        if not m.region:
            r.add("fix", "Radio region", "not set, so it can't transmit", "set your region in the Meshtastic app")
    finally:
        m.disconnect(quiet=True)


def get(url, token="", body=None, timeout=10):
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace") or "{}")


def check_vesper(r, target):
    if vesperlink is None:
        return r.add("fix", "VESPER", "vesperlink.py is missing", "bash ~/Mini-Cyberdeck/install.sh --only app")
    v = vesperlink.VesperLink(None, target)
    if not v.configured:
        return r.add("off" if "isn't installed" in v.why else "fix", "VESPER", v.why, "bash ~/Mini-Cyberdeck/install.sh --only vesper")
    try:
        st = get(v.url + "/status", v.token)
    except (urllib.error.URLError, OSError, ValueError) as e:
        why = v._explain(e)
        return r.add("fix", "VESPER", why.split(". ")[0], "" if ". " not in why else "see why it stopped: journalctl -u vesper -n 30")
    r.add("ok", "VESPER", f"running, {st.get('brain_mode', '?')} mode")
    try:
        a = get(v.url + "/ask", v.token, {"text": "what time is it"}, 60)
    except (urllib.error.URLError, OSError, ValueError) as e:
        return r.add("fix", "Answers", v._explain(e), "journalctl -u vesper -n 30")
    env = vesperlink.read_env(os.path.join(v.dir, ".env")) if v.dir else {}
    here = time.strftime("%-I:%M %p")
    said = re.search(r"\d{1,2}:\d\d [AP]M", str(a.get("reply")))
    if a.get("brain") != "instant" or not said:
        r.add("look", "Answers", f"it said: {cd.clip(str(a.get('reply')), 80)}")
    elif minutes_apart(said.group(0), here) > 2:
        r.add("fix", "VESPER's clock", f"it says {said.group(0)}, this deck says {here}",
              f"put your time zone in {v.dir or 'its'}/.env (VESPER_TIMEZONE=, now {vesperlink.env_get(env, 'TIMEZONE', '?')}), "
              "then: sudo systemctl restart vesper")
    else:
        r.add("ok", "Answers", f"\"{a['reply']}\"")
    if v.dir:
        check_brains(r, env, st)
        check_printers(r, env)
        label = vesperlink.env_get(env, "HOME_LABEL")
        r.add("ok" if label else "off", "Home", f"weather is for {label}" if label else "no home location, so no local weather",
              f"not you? Change VESPER_HOME_LAT, _LON and _LABEL in {v.dir}/.env" if label else "")
    push = (st.get("alerts") or {})
    r.add("off" if not push.get("push") else "look" if push.get("push_error") else "ok", "Phone alerts",
          "not set up" if not push.get("push") else push.get("push_error") or "on")
    pc = st.get("pc")
    if pc:
        if pc.get("online"):
            r.add("ok", "Your PC", f"{pc.get('name') or 'connected'}, commands {'allowed' if pc.get('commands') else 'off'}"
                  + (", paused" if pc.get("paused") else ""))
        else:
            r.add("off", "Your PC", "paired, but it's off, asleep or VESPER PC isn't running")
    room = st.get("room")
    if room:
        if room.get("online"):
            r.add("ok", "Room sensor", "someone's there" if room.get("present") else "nobody there")
        else:
            r.add("fix", "Room sensor", room.get("error") or "no answer yet", "bash ~/Vesper/room.sh")
    for name, why in ((st.get("calendar") or {}).get("linked") or {}).items():
        r.add("ok" if why == "ok" else "look", "Calendar", f"{name}: {'linked' if why == 'ok' else why}")
    check_voice(r, st, v)


def minutes_apart(a, b):
    x, y = (time.strptime(t, "%I:%M %p") for t in (a, b))
    d = abs((x.tm_hour - y.tm_hour) * 60 + x.tm_min - y.tm_min)
    return min(d, 1440 - d)


def check_brains(r, env, st, seconds=MODEL_S):
    r.add("ok" if env.get("CLAUDE_CODE_OAUTH_TOKEN") else "look", "Claude login",
          "saved (not tried, to save your plan)" if env.get("CLAUDE_CODE_OAUTH_TOKEN") else "not logged in, so only on-device answers",
          "" if env.get("CLAUDE_CODE_OAUTH_TOKEN") else "bash ~/Vesper/login.sh")
    model = st.get("local_model")
    if not model:
        return r.add("off", "Local model", "not set up, everyday questions go to Claude", "bash ~/Vesper/local.sh")
    if not st.get("local_up"):
        return r.add("fix", "Local model", st.get("local_error") or "Ollama isn't answering", "sudo systemctl restart ollama")
    r.busy(f"asking {model} something (can take a minute)")
    url = vesperlink.env_get(env, "OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
    try:
        # the same context size VESPER uses: another one would make Ollama load the model twice
        ctx = int(vesperlink.env_get(env, "LOCAL_CTX", "6144"))
        a = get(url + "/api/chat", body={"model": model, "stream": False, "think": False, "keep_alive": "24h",
                                         "messages": [{"role": "user", "content": "Count from one to ten in words."}],
                                         "options": {"num_ctx": ctx, "num_predict": 40}}, timeout=seconds)
        speed = a["eval_count"] / (a["eval_duration"] / 1e9)
    except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError, ZeroDivisionError) as e:
        return r.add("fix", "Local model", f"{model} didn't answer ({type(e).__name__})", "journalctl -u ollama -n 30")
    r.add("ok" if speed >= 3 else "look", "Local model", f"{model}, {speed:.1f} tokens a second",
          "" if speed >= 3 else "slow: a smaller one is quicker (bash ~/Vesper/local.sh 2B, or 0.8B)")


def check_printers(r, env):
    for item in vesperlink.env_get(env, "PRINTERS").split(","):
        name, _, url = item.strip().partition("=")
        if not url:
            continue
        r.busy(f"looking for {name}")
        u = urllib.parse.urlsplit(url)
        try:
            socket.create_connection((u.hostname, u.port or 80), timeout=4).close()
            r.add("ok", "Printer", f"{name} answers")
        except (OSError, ValueError):
            r.add("off", "Printer", f"{name} is off, or not at {u.hostname}")


def check_voice(r, st, v):
    voice = st.get("voice")
    cards = {t: re.findall(r"^card \d+: \S+ \[(.*?)\]", cd.run_cmd([t, "-l"]) or "", re.M) for t in ("arecord", "aplay")}
    if not voice:
        found = f"microphone: {cards['arecord'][0]}" if cards["arecord"] else "no microphone plugged in"
        return r.add("off", "Voice", f"not set up ({found})", "bash ~/Vesper/voice.sh" if cards["arecord"] else "")
    if not cards["arecord"] or not cards["aplay"]:
        return r.add("fix", "Voice", "no " + ("microphone" if not cards["arecord"] else "speaker") + " found", "plug in a USB speakerphone, or a USB microphone and a speaker")
    if voice.get("error"):
        return r.add("fix", "Voice", voice["error"], "bash ~/Vesper/voice.sh")
    if voice.get("state") == "starting":
        return r.add("look", "Voice", "still loading", "give it a minute and run this again")
    r.add("ok", "Voice", f"ready with {cards['arecord'][0]}" + (f", listening for \"{voice['wake']}\"" if voice.get("wake") else ", press V to talk"))


def main(argv=None, out=sys.stdout):
    import argparse
    p = argparse.ArgumentParser(prog="cyberdeck --check", description="Try every part of the deck and say what needs fixing.")
    p.add_argument("--pin", type=int, default=2)
    p.add_argument("--ppr", type=int, default=2)
    p.add_argument("--mesh", default=os.environ.get("CYBERDECK_MESH", ""))
    p.add_argument("--vesper", default=os.environ.get("CYBERDECK_VESPER", ""))
    a = p.parse_args(argv)
    r = Report(out)
    print("CYBERDECK self-test", file=out)
    running = deck_running()
    state = {}

    def deck():
        state["s"] = check_deck(r)

    for title, job in (("The deck", deck), ("", lambda: check_fan(r, a.pin, a.ppr, running)),
                       ("Network", lambda: check_network(r, state["s"])),
                       ("Mesh radio", lambda: check_mesh(r, a.mesh, running)),
                       ("VESPER", lambda: check_vesper(r, a.vesper))):
        if title:
            r.head(title)
        try:
            job()
        except Exception as e:  # noqa: BLE001 - one broken part mustn't hide the rest
            r.add("fix", title or "Fan speed", f"the test itself failed: {type(e).__name__}: {e}")
    return r.end()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
