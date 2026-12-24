"""The real CYBERDECK and VESPER code, running without a deck: in a web page (through Pyodide) or a plain test.

Everything the two programs touch outside themselves is swapped for something made up here: the screen, /proc,
commands, the T-Beam, the printers, the weather, the local model and Claude. The programs themselves are untouched,
so what you see is what the deck does. demo/index.html draws it; demo/build.py puts the page together.
"""
import asyncio
import collections
import json
import math
import os
import random
import re
import socket
import struct
import subprocess
import sys
import threading
import time
import types

START = time.time()
RealThread = threading.Thread


# ---------------------------------------------------------------- background threads: a browser has none

class Later:
    """Work a thread would have done, run between frames instead."""
    jobs = []

    @classmethod
    def add(cls, delay, fn):
        cls.jobs.append((time.monotonic() + delay, fn))

    @classmethod
    def run(cls):
        now = time.monotonic()
        due = [j for j in cls.jobs if j[0] <= now]
        cls.jobs = [j for j in cls.jobs if j[0] > now]
        for _, fn in due:
            fn()


class FakeThread:
    FOREVER = {"_slow_loop", "_read_loop"}             # loops that never end: their work is fed in below
    TAKES = {"_run": 1.6}                              # scans look like scans

    def __init__(self, target=None, args=(), kwargs=None, daemon=None, name=None):
        self.target, self.args, self.kwargs = target, args, kwargs or {}

    def start(self):
        name = getattr(self.target, "__name__", "")
        if name == "_ask_worker":
            VesperHost.ask(self.target.__self__, *self.args)
        elif name not in self.FOREVER:
            Later.add(self.TAKES.get(name, 0.0), lambda: self.target(*self.args, **self.kwargs))

    def join(self, timeout=None):
        pass

    def is_alive(self):
        return False


class FakeTimer(FakeThread):
    def __init__(self, interval, function, args=None, kwargs=None):
        super().__init__(function)

    def start(self):
        pass

    def cancel(self):
        pass


# ---------------------------------------------------------------- the screen

class Screen:
    """Enough of a curses window: a grid of (character, attribute)."""

    def __init__(self, rows, cols):
        self.resize(rows, cols)

    def resize(self, rows, cols):
        self.rows, self.cols = rows, cols
        self.erase()
        self.sent = [None] * rows

    def getmaxyx(self):
        return self.rows, self.cols

    def erase(self):
        self.cells = [[(" ", 0)] * self.cols for _ in range(self.rows)]

    def addstr(self, y, x, text, attr=0):
        if not (0 <= y < self.rows and 0 <= x < self.cols):
            raise curses.error("off the screen")
        row = self.cells[y]
        for ch in text:
            if x >= self.cols:
                break
            row[x] = (ch, attr)
            x += 1

    def refresh(self):
        pass

    timeout = keypad = bkgd = lambda self, *a: None

    def changed(self):
        """Rows that differ from the last call, as [y, [[text, attr], ...]]."""
        out = []
        for y, row in enumerate(self.cells):
            if row == self.sent[y]:
                continue
            self.sent[y] = row
            runs = []
            for ch, attr in row:
                if runs and runs[-1][1] == attr:
                    runs[-1][0] += ch
                else:
                    runs.append([ch, attr])
            out.append([y, runs])
        return out


def fake_curses():
    c = types.ModuleType("curses")
    c.error = type("error", (Exception,), {})
    c.A_BOLD, c.A_REVERSE = 1 << 16, 1 << 17
    c.COLORS = 256
    for i, name in enumerate(("BLACK", "RED", "GREEN", "YELLOW", "BLUE", "MAGENTA", "CYAN", "WHITE")):
        setattr(c, "COLOR_" + name, i)
    for i, name in enumerate(("UP", "DOWN", "LEFT", "RIGHT", "NPAGE", "PPAGE", "END", "ENTER", "BACKSPACE", "BTAB",
                              "MOUSE", "RESIZE")):
        setattr(c, "KEY_" + name, 1000 + i)
    c.ALL_MOUSE_EVENTS, c.BUTTON1_CLICKED, c.BUTTON4_PRESSED, c.BUTTON5_PRESSED = 0xFFFFFFF, 4, 0x10000, 0x200000
    c.pairs = {}
    c.init_pair = lambda i, fg, bg: c.pairs.__setitem__(i, (fg, bg))
    c.color_pair = lambda i: i
    c.has_colors = lambda: True
    c.start_color = c.beep = lambda: None
    c.click = None
    c.getmouse = lambda: c.click
    return c


# ---------------------------------------------------------------- the machine

def _wave(period, low, high, phase=0.0):
    return low + (high - low) * (0.5 + 0.5 * math.sin(time.time() / period + phase))


