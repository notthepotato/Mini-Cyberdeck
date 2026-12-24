#!/usr/bin/env python3
"""
Meshtastic link for CYBERDECK.

Talks to a Meshtastic node (built for a LILYGO T-Beam running MeshBoost, but any
Meshtastic node works) over USB serial or Wi-Fi/TCP using the Meshtastic stream API:
node list, chat, delivery receipts, and the MeshBoost status/control channel
(link margin, battery saver, DM outbox, hop stretch).

Standard library only - the handful of protobuf messages the deck needs are
encoded and decoded by hand below, so there is nothing to pip install.
"""

import collections
import json
import os
import random
import re
import select
import socket
import struct
import termios
import threading
import time

START1, START2 = 0x94, 0xC3
MAX_FRAME = 512
BROADCAST = 0xFFFFFFFF
TCP_PORT = 4403

PORT_TEXT = 1
PORT_ROUTING = 5
PORT_MESHBOOST = 300          # MeshBoost status/control channel (local client only)

MAX_TEXT_BYTES = 200         # what the Meshtastic apps allow in one text message
HEARTBEAT_S = 60.0
MB_POLL_S = 2.0
SYNC_TIMEOUT_S = 20.0

# Modem presets: name and spreading factor (from the firmware's modemPresetToParams).
PRESETS = {
    0: ("LongFast", 11), 1: ("LongSlow", 12), 2: ("VLongSlow", 11), 3: ("MedSlow", 10),
    4: ("MedFast", 9), 5: ("ShortSlow", 8), 6: ("ShortFast", 7), 7: ("LongMod", 11),
    8: ("ShortTurbo", 7), 9: ("LongTurbo", 11), 10: ("LiteFast", 9), 11: ("LiteSlow", 10),
    12: ("NarrowFast", 7), 13: ("NarrowSlow", 8), 14: ("TinyFast", 7), 15: ("TinySlow", 8),
    16: ("MedTurbo", 9),
}
REGIONS = {0: "UNSET", 1: "US", 2: "EU_433", 3: "EU_868", 4: "CN", 5: "JP", 6: "ANZ", 7: "KR",
           8: "TW", 9: "RU", 10: "IN", 11: "NZ_865", 12: "TH", 13: "LORA_24", 14: "UA_433",
           15: "UA_868", 16: "MY_433", 17: "MY_919", 18: "SG_923"}
ROUTING_ERRORS = {1: "no route", 2: "NAK", 3: "timeout", 4: "no interface", 5: "no ACK (max retries)",
                  6: "no channel", 7: "too large", 8: "no response", 9: "duty cycle limit",
                  32: "bad request", 33: "not authorized", 34: "PKI failed", 35: "unknown key",
                  38: "rate limited", 39: "PKI send failed"}


def demod_floor_db(sf):
    """Lowest SNR the LoRa modem can still decode at this spreading factor (Semtech datasheets)."""
    return {5: -2.5, 6: -5.0, 7: -7.5, 8: -10.0, 9: -12.5, 10: -15.0, 11: -17.5}.get(sf, -20.0 if sf > 11 else -2.5)


def margin_grade(margin):
    if margin < 0:
        return "EDGE"
    if margin < 4:
        return "WEAK"
    if margin < 8:
        return "FAIR"
    if margin < 14:
        return "GOOD"
    return "STRONG"


# ---------------------------------------------------------------------------
# minimal protobuf wire format
# ---------------------------------------------------------------------------

def enc_varint(v):
    v &= (1 << 64) - 1                 # negative int32/int64 go out as 10-byte two's complement
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _key(field, wt):
    return enc_varint((field << 3) | wt)


def f_uint(field, v):
    return _key(field, 0) + enc_varint(int(v)) if v else b""


def f_bool(field, v):
    return _key(field, 0) + b"\x01" if v else b""


