"""Drives cyberdeck.py in a pseudo-terminal (rendered with pyte) through every page at a small and a large size,
with a fake MeshBoost node on the MESH page. Catches crashes and layout errors that only show up on screen."""
import fcntl
import os
import pty
import select
import signal
import struct
import sys
import tempfile
import termios
import time
import unittest

import pyte

HERE = os.path.dirname(os.path.abspath(__file__))
UI = os.path.join(HERE, "..", "UI")
sys.path.insert(0, HERE)
from fake_node import FakeNode  # noqa: E402

PAGE_KEYS = "1234567890"


class Deck:
    def __init__(self, cols, rows, args=(), env=None):
        self.cols, self.rows = cols, rows
        self.tmp = tempfile.TemporaryDirectory()
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.environ.update({"TERM": "xterm-256color", "COLUMNS": str(cols), "LINES": str(rows),
                               "HOME": self.tmp.name, "CYBERDECK_MESH": "",
                               "CYBERDECK_MESH_HISTORY": os.path.join(self.tmp.name, "mesh.jsonl")})
            os.environ.update(env or {})
            os.chdir(UI)
            os.execvp(sys.executable, [sys.executable, "cyberdeck.py", "--no-boot", "--sim", "--no-mouse", *args])
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        self.screen = pyte.Screen(cols, rows)
        self.stream = pyte.ByteStream(self.screen)
        self.raw = bytearray()

    def pump(self, t):
        end = time.time() + t
        while time.time() < end:
            r, _, _ = select.select([self.fd], [], [], 0.05)
            if r:
                try:
                    data = os.read(self.fd, 65536)
                except OSError:
                    return
                self.raw.extend(data)
                self.stream.feed(data)

    def key(self, k, wait=0.4):
        os.write(self.fd, k.encode() if isinstance(k, str) else k)
        self.pump(wait)

    @property
    def text(self):
        return "\n".join(self.screen.display)

    def alive(self):
        try:
            pid, _ = os.waitpid(self.pid, os.WNOHANG)
            return pid == 0
        except ChildProcessError:
            return False

    def close(self):
        try:
            os.write(self.fd, b"q")
            self.pump(0.3)
        except OSError:
            pass
        try:
            os.kill(self.pid, signal.SIGKILL)
            os.waitpid(self.pid, 0)
        except (OSError, ChildProcessError):
            pass
        self.tmp.cleanup()


class Pages(unittest.TestCase):
    def visit_all(self, cols, rows, version="1.1.0"):
        node = FakeNode(version=version)
        deck = Deck(cols, rows, ["--mesh", node.path])
        try:
            deck.pump(1.5)
            for k in PAGE_KEYS:
                deck.key(k, 0.6)
                self.assertTrue(deck.alive(), f"crashed on page key {k} at {cols}x{rows}:\n{deck.raw[-2000:]!r}")
                self.assertNotIn("Traceback", deck.text)
            deck.key("9", 2.0)                                    # MESH, synced with the fake node
            text = deck.text
            self.assertIn("hello deck", text)
            self.assertIn("MESHBOOST", text)
            return deck, text
        finally:
            node.stop = True

    def test_held_messages_are_listed(self):
        deck, text = self.visit_all(132, 40, "1.3.0")
        deck.close()
        self.assertIn("FAR · 1h12m · relayed · try 2", text)
        self.assertIn("87% 3.98V", text)                          # the list didn't replace the status

    def test_small_screen(self):
        deck, _ = self.visit_all(80, 24)
        deck.close()

    def test_large_screen_shows_phone_app_and_node_detail(self):
        deck, text = self.visit_all(132, 40)
        try:
            self.assertIn("deck + phone app (Bluetooth)", text)
            self.assertIn("Peer node · !0badf00d", text)           # the selected node's name and id under NODES
            deck.key("\x1bOB", 0.4)                               # down to the next node
            self.assertIn("Far node · !0c0ffee0 · 77% 3.91V", deck.text)
        finally:
            deck.close()

    def test_chat_send_and_history_survives_restart(self):
        node = FakeNode()
        deck = Deck(132, 40, ["--mesh", node.path])
        hist = os.path.join(deck.tmp.name, "mesh.jsonl")
        try:
            deck.pump(1.5)
            deck.key("9", 2.0)
            deck.key("\r", 0.3)
            for ch in "ping from test":
                deck.key(ch, 0.02)
            deck.key("\r", 1.0)
            deck.key("\x1b", 0.3)
            self.assertIn("ping from test", deck.text)
            os.write(deck.fd, b"q")
            deck.pump(1.0)
            with open(hist, encoding="utf-8") as f:
                saved = f.read()
            self.assertIn("ping from test", saved)
        finally:
            node.stop = True
            deck.close()


