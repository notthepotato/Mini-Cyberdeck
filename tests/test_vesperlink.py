"""vesperlink.py against a fake VESPER HTTP server: asking, status, and reminders/printer alerts from /events."""
import json
import os
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "UI"))

import vesperlink  # noqa: E402

TOKEN = "t" * 40


class FakeVesper:
    def __init__(self, has_events=True, alerts=None):
        self.events = []
        self.has_events = has_events
        self.alerts = alerts
        self.asked = []
        self.extra = {}                      # more /status keys
        self.voice_posts = []
        self.mesh = []                       # what the deck posted to /mesh
        self.mesh_send = []                  # messages to hand it
        self.mesh_full = False
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, code, body):
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _authed(self):
                return self.headers.get("Authorization") == "Bearer " + TOKEN

            def do_GET(self):
                if self.path == "/health":
                    return self._json(200, {"ok": True, "name": "Vesper"})
                if not self._authed():
                    return self._json(401, {"error": "unauthorized"})
                if self.path == "/status":
                    st = {"name": "Vesper", "brain_mode": "auto", "busy": False, "local_model": "x/qwen:4B",
                          "local_up": True, "model": "haiku", "effort": "low", "notes": 2, "web_search": True,
                          "printers": ["trident"]}
                    st.update(outer.extra)
                    if outer.alerts is not None:
                        st["alerts"] = outer.alerts
                    return self._json(200, st)
                if self.path.startswith("/events") and outer.has_events:
                    after = int(self.path.split("after=")[1]) if "after=" in self.path else 0
                    evs = [e for e in outer.events if e["id"] > after]
                    return self._json(200, {"events": evs, "last": outer.events[-1]["id"] if outer.events else 0})
                return self._json(404, {"error": "not found"})

            def do_POST(self):
                if not self._authed():
                    return self._json(401, {"error": "unauthorized"})
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                if self.path == "/ask":
                    outer.asked.append(body.get("text"))
                    return self._json(200, {"reply": "On it.", "brain": "local", "seconds": 1.2})
                if self.path == "/voice":
                    outer.voice_posts.append(body)
                    outer.extra["voice"]["state"] = "listening"
                    return self._json(200, outer.extra["voice"])
                if self.path == "/mesh" and outer.has_events:
                    outer.mesh.append(body)
                    send, outer.mesh_send = outer.mesh_send, []
                    return self._json(200, {"send": send, "need_full": outer.mesh_full})
                return self._json(404, {})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def add(self, kind, text):
        nid = (self.events[-1]["id"] if self.events else 0) + 1
        self.events.append({"id": nid, "t": time.time(), "kind": kind, "text": text})

    def close(self):
        self.server.shutdown()


class Log:
    def __init__(self):
        self.lines = []

    def add(self, msg, level="info"):
        self.lines.append((msg, level))


class VesperLinkTest(unittest.TestCase):
    def setUp(self):
        os.environ["CYBERDECK_VESPER_TOKEN"] = TOKEN
        self.fake = FakeVesper()
        self.log = Log()
        self.v = vesperlink.VesperLink(self.log, self.fake.url)
        self.assertTrue(self.v.configured)

    def tearDown(self):
        self.fake.close()

    def poll(self):
        self.v._poll_once()

    def alerts(self):
        return [m.text for m in self.v.message_list() if m.who == "alert"]

    def test_ask_and_status(self):
        self.poll()
        self.assertTrue(self.v.online)
        self.assertEqual(self.v.status["brain_mode"], "auto")
        self.assertTrue(self.v.ask("hello"))
        for _ in range(100):
            if not self.v.busy:
                break
            time.sleep(0.02)
        msgs = self.v.message_list()
        self.assertEqual([m.who for m in msgs], ["me", "ai"])
        self.assertEqual(msgs[1].text, "On it.")
        self.assertIn("on-device", msgs[1].meta)

    def test_alerts_from_events(self):
        self.fake.add("reminder", "Reminder: old one")     # from before the deck started
        self.poll()
        self.assertEqual(self.alerts(), [], "the first poll doesn't replay old alerts")
        self.fake.add("reminder", "Reminder: check the print")
        self.fake.add("printer", "trident finished printing benchy.gcode.")
        self.poll()
        self.assertEqual(self.alerts(), ["Reminder: check the print", "trident finished printing benchy.gcode."])
        self.assertEqual(self.v.new_alerts, 2)
        self.assertIn(("vesper: Reminder: check the print", "warn"), self.log.lines)
        self.poll()
        self.assertEqual(len(self.alerts()), 2, "nothing is shown twice")

    def test_vesper_restart_counts_from_one_again(self):
        self.fake.add("reminder", "Reminder: a")
        self.fake.add("reminder", "Reminder: b")
        self.poll()
        self.fake.events = []                                # VESPER restarted
        self.fake.add("reminder", "Reminder: overdue, fired at start")
        self.poll()                                          # notices the restart
        self.poll()                                          # fetches from the start
        self.assertEqual(self.alerts(), ["Reminder: overdue, fired at start"])

    def test_voice(self):
        self.poll()
        self.assertFalse(self.v.talk(), "no voice set up")
        old = {"id": 1, "t": 5.0, "you": "old", "reply": "old", "brain": "local", "seconds": 1.0}
        self.fake.extra["voice"] = {"state": "idle", "wake": None, "error": None, "exchanges": [old]}
        self.poll()
        self.assertEqual(self.v.message_list(), [], "what was said before the deck started isn't replayed")
        self.assertTrue(self.v.talk())
        for _ in range(200):
            if self.v.state() == "LISTENING":
                break
            time.sleep(0.01)
        self.assertEqual((self.v.state(), self.fake.voice_posts), ("LISTENING", [{"action": "listen"}]))
        self.fake.extra["voice"].update(state="idle", exchanges=[old, {
            "id": 2, "t": 9.0, "you": "what time is it?", "reply": "It's 5 PM.", "brain": "instant", "seconds": 0.01}])
        self.poll()
        self.poll()
        self.assertEqual([(m.who, m.text) for m in self.v.message_list()],
                         [("me", "what time is it?"), ("ai", "It's 5 PM.")])
        self.assertEqual(self.v.message_list()[1].meta, "instant · 0.0s · spoken")
        self.assertEqual(self.v.state(), "ONLINE")

    def test_older_vesper_without_events(self):
        self.fake.has_events = False
        self.poll()
        self.poll()
        self.assertTrue(self.v.online)
        self.assertEqual(self.alerts(), [])