class Machine:
    CORES = 4
    MEM_KB = 8 * 1024 * 1024 - 131072
    PROCS = [  # pid, name, uid, share of a core, resident MB, threads
        (1, "systemd", 0, .001, 12, 1), (412, "NetworkManager", 0, .002, 18, 4), (598, "bluetoothd", 0, .001, 6, 1),
        (640, "sshd", 0, .0, 9, 1), (702, "ollama", 998, .03, 3350, 14), (731, "python3 vesper", 1000, .02, 148, 9),
        (990, "labwc", 1000, .05, 92, 5), (1204, "lxterminal", 1000, .04, 61, 4), (1377, "bash", 1000, .0, 5, 1),
        (1391, "cyberdeck.py", 1000, .07, 34, 6), (1410, "wireplumber", 1000, .003, 16, 6),
        (1412, "pipewire", 1000, .004, 14, 3), (55, "kworker/0:1", 0, .002, 0, 1), (61, "kworker/2:0", 0, .001, 0, 1)]

    def __init__(self):
        self.t = time.monotonic()
        self.busy = [4000.0 * (i + 1) for i in range(self.CORES)]
        self.idle = [96000.0] * self.CORES
        self.rx, self.tx = 184e6, 23e6
        self.ticks = {p[0]: random.uniform(200, 9000) for p in self.PROCS}

    def step(self):
        now = time.monotonic()
        dt, self.t = now - self.t, now
        for i in range(self.CORES):
            load = min(.95, max(.02, _wave(7 + 3 * i, .04, .32, i) + random.uniform(-.03, .05)))
            self.busy[i] += load * dt * 100
            self.idle[i] += (1 - load) * dt * 100
        self.rx += dt * max(0, _wave(11, -2e5, 1.4e6) + random.uniform(0, 3e4))
        self.tx += dt * max(0, _wave(17, -5e4, 2.1e5) + random.uniform(0, 9e3))
        for pid, _, _, cpu, _, _ in self.PROCS:
            self.ticks[pid] += cpu * dt * 100 * random.uniform(.3, 1.7)

    @property
    def temp(self):
        return _wave(41, 47.5, 55.5) + _wave(5, -.4, .4)

    def read(self, path, default=None):
        if path == "/proc/stat":
            self.step()
            rows = [f"cpu{i} {b:.0f} 0 0 {f:.0f} 0 0 0 0" for i, (b, f) in enumerate(zip(self.busy, self.idle))]
            return "\n".join([f"cpu  {sum(self.busy):.0f} 0 0 {sum(self.idle):.0f} 0 0 0 0"] + rows) + "\n"
        if path == "/proc/net/dev":
            return "h\nh\n" + f"  wlan0: {self.rx:.0f} 1 0 0 0 0 0 0 {self.tx:.0f} 1 0 0 0 0 0 0\n"
        if path == "/proc/meminfo":
            free = int(self.MEM_KB * _wave(60, .44, .47))
            return (f"MemTotal: {self.MEM_KB} kB\nMemFree: {free // 2} kB\nMemAvailable: {free} kB\nBuffers: 91000 kB\n"
                    f"Cached: {free // 3} kB\nSwapTotal: 524272 kB\nSwapFree: 524272 kB\n")
        if path == "/proc/uptime":
            return f"{93780 + time.time() - START:.2f} 1"
        if path == "/proc/net/route":
            return "Iface Destination Gateway\nwlan0 00000000 0101A8C0 0003\n"
        if path == "/proc/net/wireless":
            return f"h\nh\n wlan0: 0000   {_wave(9, 55, 62):.0f}.  {_wave(9, -58, -49):.0f}.  -256\n"
        if path.endswith("/model"):
            return "Raspberry Pi 5 Model B Rev 1.0\x00"
        if path == "/proc/cpuinfo":
            return "CPU part\t: 0xd0b\n"
        if path == "/etc/os-release":
            return 'PRETTY_NAME="Raspberry Pi OS (demo)"\n'
        if path.endswith("cpuinfo_max_freq"):
            return "2400000"
        if path.endswith("scaling_cur_freq"):
            return random.choice(["1500000", "1500000", "1800000", "2400000"])
        if path.endswith("/type"):
            return "cpu-thermal"
        if path.endswith("/temp"):
            return f"{self.temp * 1000:.0f}"
        m = re.fullmatch(r"/proc/(\d+)/stat", path)
        if m:
            for pid, name, _, _, mb, threads in self.PROCS:
                if pid == int(m.group(1)):
                    f = ["S"] + ["0"] * 49
                    f[11], f[17], f[21] = str(int(self.ticks[pid])), str(threads), str(mb * 256)
                    if name.startswith("cyberdeck"):
                        f[0] = "R"
                    return f"{pid} ({name}) " + " ".join(f)
        return default


MACHINE = Machine()
INSTALLED = {"nmap", "nmcli", "bluetoothctl", "iw", "ip", "iwgetid", "vcgencmd", "ping", "curl", "git", "nc", "screen",
             "systemctl", "tcpdump"}
LAN = [("192.168.1.1", "router", "02:11:22:33:44:01", [53, 80, 443]), ("192.168.1.20", "trident", "02:11:22:33:44:14", [22, 80]),
       ("192.168.1.21", "delta", "02:11:22:33:44:15", [22, 80]), ("192.168.1.42", "cyberdeck", "", [22]),
       ("192.168.1.77", "", "02:11:22:33:44:4d", [])]