def f_fixed32(field, v):
    return _key(field, 5) + struct.pack("<I", v & 0xFFFFFFFF) if v else b""


def f_bytes(field, b):
    return _key(field, 2) + enc_varint(len(b)) + bytes(b) if b else b""


def f_msg(field, body):
    """A sub-message, emitted even when empty (presence matters for oneofs like ToRadio.heartbeat)."""
    return _key(field, 2) + enc_varint(len(body)) + bytes(body)


def dec_varint(buf, i):
    shift = result = 0
    while True:
        if i >= len(buf):
            raise ValueError("truncated varint")
        b = buf[i]
        i += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, i
        shift += 7
        if shift > 70:
            raise ValueError("varint too long")


def decode(buf):
    """Parse one message into {field: [raw values]}: int for varints, bytes for everything else."""
    out = collections.defaultdict(list)
    i, n = 0, len(buf)
    while i < n:
        key, i = dec_varint(buf, i)
        field, wt = key >> 3, key & 7
        if wt == 0:
            v, i = dec_varint(buf, i)
        elif wt == 1:
            v, i = bytes(buf[i:i + 8]), i + 8
        elif wt == 2:
            ln, i = dec_varint(buf, i)
            v, i = bytes(buf[i:i + ln]), i + ln
        elif wt == 5:
            v, i = bytes(buf[i:i + 4]), i + 4
        else:
            raise ValueError(f"wire type {wt}")
        if i > n:
            raise ValueError("truncated field")
        out[field].append(v)
    return out


def g_int(m, f, default=0):
    return m[f][-1] if f in m and isinstance(m[f][-1], int) else default


def g_sint32(m, f, default=0):
    v = g_int(m, f, None)
    if v is None:
        return default
    v &= 0xFFFFFFFF
    return v - (1 << 32) if v & 0x80000000 else v


def g_u32(m, f, default=0):
    v = m[f][-1] if f in m else None
    return struct.unpack("<I", v)[0] if isinstance(v, bytes) and len(v) == 4 else default


def g_f32(m, f, default=0.0):
    v = m[f][-1] if f in m else None
    return struct.unpack("<f", v)[0] if isinstance(v, bytes) and len(v) == 4 else default


def g_bytes(m, f, default=b""):
    v = m[f][-1] if f in m else None
    return v if isinstance(v, bytes) else default


def g_str(m, f, default=""):
    return printable(g_bytes(m, f).decode("utf-8", "replace")) or default


def printable(text):
    """Text from the radio with control characters blanked: a NUL would crash curses, others garble the screen."""
    return "".join(ch if ch.isprintable() else " " for ch in text)


def g_msg(m, f):
    b = g_bytes(m, f, None)
    return decode(b) if b is not None else None


# ---- messages the deck sends ------------------------------------------------

def enc_data(portnum, payload, want_response=False):
    return f_uint(1, portnum) + f_bytes(2, payload) + f_bool(3, want_response)


def enc_packet(to, pid, portnum, payload, channel=0, want_ack=False):
    return (f_fixed32(2, to) + f_uint(3, channel) + f_msg(4, enc_data(portnum, payload)) +
            f_fixed32(6, pid) + f_bool(10, want_ack))


def to_radio_packet(packet_bytes):
    return f_msg(1, packet_bytes)


def to_radio_want_config(nonce):
    return _key(3, 0) + enc_varint(nonce)


def to_radio_heartbeat(nonce):
    return f_msg(7, f_uint(1, nonce))


def to_radio_disconnect():
    return f_bool(4, True)


def frame(payload):
    if len(payload) > MAX_FRAME:
        raise ValueError("frame too large")
    return bytes([START1, START2, len(payload) >> 8, len(payload) & 0xFF]) + payload


