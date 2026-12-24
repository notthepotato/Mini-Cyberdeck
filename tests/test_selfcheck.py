"""cyberdeck --check against pretend hardware, working and broken."""
import io
import os
import pty
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "UI")]
import selfcheck as sc  # noqa: E402
from fake_node import FakeNode  # noqa: E402


def report():
    return sc.Report(io.StringIO())


class Parts(unittest.TestCase):
    def deck(self, **kw):
        base = {"model": "Pi 5", "os_name": "OS", "arch": "aarch64", "mem": {"MemTotal": 8e6, "MemAvailable": 4e6},
                "disk": types.SimpleNamespace(free=50e9), "temp": 50.0, "throttled": 0}
        r = report()
        with mock.patch.object(sc.cd, "SysMon", lambda: types.SimpleNamespace(**{**base, **kw})):
            sc.check_deck(r)
        return dict((w, lv) for lv, w in r.rows)

    def test_deck(self):
        self.assertEqual(set(self.deck().values()), {"ok"})
        self.assertEqual(self.deck(throttled=0x1)["Power"], "fix")
        self.assertEqual(self.deck(throttled=0x10000)["Power"], "look")
        self.assertEqual(self.deck(temp=85.0)["Temperature"], "fix")
        self.assertEqual(self.deck(disk=types.SimpleNamespace(free=1e8))["Storage"], "fix")

    def fan(self, pulses, hz=100):
        t = types.SimpleNamespace(online=True, error=None, total_pulses=pulses, rpm=hz * 30, update=lambda: None, close=lambda: None)
        r = report()
        with mock.patch.object(sc.cd, "Tach", lambda pin, ppr: t):
            sc.check_fan(r, 2, 2, False, seconds=0.1)
        return r.rows[0][0]

    def test_fan(self):
        self.assertEqual((self.fan(300), self.fan(0), self.fan(9000, 5000)), ("ok", "fix", "look"))
        r = report()
        sc.check_fan(r, 2, 2, True)
        self.assertEqual(r.rows[0][0], "off")          # CYBERDECK is open: skipped, not failed

    def test_tbeam_answers(self):
        node = FakeNode(version="1.3.0")
        self.addCleanup(setattr, node, "stop", True)
        r = report()
        sc.check_mesh(r, node.path, False)
        self.assertEqual(r.rows, [("ok", "T-Beam"), ("ok", "MeshBoost")])
        self.assertIn("battery 87%", r.out.getvalue())
        self.assertFalse([t for t in node.received if t.WhichOneof("payload_variant") == "packet"
                          and t.packet.decoded.portnum != 300], "nothing goes on the air")

    def test_tbeam_silent_or_missing(self):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        r = report()
        sc.check_mesh(r, os.ttyname(slave), False, seconds=0.5)
        os.close(slave)
        self.assertEqual(r.rows, [("fix", "T-Beam")])
        with mock.patch.object(sc.cd, "list_serial_ports", lambda: []):
            for target, level in (("auto", "fix"), ("", "off")):
                r = report()
                sc.check_mesh(r, target, False)
                self.assertEqual(r.rows, [(level, "T-Beam")])


class Vesper(unittest.TestCase):
    STATUS = {"brain_mode": "auto", "local_model": "x:4B", "local_up": True, "alerts": {"push": True, "push_error": None},
              "calendar": {"linked": {"home": "ok", "work": "HTTP 404"}}, "voice": {"state": "idle", "wake": "hey Vesper", "error": None}}

    def run_check(self, status=None, clock=None, speed=5.0, cards="card 1: Jabra [Jabra SPEAK], device 0: USB"):
        def get(url, token="", body=None, timeout=10):
            if url.endswith("/status"):
                return {**self.STATUS, **(status or {})}
            if url.endswith("/ask"):
                return {"reply": "It's " + time.strftime("%-I:%M %p", time.localtime(time.time() + (clock or 0))) + ".", "brain": "instant"}
            return {"eval_count": 40, "eval_duration": 40 / speed * 1e9}
        r = report()
        with tempfile.TemporaryDirectory() as d, mock.patch.object(sc, "get", get), \
                mock.patch.object(sc.cd, "run_cmd", lambda a, timeout=3: cards):
            with open(os.path.join(d, ".env"), "w") as f:
                f.write("VESPER_TOKEN=secret-token\nCLAUDE_CODE_OAUTH_TOKEN=secret-login\nVESPER_TIMEZONE=America/Denver\n"
                        "VESPER_HOME_LABEL=Home\nVESPER_PRINTERS=trident=http://127.0.0.1:9\n")
            sc.check_vesper(r, d)
        text = r.out.getvalue()
        self.assertNotIn("secret", text)               # people paste this output into chats
        return {w: lv for lv, w in r.rows}, text

    def test_all_good(self):
        rows, text = self.run_check()
        self.assertNotIn("fix", rows.values(), text)
        self.assertEqual((rows["Answers"], rows["Local model"], rows["Voice"], rows["Printer"]), ("ok", "ok", "ok", "off"))
        self.assertIn("work: HTTP 404", text)

    def test_wrong_time_zone(self):
        rows, text = self.run_check(clock=-3 * 3600)
        self.assertEqual(rows["VESPER's clock"], "fix")
        self.assertIn("VESPER_TIMEZONE=, now America/Denver", text)

    def test_model_trouble(self):
        self.assertEqual(self.run_check(speed=1.0)[0]["Local model"], "look")
        self.assertEqual(self.run_check({"local_up": False, "local_error": "Ollama isn't running"})[0]["Local model"], "fix")

    def test_voice_trouble(self):
        self.assertEqual(self.run_check(cards="")[0]["Voice"], "fix")
        self.assertEqual(self.run_check({"voice": None}, cards="")[0]["Voice"], "off")

    def test_not_running(self):
        r = report()
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, ".env"), "w") as f:
                f.write("VESPER_TOKEN=x\nVESPER_PORT=9\n")
            sc.check_vesper(r, d)
        self.assertEqual(r.rows, [("fix", "VESPER")])
        self.assertIn("isn't running", r.out.getvalue())


class Whole(unittest.TestCase):
    def test_one_crash_does_not_hide_the_rest(self):
        out = io.StringIO()
        with mock.patch.object(sc, "check_network", side_effect=RuntimeError("boom")), mock.patch.object(sc, "check_fan"), \
                mock.patch.object(sc, "check_mesh") as mesh, mock.patch.object(sc, "check_vesper") as vesper:
            self.assertEqual(sc.main([], out), 1)
        self.assertTrue(mesh.called and vesper.called)
        self.assertIn("boom", out.getvalue())

    def test_minutes_apart(self):
        self.assertEqual((sc.minutes_apart("11:59 PM", "12:01 AM"), sc.minutes_apart("9:00 AM", "12:00 PM")), (2, 180))


if __name__ == "__main__":
    unittest.main()