def command(args):
    """(exit code, output, errors) of a command the deck runs."""
    line = " ".join(args)
    if args[0] == "ip":
        return 0, "1: lo inet 127.0.0.1/8 scope host lo\n3: wlan0 inet 192.168.1.42/24 brd 192.168.1.255 scope global wlan0", ""
    if args[0] == "iwgetid":
        return 0, "demo-wifi", ""
    if line.startswith("vcgencmd"):
        return 0, {"get_throttled": "throttled=0x0", "measure_volts": "volt=0.7200V",
                   "measure_temp": f"temp={MACHINE.temp:.1f}'C"}.get(args[1] if len(args) > 1 else "", ""), ""
    if args[0] == "ping":
        ms = 3.1 if args[-1].startswith("192.168.") else 14.2
        ms *= random.uniform(.9, 1.2)
        return 0, f"3 packets transmitted, 3 received, 0% packet loss\nrtt min/avg/max/mdev = {ms * .9:.1f}/{ms:.1f}/{ms * 1.2:.1f}/0.4 ms", ""
    if line.startswith("nmap -sn"):
        return 0, "\n".join(f"Nmap scan report for {ip}" + (f"\nMAC Address: {mac} (Made up)" if mac else "") for ip, _, mac, _ in LAN), ""
    if args[0] == "nmap":
        return 0, "\n".join(f"{p}/tcp open x" for ip, _, _, ports in LAN if ip == args[-1] for p in ports), ""
    if args[0] == "nmcli":
        return 0, "\n".join(["demo-wifi:02\\:00\\:00\\:00\\:00\\:01:36:86:WPA2", "workshop:02\\:00\\:00\\:00\\:00\\:02:6:61:WPA2 WPA3",
                             "coffee-guest:02\\:00\\:00\\:00\\:00\\:03:11:38:"]), ""
    if args[0] == "bluetoothctl":
        return 0, "Device 02:00:00:00:00:0A Headphones\nDevice 02:00:00:00:00:0B Keyboard", ""
    if line == "systemctl is-active vesper":
        return 0, "active", ""
    if args[-1] in ("reboot", "poweroff"):
        return 1, "", "this is a demo, there's nothing to turn off"
    if args[0] == "sudo":
        return 1, "", "a password is required"
    return 127, "", f"{args[0]}: not found"


def fake_run(args, **kw):
    code, out, err = command(list(args))
    if code == 127:
        raise FileNotFoundError(2, "not found", args[0])
    return subprocess.CompletedProcess(args, code, out, err)


def shell(cmd, cwd):
    """The TERM page's shell: a handful of commands, honest about the rest."""
    words = cmd.split()
    name = words[0] if words else ""
    if name == "ls":
        rest = [w for w in words[1:] if not w.startswith("-")]
        try:
            return 0, sorted(os.listdir(os.path.join(cwd, os.path.expanduser(rest[0]) if rest else ".")))
        except OSError:
            return 2, [f"ls: cannot access '{rest[0]}': No such file or directory"]
    if name in ("cat", "head"):
        try:
            with open(os.path.join(cwd, os.path.expanduser(words[-1])), errors="replace") as f:
                lines = f.read().splitlines()
            return 0, lines[:10] if name == "head" else lines[:400]
        except OSError:
            return 1, [f"{name}: {words[-1]}: No such file or directory"]
    fixed = {"pwd": [cwd], "whoami": ["deck"], "hostname": ["cyberdeck"], "date": [time.strftime("%a %b %d %H:%M:%S %Y")],
             "uname": ["Linux cyberdeck 6.12-demo aarch64 GNU/Linux"],
             "uptime": [time.strftime(" %H:%M:%S up 1 day,  2:03,  1 user,  load average: 0.42, 0.38, 0.31")],
             "echo": [cmd.strip()[5:].strip("'\"")],
             "help": ["This shell is part of the demo. Try: ls, cat, cd, uptime, vcgencmd measure_temp, ping 1.1.1.1"]}
    if name in fixed:
        return 0, fixed[name]
    if name in INSTALLED and name != "curl":
        code, out, err = command(words)
        return code, (out or err).splitlines()
    return 127, [f"{name}: the demo's shell doesn't have that. The deck runs real commands here.", "Type help for what works."]


class FakePopen:
    pid = 0

    def __init__(self, cmd, cwd=None, **kw):
        self.code, lines = shell(cmd, cwd or "/") if isinstance(cmd, str) else (1, ["not in the demo"])
        self.stdout = [ln + "\n" for ln in lines]

    def wait(self, timeout=None):
        return self.code

    def poll(self):
        return self.code


# ---------------------------------------------------------------- the T-Beam

ME, DAVE, BASE, HILL = 0x1DECC001, 0x1DECC002, 0x1DECC003, 0x1DECC004
PEOPLE = {ME: ("DECK", "Cyberdeck", 0.0, 0, 88), DAVE: ("DAVE", "Dave", 6.5, 0, 71), BASE: ("BASE", "Base camp", -2.25, 1, 100),
          HILL: ("HILL", "Hilltop relay", -9.5, 2, 54)}