class MeshSync(unittest.TestCase):
    """The deck shows VESPER the mesh and sends what VESPER hands it, against the fake node."""

    def setUp(self):
        from fake_node import FakeNode
        import meshlink
        os.environ["CYBERDECK_VESPER_TOKEN"] = TOKEN
        self.fake = FakeVesper()
        self.node = FakeNode()
        self.mesh = meshlink.MeshLink()
        self.v = vesperlink.VesperLink(Log(), self.fake.url)
        self.v.online = True
        self.mesh.connect(self.node.path)
        self.until(lambda: self.mesh.synced and self.mesh.message_list())

    def tearDown(self):
        self.mesh.close()
        self.node.stop = True
        self.fake.close()

    def until(self, cond):
        end = time.time() + 5
        while not cond():
            self.assertLess(time.time(), end, "timed out")
            time.sleep(0.02)

    def sync(self, looking=False):
        n = len(self.fake.mesh)
        self.v._mesh_next = 0.0
        self.v.mesh_sync(self.mesh, looking)
        self.until(lambda: len(self.fake.mesh) > n and not self.v._mesh_busy)
        return self.fake.mesh[-1]

    def test_picture_then_only_changes(self):
        p = self.sync()
        self.assertTrue(p["connected"])
        self.assertEqual({n["long"] for n in p["nodes"]}, {"Peer node", "Far node"})
        self.assertEqual((p["messages"][-1]["text"], p["read_t"]), ("hello deck ☕", 0.0))
        self.assertTrue(self.sync()["same"])
        self.assertEqual(self.sync(looking=True)["read_t"], self.mesh.message_list()[-1].t)
        self.fake.mesh_full = True                           # VESPER restarted
        self.assertTrue(self.sync(looking=True)["same"])
        self.assertIn("nodes", self.sync(looking=True))

    def test_sends_what_vesper_hands_over_once(self):
        self.fake.mesh_send = [{"id": 7, "to": 0x0BADF00D, "text": "on my way"}]
        self.sync()
        p = self.sync()                                     # sends it, and reports back at once
        self.assertEqual(p["results"], [{"id": 7, "ok": True, "error": ""}])
        self.assertEqual(self.sync()["results"], [])
        sent = [m for m in self.mesh.message_list() if m.mine]
        self.assertEqual([(m.to, m.text) for m in sent], [(0x0BADF00D, "on my way")])

    def test_unplugged_reports_a_failure(self):
        self.fake.mesh_send = [{"id": 8, "to": 0x0BADF00D, "text": "x"}, {"junk": 1}]
        self.sync()
        self.mesh.close()
        p = self.sync()
        self.assertFalse(p["connected"])
        self.assertEqual((p["results"][0]["id"], p["results"][0]["ok"]), (8, False))

    def test_older_vesper_is_left_alone(self):
        self.fake.has_events = False
        self.v.mesh_sync(self.mesh)
        self.until(lambda: not self.v._mesh_busy)
        self.assertGreater(self.v._mesh_next, time.monotonic() + 30)


if __name__ == "__main__":
    unittest.main(verbosity=2)
