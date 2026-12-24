"""VESPER client for the CYBERDECK page.

VESPER (https://github.com/notthepotato/Vesper) is the deck's Claude-powered assistant. It runs as its
own service; this module talks to its HTTP API. Standard library only, and every network call runs on
a background thread so the UI never freezes while VESPER thinks.

Where to find VESPER (CYBERDECK_VESPER / --vesper):
  ""                  look for ~/Vesper (where install-vesper.sh puts it), then ~/VESPER, ~/vesper
  /path/to/Vesper     that install: port and token are read from its .env
  http://host:8765    a VESPER on another machine; token from CYBERDECK_VESPER_TOKEN
"""

import collections
import json
import os
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request

SEARCH_DIRS = ("~/Vesper", "~/VESPER", "~/vesper")
BRAIN_LABELS = {"instant": "instant", "local": "on-device", "claude": "claude"}
ASK_TIMEOUT = 150          # seconds; a web search plus a few tool calls can take a while
STATUS_TIMEOUT = 4
MESH_SYNC_S = 2.0          # how often VESPER hears about the mesh and can hand over messages to send
MESH_MESSAGES = 40         # how much chat it gets


def read_env(path):
    """KEY=VALUE lines from a .env file (comments and blanks skipped, quotes stripped)."""
    out = {}
    try:
        with open(path, encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                val = val.strip()
                if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
                    val = val[1:-1]
                out[key.strip()] = val
    except OSError:
        pass
    return out


def env_get(env, name, default=""):
    """VESPER_<name>, falling back to the phase-1 JARVIS_<name>."""
    for key in ("VESPER_" + name, "JARVIS_" + name):
        if env.get(key, "").strip():
            return env[key].strip()
    return default


class Msg:
    __slots__ = ("t", "who", "text", "meta", "err", "brain")

    def __init__(self, who, text, meta="", err=False, brain=None):
        self.t = time.time()
        self.who = who            # "me", "ai", "sys" or "alert" (a reminder or printer alert VESPER sent)
        self.text = text
        self.meta = meta
        self.err = err
        self.brain = brain        # who answered: instant, local or claude (newer VESPER only)


class VesperLink:
    def __init__(self, log, target=""):
        self.log = log
        self.lock = threading.Lock()
        self.messages = collections.deque(maxlen=300)
        self.unread = 0
        self.busy = False              # an ask is in flight
        self.online = None             # None = not checked yet
        self.status = {}
        self.service = None            # systemd state of vesper.service, None if unknown
        self.error = ""
        self.name = "VESPER"
        self.url = ""
        self.token = ""
        self.dir = ""
        self.configured = False
        self.why = ""
        self._target = target
        self._polling = False
        self._next_poll = 0.0
        self._last_event = None        # newest VESPER event id seen; None until the first poll
        self.new_alerts = 0            # reminders / printer alerts the UI hasn't announced yet
        self.last_alert = ""
        self._voice_t = None           # newest spoken exchange shown; None until the first poll
        self._mesh_next = 0.0
        self._mesh_busy = False
        self._mesh_last = None         # the picture VESPER already has
        self._mesh_out = collections.deque()       # messages VESPER wants sent; the UI thread sends them
        self._mesh_results = []
        self._mesh_read_t = 0.0
        self.configure(target)

    # ---- setup -------------------------------------------------------------
    def configure(self, target=None):
        """Work out the URL and token. Safe to call again (e.g. after logging in or reinstalling)."""
        if target is not None:
            self._target = target
        t = (self._target or "").strip()
        self.dir, self.url, self.token, self.configured = "", "", "", False
        if t.startswith(("http://", "https://")):
            self.url = t.rstrip("/")
            self.token = os.environ.get("CYBERDECK_VESPER_TOKEN", "").strip()
            self.configured = bool(self.token)
            self.why = "" if self.token else "set CYBERDECK_VESPER_TOKEN to that VESPER's VESPER_TOKEN"
            return
        candidates = [t] if t else list(SEARCH_DIRS)
        for c in candidates:
            d = os.path.expanduser(c)
            if os.path.isfile(os.path.join(d, ".env")):
                self.dir = d
                break
        if not self.dir:
            self.why = (f"no VESPER install at {t}" if t else
                        "VESPER isn't installed on this deck yet")
            return
        env = read_env(os.path.join(self.dir, ".env"))
        host = env_get(env, "HOST", "127.0.0.1")
        if host in ("0.0.0.0", "::", ""):
            host = "127.0.0.1"
        self.url = f"http://{host}:{env_get(env, 'PORT', '8765')}"
        self.token = env_get(env, "TOKEN")
        self.name = env_get(env, "NAME", "Vesper").upper()
        self.configured = bool(self.token)
        self.why = "" if self.token else f"{self.dir}/.env has no VESPER_TOKEN: rerun install-vesper.sh"

    # ---- HTTP ----------------------------------------------------------------
    def _request(self, method, path, body=None, timeout=STATUS_TIMEOUT, auth=True):
        data = json.dumps(body).encode() if body is not None else (b"" if method == "POST" else None)
        req = urllib.request.Request(self.url + path, data=data, method=method)
        if body is not None:
            req.add_header("Content-Type", "application/json")
        if auth:
            req.add_header("Authorization", "Bearer " + self.token)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace") or "{}")

    @staticmethod
    def _explain(e):
        if isinstance(e, urllib.error.HTTPError):
            if e.code == 401:
                return "VESPER rejected the deck's token. Rerun install-vesper.sh."
            return f"VESPER answered HTTP {e.code}"
        reason = getattr(e, "reason", e)
        text = str(reason)
        if isinstance(reason, ConnectionRefusedError) or "refused" in text.lower():
            return "VESPER isn't running. Start it: sudo systemctl start vesper"
        if "timed out" in text.lower() or isinstance(e, TimeoutError):
            return "VESPER didn't answer in time"
        return f"can't reach VESPER: {text}"

    def _add(self, msg):
        with self.lock:
            self.messages.append(msg)

    # ---- status ----------------------------------------------------------------
    def poll(self, interval):
        """Refresh online/status/service in the background, at most every `interval` seconds."""
        if not self.configured or self._polling:
            return
        now = time.monotonic()
        if now < self._next_poll:
            return
        self._next_poll = now + interval
        self._polling = True
        threading.Thread(target=self._poll_once, daemon=True).start()

    def poll_now(self):
        self._next_poll = 0.0

    def _poll_once(self):
        try:
            self.service = self._service_state()
            try:
                self._request("GET", "/health", auth=False)
            except (urllib.error.URLError, OSError, ValueError) as e:
                was = self.online
                self.online, self.status = False, {}
                self.error = self._explain(e)
                if was:
                    self.log.add("vesper: went offline", "warn")
                return
            if self.online is False:
                self.log.add("vesper: back online", "ok")
            self.online = True
            try:
                self.status = self._request("GET", "/status")
                self.error = ""
                self._voice_exchanges()
            except urllib.error.HTTPError as e:
                self.status = {}
                self.error = self._explain(e) if e.code != 404 else ""   # older VESPER without /status
            except (urllib.error.URLError, OSError, ValueError) as e:
                self.error = self._explain(e)
            self._poll_events()
        finally:
            self._polling = False

    def _poll_events(self):
        """Reminders and printer alerts (VESPER 0.3+). The first poll only notes where the list is, so a
        restart of the deck doesn't replay old alerts."""
        try:
            r = self._request("GET", f"/events?after={self._last_event or 0}")
        except (urllib.error.URLError, OSError, ValueError):
            return                                   # older VESPER without /events, or a blip
        last = int(r.get("last") or 0)
        if self._last_event is None:
            self._last_event = last                  # first poll: start from here, don't replay old alerts
            return
        if last < self._last_event:
            self._last_event = 0                     # VESPER restarted and counts from 1 again: fetch all of them
            return
        for ev in r.get("events") or []:
            text = str(ev.get("text") or "")
            if not text:
                continue
            self._add(Msg("alert", text))
            self.last_alert = text
            self.log.add(f"vesper: {text}", "warn")
            self.unread += 1
            self.new_alerts += 1
        self._last_event = max(last, self._last_event)

    # ---- voice (VESPER 0.6+) ----------------------------------------------------
    @property
    def voice(self):
        """What VESPER's voice is doing ({"state": "listening", ...}), or None if it isn't set up."""
        v = self.status.get("voice")
        return v if isinstance(v, dict) else None

    @property
    def talking(self):
        return bool(self.voice) and self.voice.get("state") in ("listening", "thinking", "speaking")

    def talk(self):
        """Push to talk: open the microphone, or cancel / interrupt if it's already busy."""
        if not self.voice:
            return False

        def work():
            try:
                v = self._request("POST", "/voice", {"action": "listen"})
                self.status = {**self.status, "voice": v}
            except (urllib.error.URLError, OSError, ValueError) as e:
                self._add(Msg("sys", self._explain(e), err=True))
            self.poll_now()
        threading.Thread(target=work, daemon=True).start()
        return True

    def _voice_exchanges(self):
        """Things said out loud join the chat here too."""
        if not self.voice:
            return
        rows = [r for r in self.voice.get("exchanges") or [] if isinstance(r, dict) and r.get("t")]
        if self._voice_t is not None:                # the first poll only notes where we are
            for r in rows:
                if r["t"] > self._voice_t:
                    self._add(Msg("me", str(r.get("you") or "")))
                    self._add(Msg("ai", str(r.get("reply") or ""), " · ".join(self._meta(r) + ["spoken"]), brain=r.get("brain")))
                    self.unread += 1
        self._voice_t = max([r["t"] for r in rows] + [self._voice_t or 0.0])

    # ---- mesh ------------------------------------------------------------------
    # The deck owns the radio's USB port, so VESPER (0.4+) gets the chat and node list from here and hands
    # back messages to transmit. VESPER only does that after you've heard the message and said yes.
    def mesh_sync(self, mesh, looking=False):
        """Called from the UI thread on every tick: send what VESPER queued, and check in every couple of seconds."""
        while self._mesh_out:
            item = self._mesh_out.popleft()
            try:
                oid, to, text = int(item["id"]), int(item["to"]), str(item["text"])
            except (KeyError, TypeError, ValueError):
                continue
            ok = bool(mesh.connected and mesh.synced and mesh.send_text(text, to))
            self._mesh_results.append({"id": oid, "ok": ok, "error": "" if ok else (mesh.error or "not connected")})
            self.log.add(f"vesper: mesh message to {mesh.name(to)} " + ("sent" if ok else "failed"), "ok" if ok else "warn")
            self._mesh_next = 0.0                    # tell VESPER right away
        now = time.monotonic()
        if not self.online or self._mesh_busy or now < self._mesh_next:
            return
        self._mesh_next = now + MESH_SYNC_S
        self._mesh_busy = True
        results, self._mesh_results = self._mesh_results, []
        threading.Thread(target=self._mesh_worker, args=(self._mesh_picture(mesh, looking), results), daemon=True).start()

    def _mesh_picture(self, mesh, looking):
        msgs = mesh.message_list()[-MESH_MESSAGES:]
        if looking and msgs:
            self._mesh_read_t = msgs[-1].t           # you're reading them on the MESH page
        return {
            "connected": bool(mesh.connected and mesh.synced),
            "me": mesh.my_num,
            "channel": mesh.channels.get(0) or mesh.preset_name,
            "read_t": self._mesh_read_t,
            "nodes": [{"num": n.num, "short": n.short, "long": n.long, "hops": n.hops, "battery": n.battery,
                       "heard": n.last_heard} for n in mesh.sorted_nodes()],
            "messages": [{"t": m.t, "frm": m.frm, "to": m.to, "text": m.text, "mine": m.mine, "status": m.status}
                         for m in msgs],
        }

    def _mesh_worker(self, picture, results):
        try:
            body = {"same": True} if picture == self._mesh_last else dict(picture)
            r = self._request("POST", "/mesh", {**body, "results": results})
            results = []
            self._mesh_last = None if r.get("need_full") else picture     # VESPER restarted: send it all next time
            for item in r.get("send") or []:
                if isinstance(item, dict):
                    self._mesh_out.append(item)
        except urllib.error.HTTPError as e:
            self._mesh_last = None
            self._mesh_next = time.monotonic() + (60.0 if e.code == 404 else 10.0)       # 404: VESPER before 0.4
        except (urllib.error.URLError, OSError, ValueError):
            self._mesh_last = None
            self._mesh_next = time.monotonic() + 10.0
        finally:
            self._mesh_results = results + self._mesh_results                # not delivered: try again
            self._mesh_busy = False

    def _service_state(self):
        if not self.dir or not shutil.which("systemctl"):
            return None
        try:
            r = subprocess.run(["systemctl", "is-active", "vesper"], capture_output=True, text=True, timeout=3)
            state = r.stdout.strip() or None
        except (OSError, subprocess.SubprocessError):
            return None
        if state == "inactive":
            r = subprocess.run(["systemctl", "list-unit-files", "vesper.service"], capture_output=True,
                               text=True, timeout=3)
            if "vesper.service" not in r.stdout:
                return "not installed"
        return state

    # ---- chat --------------------------------------------------------------------
    def ask(self, text):
        """Send a message. Returns False (and does nothing) while the previous one is still running."""
        text = text.strip()
        if not text or self.busy or not self.configured:
            return False
        self.busy = True
        self._add(Msg("me", text))
        threading.Thread(target=self._ask_worker, args=(text,), daemon=True).start()
        return True

    @staticmethod
    def _meta(r):
        meta = [BRAIN_LABELS[r["brain"]]] if r.get("brain") in BRAIN_LABELS else []
        return meta + ([f"{r['seconds']:.1f}s"] if r.get("seconds") is not None else [])

    def _ask_worker(self, text):
        try:
            r = self._request("POST", "/ask", {"text": text}, timeout=ASK_TIMEOUT)
            meta = self._meta(r)
            if r.get("cost_usd") is not None:
                meta.append(f"${r['cost_usd']:.4f}")
            if r.get("new_conversation"):
                meta.append("new conversation")
            if r.get("routed"):
                meta.append(str(r["routed"]))
            if r.get("error"):
                meta.append("error: " + str(r["error"]))
            self._add(Msg("ai", str(r.get("reply") or "(no reply)"), " · ".join(meta), err=bool(r.get("error")),
                          brain=r.get("brain")))
            self.online = True
        except (urllib.error.URLError, OSError, ValueError) as e:
            self._add(Msg("sys", self._explain(e), err=True))
            self.log.add("vesper: " + self._explain(e), "warn")
        finally:
            self.unread += 1
            self.busy = False
            self.poll_now()

    def reset(self):
        """Start a new conversation (VESPER forgets the current thread, not its saved notes)."""
        if not self.configured:
            return
        if self.busy:                                # VESPER would only get to it after the answer, and we'd time out
            self._add(Msg("sys", "still answering, press N again once it's done"))
            return

        def work():
            try:
                self._request("POST", "/reset")
                self._add(Msg("sys", "new conversation"))
            except (urllib.error.URLError, OSError, ValueError) as e:
                self._add(Msg("sys", self._explain(e), err=True))
            self.poll_now()
        threading.Thread(target=work, daemon=True).start()

    def clear(self):
        with self.lock:
            self.messages.clear()

    def message_list(self):
        with self.lock:
            return list(self.messages)

    def state(self):
        """One word for headers and the ticker."""
        if not self.configured:
            return "NOT INSTALLED"
        if self.busy:
            return "THINKING"
        if self.talking:
            return self.voice["state"].upper()
        if self.online is None:
            return "CHECKING"
        return "ONLINE" if self.online else "OFFLINE"