class VesperPage(unittest.TestCase):
    def test_reminder_row_and_alert_popup(self):
        from test_vesperlink import TOKEN, FakeVesper
        fake = FakeVesper(alerts={"reminders": 2, "push": True, "push_error": None, "last_event_id": 0,
                                  "next_reminder": {"id": 1, "due": time.time() + 1200, "text": "check the print"}})
        fake.extra = {"calendar": {"today": 1, "next": {"title": "Dentist", "start": time.time() + 3600},
                                   "linked": {"home": "HTTP 404"}},
                      "voice": {"state": "idle", "wake": "hey Vesper", "error": None, "exchanges": []}}
        deck = Deck(132, 40, ["--vesper", fake.url], env={"CYBERDECK_VESPER_TOKEN": TOKEN})
        try:
            deck.pump(1.5)
            deck.key("0", 4.0)
            text = deck.text
            self.assertIn("check the print (+1)", text)
            self.assertIn("ntfy · on", text)
            self.assertRegex(text, r"NEXT\s+\d\d:\d\d Dentist")
            self.assertIn("can't read home", text)
            self.assertIn('V to talk · or "hey Vesper"', text)
            self.assertIn("V TALK", text)
            deck.key("v", 1.0)
            self.assertIn("LISTENING", deck.text)
            fake.extra["voice"]["state"] = "idle"
            self.assertIn("math · wiki · time", text)
            deck.key("1", 1.0)                               # alerts pop up on any page
            fake.add("printer", "trident finished printing benchy.gcode.")
            deck.pump(11.0)                                  # off the VESPER page it polls every 10 s
            self.assertIn("┫ VESPER ┣", deck.text)            # the pop-up panel
            self.assertIn("trident finished printing benchy.gcode.", deck.text)
            self.assertNotIn("TIMER COMPLETE", deck.text)
            self.assertIn(b"\x07", deck.raw)                # and the deck beeps
            deck.key("x", 0.5)                               # any key closes it
            deck.key("0", 1.0)
            self.assertIn("!! trident finished printing benchy.gcode.", deck.text)
        finally:
            deck.close()
            fake.close()

    def test_timer_counts_down_and_snoozes(self):
        from test_vesperlink import TOKEN, FakeVesper
        fake = FakeVesper(alerts={"reminders": 1, "push": False, "push_error": None, "last_event_id": 0, "snooze": True,
                                  "next_reminder": {"id": 1, "due": time.time() + 300, "text": "pizza", "kind": "timer"}})
        deck = Deck(132, 40, ["--vesper", fake.url], env={"CYBERDECK_VESPER_TOKEN": TOKEN})
        try:
            deck.pump(1.5)
            deck.key("0", 3.0)
            self.assertRegex(deck.text, r"TIMER\s+4:\d\d pizza")
            fake.add("reminder", "Time's up: pizza timer")
            deck.pump(4.0)
            self.assertIn("[Z] snooze 10 min", deck.text)
            deck.key("z", 1.0)
            self.assertNotIn("[Z] snooze", deck.text)
            self.assertEqual(fake.asked, ["snooze"])
        finally:
            deck.close()
            fake.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