class DemoNode:
    """A T-Beam with MeshBoost. Speaks the same bytes over the 'cable' as the real one."""

    def __init__(self, link, meshlink):
        self.link, self.m = link, meshlink
        self.reader = meshlink.FrameReader()
        self.saver, self.outbox, self.hops = 1, 1, 1
        self.held = []                                  # (node, since, packet id)
        self.chatted = False

    # what the node sends -----
    def out(self, body):
        def deliver():
            if self.link.connected:
                with self.link.lock:
                    for fr in self.link._reader.feed(self.m.frame(body)):
                        self.link.handle_from_radio(fr)
        Later.add(0.0, deliver)

    def _float(self, field, v):
        return self.m._key(field, 5) + struct.pack("<f", v)

    def packet(self, frm, to, port, payload, request=0, snr=None, hops=0):
        m = self.m
        data = m.f_uint(1, port) + m.f_bytes(2, payload) + m.f_fixed32(6, request)
        p = m.f_fixed32(1, frm) + m.f_fixed32(2, to) + m.f_msg(4, data) + m.f_fixed32(6, random.randint(1, 1 << 30))
        if snr is not None:
            p += self._float(8, snr) + m.f_uint(9, 3 - hops) + m.f_uint(12, int(-104 + 3 * snr)) + m.f_uint(15, 3)
        self.out(m.f_msg(2, p))

    def say(self, frm, text, to=0xFFFFFFFF):
        _, _, snr, hops, _ = PEOPLE[frm]
        self.packet(frm, to, self.m.PORT_TEXT, text.encode(), snr=snr + random.uniform(-1, 1), hops=hops)

    def receipt(self, frm, pid):
        self.packet(frm, ME, self.m.PORT_ROUTING, b"", request=pid)

    def config(self, nonce):
        m = self.m
        self.out(m.f_msg(3, m.f_uint(1, ME)))
        self.out(m.f_msg(13, m.f_bytes(1, b"2.8.3.mb1")))
        for num, (short, name, snr, hops, bat) in PEOPLE.items():
            self.out(m.f_msg(4, m.f_uint(1, num) + m.f_msg(2, m.f_bytes(2, name.encode()) + m.f_bytes(3, short.encode()))
                             + (self._float(4, snr) if num != ME else b"") + m.f_fixed32(5, int(time.time()) - 40 * (hops + 1))
                             + m.f_msg(6, m.f_uint(1, bat) + self._float(2, 3.4 + bat / 130)) + m.f_uint(9, hops)))
        self.out(m.f_msg(5, m.f_msg(6, m.f_bool(1, True) + m.f_uint(7, 1) + m.f_uint(8, 3))))
        self.out(m.f_msg(10, m.f_uint(3, 1)))
        self.out(m.f_uint(7, nonce))
        if not self.chatted:
            self.chatted = True
            Later.add(1.0, lambda: self.say(BASE, "Morning all. Clear skies up here."))
            Later.add(4.0, lambda: self.say(DAVE, "hey, you coming by later?", ME))
            Later.add(75.0, lambda: self.say(HILL, "Relay check: battery 54%, all good."))

    def status(self):
        snr = PEOPLE[DAVE][2] + _wave(6, -1.5, 1.5)
        return {"v": "1.3.0", "ok": 1, "bat": [1, 88, 4020, 0, 0, 640], "sv": [self.saver, 0, 1], "ob": [self.outbox, len(self.held)],
                "hs": self.hops, "lk": [1, -84, round(snr, 1), round(snr + 17.5, 1), 22.4, 15.1, 38, 11, 12, DAVE, 0], "cl": [2, 1]}

    # what the deck sends -----
    def receive(self, data):
        for body in self.reader.feed(data):
            m = self.m.decode(body)
            if 3 in m:
                self.config(self.m.g_int(m, 3))
            elif 1 in m:
                p = self.m.g_msg(m, 1)
                d = self.m.g_msg(p, 4)
                self.heard(self.m.g_u32(p, 2), self.m.g_u32(p, 6), self.m.g_int(d, 1), self.m.g_bytes(d, 2).decode())

    def heard(self, to, pid, port, text):
        if port == self.m.PORT_MESHBOOST:
            for key in ("saver", "outbox", "hops"):
                if text in (key + " on", key + " off"):
                    setattr(self, key, int(text.endswith("on")))
            if text == "outbox clear":
                self.held = []
            reply = self.status()
            if text == "outbox list":
                reply = {"v": "1.3.0", "ok": 1, "obl": [[n, 7 + int((time.time() - t) / 60), 1, 0] for n, t, _ in self.held]}
            self.packet(ME, ME, self.m.PORT_MESHBOOST, json.dumps(reply).encode(), request=pid)
        elif port == self.m.PORT_TEXT and to == 0xFFFFFFFF:
            Later.add(1.2, lambda: self.receipt(ME, pid))
            Later.add(5.0, lambda: self.say(BASE, "Copy, loud and clear."))
        elif port == self.m.PORT_TEXT and to == HILL and self.outbox:      # out of reach: MeshBoost holds it, then gets it through
            self.held.append((to, time.time(), pid))
            Later.add(1.0, lambda: self.receipt(ME, pid))
            Later.add(35.0, lambda: self.release(pid))
        elif port == self.m.PORT_TEXT:
            Later.add(1.5, lambda: self.receipt(to, pid))
            Later.add(6.0, lambda: self.say(to, "ok, see you then", ME))

    def release(self, pid):
        if any(h[2] == pid for h in self.held):
            self.held = [h for h in self.held if h[2] != pid]
            self.receipt(HILL, pid)