class FrameReader:
    """Pulls framed protobufs out of a byte stream; anything else (boot/debug text) is skipped."""

    def __init__(self):
        self.buf = bytearray()
        self.text = bytearray()
        self.skipped = 0

    def feed(self, data):
        self.buf.extend(data)
        frames = []
        while True:
            i = self.buf.find(bytes([START1]))
            if i < 0:
                self._junk(self.buf)
                self.buf.clear()
                return frames
            if i:
                self._junk(self.buf[:i])
                del self.buf[:i]
            if len(self.buf) < 2:
                return frames
            if self.buf[1] != START2:
                self._junk(self.buf[:1])
                del self.buf[:1]
                continue
            if len(self.buf) < 4:
                return frames
            ln = (self.buf[2] << 8) | self.buf[3]
            if ln > MAX_FRAME:
                self._junk(self.buf[:1])
                del self.buf[:1]
                continue
            if len(self.buf) < 4 + ln:
                return frames
            frames.append(bytes(self.buf[4:4 + ln]))
            del self.buf[:4 + ln]

    def _junk(self, b):
        self.skipped += len(b)
        self.text.extend(b)
        if len(self.text) > 4096:
            del self.text[:-4096]

    def text_lines(self):
        """Debug text the node printed outside the API framing, split into complete lines."""
        *lines, rest = bytes(self.text).split(b"\n")
        self.text = bytearray(rest)
        return [ln.decode("utf-8", "replace").rstrip("\r") for ln in lines]


# ---------------------------------------------------------------------------
# link state
# ---------------------------------------------------------------------------

class Node:
    __slots__ = ("num", "short", "long", "snr", "last_heard", "hops", "battery", "voltage", "via_mqtt", "hw")

    def __init__(self, num):
        self.num = num
        self.short = ""
        self.long = ""
        self.snr = None
        self.last_heard = 0
        self.hops = None
        self.battery = None
        self.voltage = None
        self.via_mqtt = False
        self.hw = 0

    @property
    def label(self):
        return self.short or f"{self.num & 0xFFFF:04x}"

    @property
    def node_id(self):
        return f"!{self.num:08x}"


class Message:
    __slots__ = ("t", "frm", "to", "text", "pid", "status", "mine", "snr", "rssi", "hops", "channel", "via")

    def __init__(self, t, frm, to, text, pid, mine=False, status="", snr=None, rssi=None, hops=None, channel=0, via=""):
        self.t, self.frm, self.to, self.text, self.pid = t, frm, to, text, pid
        self.mine, self.status, self.snr, self.rssi, self.hops, self.channel = mine, status, snr, rssi, hops, channel
        self.via = via              # "phone": sent from the phone app on the same node, not from the deck


def usb_label(dev):
    """Product name of a USB serial adapter from sysfs, e.g. 'CP2104 USB to UART Bridge Controller'."""
    name = os.path.basename(dev)
    base = f"/sys/class/tty/{name}/device"
    for rel in ("../product", "../../product"):
        try:
            with open(os.path.join(base, rel)) as f:
                return f.read().strip()
        except OSError:
            continue
    return ""


# USB-serial bridges found on Meshtastic boards: CP210x and CH9102/CH34x on T-Beam v1.x,
# native Espressif USB on the T-Beam Supreme and other ESP32-S3 boards.
NODE_HINTS = ("cp210", "ch910", "ch34", "usb single serial", "espressif", "usb jtag", "t-beam", "lilygo",
              "meshtastic", "nrf52", "rak")


def find_node_port(ports):
    """The first port that looks like a Meshtastic node, judged by its USB product name."""
    for p in ports:
        label = usb_label(p).lower()
        if any(h in label for h in NODE_HINTS):
            return p
    return None


OUTBOX_POLL_S = 10.0
OUTBOX_STATES = {0: "waiting for it", 1: "on the air", 2: "relayed"}


def version_tuple(text):
    return tuple(int(n) for n in re.findall(r"\d+", str(text or ""))[:3])


class MeshLink:
    """One connection to a Meshtastic node. A reader thread parses frames; the UI reads the state."""

    def __init__(self, log=None):
        self.log = log
        self.lock = threading.Lock()
        self.target = None          # "/dev/ttyACM0" or "host:port"
        self.fd = -1
        self.sock = None
        self.connected = False
        self.synced = False
        self.error = None
        self.my_num = 0
        self.fw = ""
        self.preset = None
        self.region = None
        self.hop_limit = None
        self.use_preset = True
        self.sf_manual = 0
        self.channels = {}
        self.nodes = {}
        self.messages = collections.deque(maxlen=500)
        self.events = collections.deque(maxlen=200)
        self.mb = None              # last MeshBoost status dict
        self.mb_time = 0.0
        self.outbox = []            # MeshBoost 1.3+: (node, minutes held, redeliveries, state), oldest first
        self._last_obl = -1e9
        self.mb_seen = False
        self.unread = 0
        self.rx_frames = 0
        self.tx_frames = 0
        self.last_rx = 0.0
        self._reader = FrameReader()
        self._stop = threading.Event()
        self._thread = None
        self._config_nonce = 0
        self._sync_started = 0.0
        self._next_heartbeat = 0.0
        self._last_mb = -1e9
        self._mb_interval = MB_POLL_S
        self.history_path = None
        self._history_dirty = False
        self._history_saved = 0.0

    # ---- logging ------------------------------------------------------------
    def _event(self, msg, level="info"):
        self.events.append((time.time(), msg, level))
        if self.log:
            self.log.add(f"mesh: {msg}", level)

    # ---- connection -----------------------------------------------------------
    def connect(self, target):
        self.disconnect(quiet=True)
        self.target = target
        self.error = None
        try:
            if target.startswith("/dev/"):
                fd = os.open(target, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
                try:
                    self._configure(fd)
                except (OSError, termios.error):
                    os.close(fd)
                    raise
                self.fd = fd
            else:
                host, _, port = target.partition(":")
                self.sock = socket.create_connection((host, int(port or TCP_PORT)), timeout=5)
                self.sock.setblocking(False)
        except (OSError, ValueError, termios.error) as e:
            self.error = self._explain(e, target)
            self._event(self.error, "crit")
            return False
        self.connected = True
        self.synced = False
        self._reader = FrameReader()
        self._stop.clear()
        self._thread = threading.Thread(target=self._read_loop, daemon=True)
        self._thread.start()
        try:
            if self.fd >= 0:
                self._write(bytes([START2]) * 32)     # wake a sleeping node, as the official clients do
                time.sleep(0.1)
            self.request_config()
        except OSError:
            return False
        self._next_heartbeat = time.monotonic() + HEARTBEAT_S
        self._event(f"connected {target}", "ok")
        return True

    def _configure(self, fd):
        iflag, oflag, cflag, lflag, _i, _o, cc = termios.tcgetattr(fd)
        cflag = (cflag & ~termios.CSIZE) | termios.CS8 | termios.CLOCAL | termios.CREAD
        cflag &= ~(termios.PARENB | termios.CSTOPB)
        if hasattr(termios, "CRTSCTS"):
            cflag &= ~termios.CRTSCTS
        cc = list(cc)
        cc[termios.VMIN] = 0
        cc[termios.VTIME] = 0
        b = termios.B115200
        termios.tcsetattr(fd, termios.TCSANOW, [0, 0, cflag, 0, b, b, cc])
        termios.tcflush(fd, termios.TCIOFLUSH)

    def request_config(self):
        self._config_nonce = random.randint(1, 0x7FFFFFFF)
        self._sync_started = time.monotonic()
        self.synced = False
        self._send(to_radio_want_config(self._config_nonce))

    def disconnect(self, quiet=False):
        if self.connected:
            try:
                self._send(to_radio_disconnect())
            except OSError:
                pass
        self._stop.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=0.5)
        self._thread = None
        if self.fd >= 0:
            try:
                os.close(self.fd)
            except OSError:
                pass
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
        self.fd, self.sock = -1, None
        was = self.connected
        self.connected = self.synced = False
        if was and not quiet:
            self._event("disconnected", "info")

    close = disconnect

    @staticmethod
    def _explain(e, target):
        errno = getattr(e, "errno", None)
        if isinstance(e, PermissionError) or errno == 13:
            return f"{target}: permission denied, run: sudo usermod -aG dialout $USER (then log out and in)"
        if errno == 2:
            return f"{target}: not found (unplugged?)"
        if errno == 16:
            return f"{target}: busy, another program has it open"
        if isinstance(e, socket.timeout) or errno in (110, 111, 113):
            return f"{target}: no answer on port {TCP_PORT} (is Wi-Fi on the node enabled?)"
        return f"{target}: {e}"

    # ---- i/o ------------------------------------------------------------------
    def _write(self, data):
        if self.fd >= 0:
            os.write(self.fd, data)
        elif self.sock:
            self.sock.sendall(data)
        else:
            raise OSError("not connected")

    def _send(self, to_radio):
        try:
            self._write(frame(to_radio))
            self.tx_frames += 1
        except OSError as e:
            self.error = f"write failed: {e}"
            self._event(self.error, "crit")
            self._lost()
            raise

    def _lost(self):
        self._stop.set()
        if self.fd >= 0:
            try:
                os.close(self.fd)
            except OSError:
                pass
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
        self.fd, self.sock = -1, None
        self.connected = self.synced = False

    def _read_loop(self):
        while not self._stop.is_set():
            src = self.fd if self.fd >= 0 else self.sock
            if src is None:
                break
            try:
                r, _, _ = select.select([src], [], [], 0.2)
            except (OSError, ValueError):
                break
            if not r:
                continue
            try:
                data = os.read(self.fd, 4096) if self.fd >= 0 else self.sock.recv(4096)
            except BlockingIOError:
                continue
            except OSError as e:
                self.error = f"read failed: {e}"
                break
            if not data:
                if self.sock:
                    self.error = "node closed the connection"
                    break
                continue
            with self.lock:
                for fr in self._reader.feed(data):
                    try:
                        self.handle_from_radio(fr)
                    except (ValueError, struct.error, IndexError):
                        pass
        if not self._stop.is_set():
            self._event(self.error or "link lost", "crit")
            self._lost()

    # ---- periodic work (called from the UI thread) -----------------------------
    def poll(self, mb_interval=MB_POLL_S):
        """Keep the API session alive and refresh MeshBoost status every mb_interval seconds."""
        self._mb_interval = mb_interval
        self.save_history()
        if not self.connected:
            return
        now = time.monotonic()
        try:
            if not self.synced and now - self._sync_started > SYNC_TIMEOUT_S:
                self._event("no reply to config request, retrying", "warn")
                self.request_config()
            if now >= self._next_heartbeat:
                self._next_heartbeat = now + HEARTBEAT_S
                self._send(to_radio_heartbeat(random.randint(1, 0x7FFFFFFF)))
            if self.synced and now - self._last_mb >= mb_interval:
                self._last_mb = now
                self.meshboost("status")
        except OSError:
            pass

    # ---- actions ------------------------------------------------------------
    def new_id(self):
        return random.randint(1, 0x7FFFFFFF)

    def send_text(self, text, dest=BROADCAST, channel=0):
        payload = text.encode("utf-8")
        if len(payload) > MAX_TEXT_BYTES:
            payload = payload[:MAX_TEXT_BYTES].decode("utf-8", "ignore").encode("utf-8")
            text = payload.decode("utf-8")
        pid = self.new_id()
        pkt = enc_packet(dest, pid, PORT_TEXT, payload, channel=channel, want_ack=True)
        with self.lock:
            self.messages.append(Message(time.time(), self.my_num, dest, text, pid, mine=True, status="sending",
                                         channel=channel))
            self._history_dirty = True
        try:
            self._send(to_radio_packet(pkt))
            return True
        except OSError:
            with self.lock:
                self.messages[-1].status = "not sent"
            return False

    def meshboost(self, command):
        """Send a MeshBoost command ("status", "saver off", ...). The reply updates self.mb."""
        if not self.my_num:
            return False
        try:
            self._send(to_radio_packet(enc_packet(self.my_num, self.new_id(), PORT_MESHBOOST, command.encode())))
            return True
        except OSError:
            return False

    def _ask_outbox(self):
        """Who the held DMs are for. Older firmware only counts them."""
        ob = self.mb.get("ob") or [0, 0]
        if len(ob) < 2 or not ob[1]:
            self.outbox = []
        elif version_tuple(self.mb.get("v")) >= (1, 3) and time.monotonic() - self._last_obl >= OUTBOX_POLL_S:
            self._last_obl = time.monotonic()
            self.meshboost("outbox list")

    # ---- parsing ------------------------------------------------------------
    def handle_from_radio(self, data):
        self.rx_frames += 1
        self.last_rx = time.monotonic()
        m = decode(data)
        if 3 in m:                                         # my_info
            mi = g_msg(m, 3)
            self.my_num = g_int(mi, 1)
        if 4 in m:                                         # node_info
            self._node_info(g_msg(m, 4))
        if 5 in m:                                         # config
            self._config(g_msg(m, 5))
        if 10 in m:                                        # channel
            ch = g_msg(m, 10)
            st = g_msg(ch, 2) or {}
            if g_int(ch, 3):                               # role != DISABLED
                self.channels[g_int(ch, 1)] = g_str(st, 3)
        if 13 in m:                                        # metadata
            self.fw = g_str(g_msg(m, 13), 1)
        if 7 in m and g_int(m, 7) == self._config_nonce:   # config_complete_id
            if not self.synced:
                self._event(f"synced: {len(self.nodes)} nodes, fw {self.fw or '?'}", "ok")
            self.synced = True
            self._last_mb = -1e9
        if 8 in m:                                         # rebooted
            self._event("node rebooted, resyncing", "warn")
            self.request_config()
        if 2 in m:                                         # packet
            self._packet(g_msg(m, 2))

    def _node(self, num):
        n = self.nodes.get(num)
        if n is None:
            n = self.nodes[num] = Node(num)
        return n

    def _node_info(self, ni):
        num = g_int(ni, 1)
        if not num:
            return
        n = self._node(num)
        user = g_msg(ni, 2)
        if user:
            n.long = g_str(user, 2)
            n.short = g_str(user, 3)
            n.hw = g_int(user, 5)
        if 4 in ni:
            n.snr = g_f32(ni, 4)
        n.last_heard = g_u32(ni, 5, n.last_heard)
        if 9 in ni:
            n.hops = g_int(ni, 9)
        n.via_mqtt = bool(g_int(ni, 8))
        dm = g_msg(ni, 6)
        if dm:
            if 1 in dm:
                n.battery = g_int(dm, 1)
            if 2 in dm:
                n.voltage = g_f32(dm, 2)

    def _config(self, cfg):
        lora = g_msg(cfg, 6)
        if lora is None:
            return
        self.use_preset = bool(g_int(lora, 1))
        self.preset = g_int(lora, 2)
        self.sf_manual = g_int(lora, 4)
        self.region = g_int(lora, 7)
        self.hop_limit = g_int(lora, 8)

    @property
    def sf(self):
        if not self.use_preset and self.sf_manual:
            return self.sf_manual
        return PRESETS.get(self.preset or 0, ("", 11))[1]

    @property
    def preset_name(self):
        if not self.use_preset:
            return f"custom SF{self.sf}"
        return PRESETS.get(self.preset or 0, (f"preset {self.preset}", 11))[0]

    def _packet(self, p):
        frm, to, pid = g_u32(p, 1), g_u32(p, 2), g_u32(p, 6)
        data = g_msg(p, 4)
        if data is None:
            return                                          # encrypted: not for us
        port = g_int(data, 1)
        payload = g_bytes(data, 2)
        snr = g_f32(p, 8, None) if 8 in p else None
        rssi = g_sint32(p, 12, None) if 12 in p else None
        hop_start, hop_limit = g_int(p, 15), g_int(p, 9)
        hops = hop_start - hop_limit if hop_start >= hop_limit and hop_start else None
        if frm and frm != self.my_num:
            n = self._node(frm)
            n.last_heard = int(time.time())
            if snr is not None and hops == 0:
                n.snr = snr
            if hops is not None:
                n.hops = hops
        if port == PORT_TEXT:
            if any(mm.pid == pid and mm.mine for mm in self.messages):
                return                                      # our own broadcast echoed back
            if any(mm.pid == pid and mm.frm == frm for mm in self.messages if not mm.mine):
                return                                      # the same packet again (e.g. replayed after a resync)
            text = printable(payload.decode("utf-8", "replace"))
            if frm and frm == self.my_num:
                # MeshBoost 1.1+: something the phone app (or another app) on this node sent. Shown as ours,
                # and its receipts update like ours.
                self.messages.append(Message(time.time(), frm, to, text, pid, mine=True, status="sent",
                                             channel=g_int(p, 3), via="phone"))
                self._history_dirty = True
                return
            self.messages.append(Message(time.time(), frm, to, text, pid, snr=snr, rssi=rssi, hops=hops,
                                         channel=g_int(p, 3)))
            self.unread += 1
            self._history_dirty = True
            if to == self.my_num:
                self._event(f"DM from {self.name(frm)}: {text[:60]}", "ok")
        elif port == PORT_ROUTING:
            self._routing(frm, g_u32(data, 6), decode(payload) if payload else {})
        elif port == PORT_MESHBOOST and payload[:1] == b"{" and frm in (0, self.my_num):   # only our own node speaks for it
            try:
                reply = json.loads(payload.decode("utf-8"))
                if "obl" in reply:                         # the outbox, not a status: it must not replace one
                    self.outbox = [tuple(int(v) for v in e[:4]) for e in reply["obl"] if len(e) >= 4]
                    return
                self.mb = reply
                self.mb_time = time.monotonic()
                self._ask_outbox()
                if not self.mb_seen:
                    self.mb_seen = True
                    self._event(f"MeshBoost {self.mb.get('v', '?')} firmware detected", "ok")
            except (ValueError, TypeError):
                pass

    def _routing(self, frm, request_id, routing):
        if not request_id:
            return
        err = g_int(routing, 3)
        for msg in reversed(self.messages):
            if msg.mine and msg.pid == request_id:
                if err:
                    if msg.status != "delivered":
                        msg.status = "failed: " + ROUTING_ERRORS.get(err, f"error {err}")
                elif msg.to != BROADCAST and frm == msg.to:
                    msg.status = "delivered"
                elif msg.status != "delivered":
                    msg.status = "sent"                    # implicit ACK: a neighbor relayed it
                self._history_dirty = True
                return

    # ---- chat history ---------------------------------------------------------
    HISTORY_KEEP = 300

    def load_history(self, path):
        """Restore earlier chat from a JSON-lines file and keep saving to it."""
        self.history_path = path
        rows = []
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                for line in f:
                    try:
                        rows.append(json.loads(line))
                    except ValueError:
                        continue                            # a torn or blank line
        except OSError:
            return 0
        loaded = []
        for r in rows[-self.HISTORY_KEEP:]:
            if not isinstance(r, dict):
                continue
            try:
                st = r.get("status", "")
                if st == "sending":
                    st = "not confirmed"                    # the deck closed before an answer came
                loaded.append(Message(float(r["t"]), int(r["frm"]), int(r["to"]), printable(str(r["text"])),
                                      int(r.get("pid", 0)),
                                      mine=bool(r.get("mine")), status=st, snr=r.get("snr"), rssi=r.get("rssi"),
                                      hops=r.get("hops"), channel=int(r.get("channel", 0)), via=str(r.get("via", ""))))
            except (KeyError, TypeError, ValueError):
                continue
        with self.lock:
            self.messages.extendleft(reversed(loaded))
        return len(loaded)

    def save_history(self, force=False):
        """Write the chat out at most every few seconds (atomically), and on demand."""
        if not self.history_path or not self._history_dirty:
            return
        now = time.monotonic()
        if not force and now - self._history_saved < 5.0:
            return
        self._history_saved = now
        with self.lock:
            rows = [{"t": m.t, "frm": m.frm, "to": m.to, "text": m.text, "pid": m.pid, "mine": m.mine,
                     "status": m.status, "snr": m.snr, "rssi": m.rssi, "hops": m.hops, "channel": m.channel,
                     "via": m.via}
                    for m in list(self.messages)[-self.HISTORY_KEEP:]]
            self._history_dirty = False
        tmp = self.history_path + ".tmp"
        try:
            os.makedirs(os.path.dirname(self.history_path) or ".", exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as f:
                for r in rows:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
            os.replace(tmp, self.history_path)
        except OSError:
            self._history_dirty = True

    def clear_history(self):
        with self.lock:
            self.messages.clear()
            self._history_dirty = True
        self.save_history(force=True)

    # ---- views for the UI -----------------------------------------------------
    def meshboost_view(self):
        """MeshBoost status as a flat dict, or None if the node hasn't answered (stock firmware)."""
        mb = self.mb
        if not mb:
            return None
        bat = (mb.get("bat") or []) + [0] * 6
        sv = (mb.get("sv") or []) + [0] * 3
        ob = (mb.get("ob") or []) + [0] * 2
        lk = (mb.get("lk") or []) + [0] * 11
        has_cl = isinstance(mb.get("cl"), list)
        cl = (mb.get("cl") or []) + [0] * 2
        return {
            "version": mb.get("v", "?"), "ok": bool(mb.get("ok", 1)),
            "has_battery": bool(bat[0]), "battery": bat[1], "mv": bat[2], "ext": bool(bat[3]),
            "charging": bool(bat[4]), "minutes_left": bat[5],
            "saver_on": bool(sv[0]), "saver_level": sv[1], "saver_mult": sv[2] or 1,
            "outbox_on": bool(ob[0]), "outbox_waiting": ob[1], "hops_on": bool(mb.get("hs", 0)),
            "link_any": bool(lk[0]), "rssi": lk[1], "snr": lk[2], "margin": lk[3], "avg": lk[4],
            "min": lk[5], "samples": lk[6], "sf": lk[7], "age": lk[8], "from": lk[9], "hops": lk[10],
            "stale": time.monotonic() - self.mb_time > 3 * self._mb_interval + 2,
            # MeshBoost 1.1+: apps receiving packets (the deck included) and how many are on Bluetooth
            "clients": cl[0] if has_cl else None, "ble_clients": cl[1] if has_cl else None,
        }

    def message_list(self):
        with self.lock:
            return list(self.messages)

    def sorted_nodes(self):
        now = time.time()
        with self.lock:
            own = [n for n in self.nodes.values() if n.num != self.my_num]

        def key(n):
            age = now - n.last_heard if n.last_heard else 1e12
            return (0 if n.hops == 0 else 1, age)
        return sorted(own, key=key)

    def name(self, num):
        if num == BROADCAST:
            return "ALL"
        if num == self.my_num:
            return "ME"
        n = self.nodes.get(num)
        return n.label if n else f"{num & 0xFFFF:04x}"