# ---------------------------------------------------------------- the network VESPER talks to

class DemoModel:
    """Stands in for the local model. It picks a tool for a few questions and otherwise says it's a demo."""
    PICKS = [(r"\bweather|temperature outside|\brain\b", "weather", {"place": ""}),
             (r"\bprint(?:er|ers|ing|s)?\b", "printer_status", {"printer": ""}),
             (r"\bcpu|\bhot\b|\bdeck\b.*\b(?:doing|ok|status)|how are you|\bdisk|\bmemory", "deck_status", {})]
    SORRY = ("I'm running inside a web page, so the model that would answer that isn't here. On the deck, the local model "
             "takes it. Try a timer, a reminder, the calendar, the mesh or the printers.")

    @classmethod
    def answer(cls, body):
        messages = body["messages"]
        if messages[-1]["role"] == "tool":
            return {"content": re.sub(r"\n\d{4}-\d\d-\d\d: .*", "", messages[-1]["content"])}      # today's weather is enough
        text = messages[-1]["content"]
        for pattern, tool, args in cls.PICKS:
            if re.search(pattern, text, re.I):
                return {"content": "", "tool_calls": [{"function": {"name": tool, "arguments": args}}]}
        return {"content": cls.SORRY}


class Printers:
    jobs = {"trident": {"state": "printing", "file": "deck_hinge.gcode", "at": START - 5200, "takes": 9000},
            "delta": {"state": "standby", "file": "", "at": START, "takes": 1}}

    @classmethod
    def get(cls, name):
        j = cls.jobs[name]
        if j["state"] == "printing" and time.time() - j["at"] >= j["takes"]:
            j["state"] = "complete"
        busy = j["state"] in ("printing", "paused")
        done = min(1.0, (time.time() - j["at"]) / j["takes"]) if busy else 0.0
        return {"result": {"status": {
            "print_stats": {"state": j["state"], "filename": j["file"], "print_duration": done * j["takes"], "total_duration": done * j["takes"]},
            "display_status": {"progress": done}, "virtual_sdcard": {"progress": done},
            "extruder": {"temperature": 214.8 if busy else 24.1, "target": 215.0 if busy else 0.0},
            "heater_bed": {"temperature": 60.1 if busy else 23.8, "target": 60.0 if busy else 0.0}}}}

    @classmethod
    def act(cls, name, action):
        cls.jobs[name]["state"] = {"pause": "paused", "resume": "printing", "cancel": "cancelled"}[action]
        return {"result": "ok"}


def fake_httpx():
    x = types.ModuleType("httpx")
    x.HTTPError = type("HTTPError", (Exception,), {})
    for name in ("TimeoutException", "ConnectError", "HTTPStatusError", "RequestError"):
        setattr(x, name, type(name, (x.HTTPError,), {}))
    x.InvalidURL = type("InvalidURL", (Exception,), {})
    x.Timeout = lambda *a, **k: None

    class Response:
        def __init__(self, data):
            self.data, self.status_code, self.text = data, 200, json.dumps(data)

        def json(self):
            return self.data

        def raise_for_status(self):
            pass

    class AsyncClient:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url, **kw):
            m = re.match(r"http://(\w+)\.demo/", url)
            if m:
                return Response(Printers.get(m.group(1)))
            if url.endswith("/api/tags"):
                return Response({"models": [{"name": "demo-model:latest", "model": "demo-model:latest"}]})
            if "api.open-meteo.com" in url:
                return Response({"current": {"temperature_2m": 74.2, "apparent_temperature": 75.0, "relative_humidity_2m": 48,
                                             "wind_speed_10m": 6.0, "weather_code": 1, "precipitation": 0},
                                 "daily": {"time": [time.strftime("%Y-%m-%d", time.localtime(time.time() + 86400 * i)) for i in range(3)],
                                           "weather_code": [1, 2, 61], "temperature_2m_max": [79, 77, 71], "temperature_2m_min": [58, 57, 55],
                                           "precipitation_probability_max": [5, 10, 60]}})
            raise x.ConnectError("not in the demo")

        async def post(self, url, json=None, **kw):
            if url.endswith("/api/chat"):
                await asyncio.sleep(random.uniform(.7, 1.3))
                return Response({"message": {"role": "assistant", **DemoModel.answer(json)}, "done": True})
            m = re.match(r"http://(\w+)\.demo/printer/print/(\w+)", url)
            if m:
                return Response(Printers.act(*m.groups()))
            raise x.ConnectError("not in the demo")

    x.AsyncClient, x.Response = AsyncClient, Response
    return x


def fake_claude():
    """Claude's SDK, except that it says where the question would have gone."""
    sdk = types.ModuleType("claude_agent_sdk")

    class Record:
        def __init__(self, **kw):
            self.__dict__.update(kw)

        def __getattr__(self, name):
            return None

    for name in ("AssistantMessage", "ClaudeAgentOptions", "ResultMessage", "TextBlock", "ToolUseBlock", "SdkMcpTool"):
        setattr(sdk, name, type(name, (Record,), {}))
    sdk.ClaudeSDKError = type("ClaudeSDKError", (Exception,), {})
    sdk.create_sdk_mcp_server = lambda *a, **k: None
    sdk.tool = lambda name, description, schema, **kw: lambda fn: sdk.SdkMcpTool(name=name, description=description, input_schema=schema, handler=fn)

    async def query(prompt=None, options=None):
        await asyncio.sleep(1.0)
        text = "On the deck, this one goes to Claude. The demo isn't connected to it, so there's no answer here."
        yield sdk.AssistantMessage(content=[sdk.TextBlock(text=text)])
        yield sdk.ResultMessage(subtype="success", is_error=False, session_id="demo", result=text)
    sdk.query = query
    return sdk


# ---------------------------------------------------------------- VESPER

class HandLoop(asyncio.BaseEventLoop):
    """An event loop turned by hand, a little every frame. A page can't sit and wait."""

    class NoSelector:
        def select(self, timeout=None):
            return []

    def __init__(self):
        super().__init__()
        self._selector = self.NoSelector()

    def _process_events(self, events):
        pass

    def turn(self, times=1):
        outer = asyncio._get_running_loop()             # Pyodide keeps the browser's own loop marked as running
        asyncio._set_running_loop(None)
        try:
            for _ in range(times):
                self.call_soon(self.stop)
                self.run_forever()
        finally:
            asyncio._set_running_loop(outer)

    def finish(self, coro):
        """Run something that doesn't really wait for anything."""
        task = self.create_task(coro)
        for _ in range(300):
            if task.done():
                return task.result()
            self.turn()
        task.cancel()
        raise OSError("timed out")


class VesperHost:
    """vesper/server.py's routes without a socket."""
    router = loop = None

    @classmethod
    def boot(cls, timezone):
        from vesper.config import Settings
        from vesper.router import Router
        from pathlib import Path
        cls.loop = HandLoop()
        s = Settings(token="demo", timezone=timezone, home_lat=0.0, home_lon=0.0, brain="auto", local_model="demo-model",
                     printers={n: f"http://{n}.demo" for n in Printers.jobs}, data_dir=Path.home() / ".vesper")

        async def make():
            cls.router = Router(s)
            asyncio.get_running_loop().create_task(cls.router.alerts.run())
        cls.loop.finish(make())

    @classmethod
    def request(cls, link, method, path, body=None, timeout=0, auth=True):
        r = cls.router
        if path == "/health":
            return {"ok": True}
        if path == "/status":
            return cls.loop.finish(r.status())
        if path == "/mesh":
            return r.mesh.update(json.loads(json.dumps(body)))
        if path == "/reset":
            cls.loop.finish(r.reset())
            return {"ok": True}
        if path.startswith("/events"):
            return {"events": r.alerts.events_after(int(path.rsplit("=", 1)[1])), "last": r.alerts.last_event_id}
        if path == "/ask":
            answer, link._demo_answer = link._demo_answer, None
            if isinstance(answer, Exception):
                raise OSError(str(answer))
            return answer
        raise OSError("not in the demo")

    @classmethod
    def ask(cls, link, text):
        """The answer may need other things to happen first (a mesh message going out), so it can take many frames."""
        from dataclasses import asdict

        async def work():
            try:
                link._demo_answer = asdict(await cls.router.ask(text))
            except Exception as e:                      # noqa: BLE001  the page shows it like any failed question
                link._demo_answer = e
            Later.add(0.0, lambda: link._ask_worker(text))
        cls.loop.create_task(work())


# ---------------------------------------------------------------- put it together

class Demo:
    """What the page talks to."""

    KEYS = {"ArrowUp": "UP", "ArrowDown": "DOWN", "ArrowLeft": "LEFT", "ArrowRight": "RIGHT", "PageUp": "PPAGE",
            "PageDown": "NPAGE", "End": "END", "Backspace": "BACKSPACE"}

    def __init__(self, cols, rows, timezone="UTC"):
        self.patch()
        import cyberdeck
        import meshlink
        import vesperlink
        self.deck, self.meshlink = cyberdeck, meshlink
        self.patch_deck(cyberdeck, meshlink, vesperlink)
        VesperHost.boot(timezone)
        self.seed(timezone)
        self.screen = Screen(rows, cols)
        args = types.SimpleNamespace(pin=2, ppr=2, baud=115200, mesh="", vesper="http://127.0.0.1:8765", max_rpm=0, debounce=0, sim=True,
                                     no_boot=True, no_mouse=False, margin=0, saver=0, timer=5, temp_warn=70.0, temp_crit=80.0,
                                     ping_host="1.1.1.1")
        self.app = cyberdeck.App(self.screen, args)
        self.app.log.items.popleft()                    # "simulation mode": the page says so already
        self.app.mesh_open("/dev/ttyACM0")
        self.sensor_next = 0.0

    @staticmethod
    def patch():
        global curses
        curses = fake_curses()
        sys.modules["curses"] = curses
        sys.modules["httpx"] = fake_httpx()
        sys.modules["claude_agent_sdk"] = fake_claude()
        pwd = types.ModuleType("pwd")
        pwd.getpwuid = lambda uid: types.SimpleNamespace(pw_name={0: "root", 998: "ollama"}.get(uid, "deck"))
        sys.modules["pwd"] = pwd
        if "termios" not in sys.modules:
            try:
                import termios                          # noqa: F401
            except ImportError:
                sys.modules["termios"] = types.ModuleType("termios")
                sys.modules["termios"].error = OSError
        os.environ["CYBERDECK_VESPER_TOKEN"] = "demo"
        os.environ.setdefault("CLAUDE_CODE_OAUTH_TOKEN", "demo")       # VESPER warns in the log without one

    @staticmethod
    def patch_deck(deck, meshlink, vesperlink):
        import shutil
        # each program gets its own stand-ins, so nothing else in this Python is affected
        fake_threading = types.SimpleNamespace(**{k: getattr(threading, k) for k in ("Lock", "Event", "current_thread")},
                                               Thread=FakeThread, Timer=FakeTimer)
        fake_sub = types.SimpleNamespace(run=fake_run, Popen=FakePopen, SubprocessError=subprocess.SubprocessError,
                                         DEVNULL=-3, PIPE=-1, STDOUT=-2)
        which = types.SimpleNamespace(which=lambda c: f"/usr/bin/{c}" if c in INSTALLED else None,
                                      disk_usage=lambda p: types.SimpleNamespace(total=118e9, used=31.4e9, free=86.6e9))
        for mod in (deck, meshlink, vesperlink):
            if hasattr(mod, "threading"):
                mod.threading = fake_threading
            if hasattr(mod, "subprocess"):
                mod.subprocess = fake_sub
            if hasattr(mod, "shutil"):
                mod.shutil = which
        deck.read_file = MACHINE.read

        class Os:                                       # the parts of os that would describe this browser or test machine
            def __getattr__(self, name):
                return getattr(os, name)

            def listdir(self, path="."):
                if path == "/proc":
                    return [str(p[0]) for p in Machine.PROCS]
                return ["thermal_zone0"] if path == "/sys/class/thermal" else os.listdir(path)

            def stat(self, path):
                m = re.fullmatch(r"/proc/(\d+)", path)
                if m:
                    return types.SimpleNamespace(st_uid=next(p[2] for p in Machine.PROCS if p[0] == int(m.group(1))))
                return os.stat(path)

            def getuid(self):
                return 1000

            def cpu_count(self):
                return Machine.CORES

            def getloadavg(self):
                return .42 + _wave(30, 0, .3), .38, .31

            def uname(self):
                return types.SimpleNamespace(sysname="Linux", machine="aarch64", release="6.12-demo")

            def sysconf(self, name):
                return {"SC_CLK_TCK": 100, "SC_PAGE_SIZE": 4096}[name]
        deck.os = Os()
        deck.socket = types.SimpleNamespace(gethostname=lambda: "cyberdeck", inet_ntoa=socket.inet_ntoa, AF_INET=socket.AF_INET,
                                            getaddrinfo=lambda *a: [(0, 0, 0, "", ("192.0.2.80", 443))])
        deck.list_serial_ports = lambda: ["/dev/ttyACM0", "/dev/ttyUSB0"]
        meshlink.usb_label = lambda dev: "USB Single Serial (T-Beam)" if dev.endswith("ACM0") else "CP2102 (demo sensor)"
        deck.PHRASES = list(deck.PHRASES)

        # the T-Beam's cable
        def connect(self, target):
            self.disconnect(quiet=True)
            if not target.endswith("ACM0"):
                self.target, self.error = target, f"{target}: that's the demo sensor, not a T-Beam. Pick the other port."
                return False
            self.target, self.error, self.connected, self.synced = target, None, True, False
            self._reader = meshlink.FrameReader()
            self.demo_node = getattr(self, "demo_node", None) or DemoNode(self, meshlink)
            self.request_config()
            self._next_heartbeat = time.monotonic() + meshlink.HEARTBEAT_S
            self._event(f"connected {target}", "ok")
            return True
        meshlink.MeshLink.connect = connect
        meshlink.MeshLink._write = lambda self, data: self.demo_node.receive(data)
        vesperlink.VesperLink._request = lambda self, *a, **k: VesperHost.request(self, *a, **k)
        vesperlink.VesperLink._service_state = lambda self: "active"

        # a made-up sensor on the other USB port
        def serial_connect(self, port=None):
            port = port or self.ports[self.sel]
            if port.endswith("ACM0"):
                self._sys("that's the T-Beam, and the MESH page is using it. Press ] for the demo sensor.")
                return False
            self.port, self.connected, self.error = port, True, None
            self._sys(f"── connected {port} @ {self.baud} 8N1 / {self.eol_name} ──")
            return True

        def serial_send(self, text):
            if not self.connected:
                self._sys("not connected — press O to open the selected port")
                return
            self.lines.append(("» " + text, "tx"))
            self.tx_bytes += len(text) + len(self.eol)
            answer = {"help": "commands: help, id, led on, led off", "id": "demo-sensor rev 2", "led on": "LED is on",
                      "led off": "LED is off"}.get(text.strip().lower(), "? try help")
            Later.add(.15, lambda: self._ingest((answer + "\r\n").encode()))
        deck.SerialLink.connect, deck.SerialLink.send = serial_connect, serial_send

        # what VESPER says about the deck itself
        import vesper.deckinfo as info
        import vesper.tools as tools
        tools.deck_status = lambda units="imperial": (
            f"CPU {round(MACHINE.temp)}°C ({round(MACHINE.temp * 1.8 + 32)}°F), load 0.45 on 4 cores, memory 55% used of 7.9 GB, "
            "disk 86.6 GB free of 118 GB, up 1 d 2 h.")
        assert info.deck_status                          # renamed upstream? then the line above needs a look

    @staticmethod
    def seed(timezone):
        """A little life in it, so the first look isn't empty."""
        from datetime import datetime, timedelta
        from zoneinfo import ZoneInfo
        r = VesperHost.router
        if r.agenda.status().get("today") or r.alerts.reminders:
            return
        now = datetime.now(ZoneInfo(timezone))
        soon = (now + timedelta(hours=3)).replace(minute=0)
        r.agenda.add("Swap the deck's battery", soon.date(), soon.time().replace(second=0, microsecond=0, tzinfo=None))
        r.agenda.add("Lunch with Dave", (now + timedelta(days=1)).date(), datetime(2000, 1, 1, 12, 30).time())
        home = os.path.expanduser("~")
        os.makedirs(os.path.join(home, "projects"), exist_ok=True)
        with open(os.path.join(home, "projects", "readme.txt"), "w") as f:
            f.write("This folder only exists in the demo.\n")

    # ---- called by the page
    def palette(self):
        self.app.C  # colours are set up by now
        return json.dumps({"pairs": curses.pairs, "bold": curses.A_BOLD, "reverse": curses.A_REVERSE, "pages": list(self.deck.PAGES)})

    def frame(self):
        """One turn of the deck's main loop. Returns what changed on the screen."""
        app = self.app
        VesperHost.loop.turn(3)
        Later.run()
        self.sensor()
        app.frame += 1
        app.tick()
        app.draw()
        if not app.running:
            app.running, app.page = True, 0
            app.log.add("Q closes CYBERDECK on the deck; the demo just carries on", "info")
        last = next((m.text for m in reversed(app.vesper.messages) if m.who in ("ai", "alert")), "")
        return json.dumps({"rows": self.screen.changed(), "page": self.deck.PAGES[app.page], "typing": app.input_mode or "",
                           "alarm": bool(app.alarm), "snooze": bool(app.alarm and app.can_snooze()), "busy": app.vesper.busy,
                           "over": bool(app.overlay or app.saver), "last": last})

    def sensor(self):
        link, now = self.app.serial, time.monotonic()
        if link.connected and now >= self.sensor_next:
            self.sensor_next = now + 2.0
            data = f"t={_wave(20, 21.5, 23.0):.2f}C rh={_wave(33, 40, 46):.1f}%\r\n".encode()
            link.rx_bytes += len(data)
            link._ingest(data)

    def key(self, name):
        if name in self.KEYS:
            name = getattr(curses, "KEY_" + self.KEYS[name])
        else:
            name = {"Enter": "\n", "Escape": "\x1b", "Tab": "\t"}.get(name, name)
        self.app.handle_key(name)

    def tap(self, y, x):
        curses.click = (0, x, y, 0, curses.BUTTON1_CLICKED)
        self.app.handle_key(curses.KEY_MOUSE)

    def scroll(self, up):
        self.app.handle_key(curses.KEY_UP if up else curses.KEY_DOWN)

    def resize(self, cols, rows):
        self.screen.resize(rows, cols)

    def say(self, text):
        """Text typed into the page's box goes wherever the open page would send it."""
        app = self.app
        app.overlay, app.saver, app.alarm, app.input_mode = None, False, False, None
        page = self.deck.PAGES[app.page]
        mode = {"TERM": "cmd", "MESH": "mesh", "SERIAL": "serial"}.get(page, "vesper")
        if mode == "vesper":
            app.page = self.deck.PAGES.index("VESPER")
        app.begin_input(mode)
        app.input_buf = text
        app.handle_key("\n")
        app.input_mode, app.input_buf = None, ""
