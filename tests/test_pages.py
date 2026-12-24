"""The parts behind the TERM, SERIAL, PTEST and tab-bar code, without a screen: real shells, a pseudo-terminal as
the serial device, and made-up network interfaces."""
import curses
import os
import pty
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "UI"))
import cyberdeck as cd  # noqa: E402


def until(cond, timeout=6.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


class Console(unittest.TestCase):
    def setUp(self):
        self.con = cd.Console()

    def out(self, cmd):
        self.con.lines.clear()
        self.con.run(cmd)
        self.assertTrue(until(lambda: not self.con.running))
        return [t for t, _ in self.con.lines]

    def test_cd_sticks_and_goes_back(self):
        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            home = self.con.cwd
            self.out(f"cd {d}")
            self.assertIn(d, self.out("pwd"))
            self.out("cd -")
            self.assertEqual(self.con.cwd, home)

    def test_cd_in_a_longer_command_is_the_shells(self):
        home = self.con.cwd
        self.assertIn("/", self.out("cd / && pwd"))
        self.assertEqual(self.con.cwd, home)

    def test_kill_reaches_a_background_child(self):
        self.con.run("sleep 60 & echo started")
        self.assertTrue(until(lambda: ("started", "out") in self.con.lines))
        time.sleep(0.2)                     # the shell itself is gone now
        self.con.kill()
        self.assertTrue(until(lambda: not self.con.running), "K must free the console")

    def test_kill_a_command_that_ignores_ctrl_c(self):
        self.con.run("trap '' INT TERM; echo ready; while :; do sleep 0.1; done")
        self.assertTrue(until(lambda: ("ready", "out") in self.con.lines))
        self.con.kill()
        self.assertTrue(until(lambda: not self.con.running))


class Serial(unittest.TestCase):
    def setUp(self):
        self.master, slave = pty.openpty()
        self.port = os.ttyname(slave)
        self.link = cd.SerialLink(cd.EventLog())
        self.assertTrue(self.link.connect(self.port))
        os.close(slave)
        self.addCleanup(self.link.close)

    def test_both_ways_then_unplugged(self):
        os.write(self.master, b"hello\r\n")
        self.assertTrue(until(lambda: ("hello", "rx") in self.link.lines))
        self.link.send("hi")
        self.assertEqual(os.read(self.master, 100), b"hi\r\n")
        os.close(self.master)
        self.assertTrue(until(lambda: not self.link.connected), "an unplugged device must not stay LIVE")
        self.assertIn("unplugged", self.link.error)
        self.link.send("anyone?")            # says so instead of failing

    def test_long_line_arrives_whole(self):
        self.addCleanup(os.close, self.master)
        text = "x" * 20000
        got = bytearray()

        def read():
            while len(got) < len(text) + 2:
                got.extend(os.read(self.master, 4096))
        t = cd.threading.Thread(target=read, daemon=True)
        t.start()
        self.link.send(text)
        t.join(5)
        self.assertEqual(len(got), len(text) + 2)


class Scan(unittest.TestCase):
    def test_lan_before_docker(self):
        nets = [("docker0", "172.17.0.1/16"), ("wlan0", "192.168.1.7/24")]
        self.assertEqual(cd.primary_first(nets)[0][0], "wlan0")

    def test_ping_sweep_stays_in_the_subnet(self):
        asked = []
        with mock.patch.object(cd, "run_cmd", lambda a, timeout=3: asked.append(a[-1])), \
                mock.patch.object(cd.shutil, "which", lambda n: "/bin/" + n):
            cd.Recon(cd.EventLog())._ping_sweep("192.168.1.130/29")
        self.assertEqual(sorted(asked), [f"192.168.1.{n}" for n in range(129, 135)])

    def test_failed_arp_scan_falls_back_to_ping(self):
        r = cd.Recon(cd.EventLog())
        with mock.patch.object(cd.shutil, "which", lambda n: None if n == "nmap" else "/bin/" + n), \
                mock.patch.object(cd, "run_cmd", lambda a, timeout=3: None if a[0] == "arp-scan" else ""):
            self.assertEqual(len(r._discover("10.0.0.1/30")), 2)


class Tabs(unittest.TestCase):
    def test_tap_with_a_margin(self):
        app = types.SimpleNamespace(P=types.SimpleNamespace(oy=2, ox=2), overlay=None, page=0, tab_hits=[(10, 16, 3)])
        for y, page in ((2, 3), (3, 3), (5, 0)):
            app.page = 0
            with mock.patch.object(curses, "getmouse", lambda: (0, 12, y, 0, curses.BUTTON1_CLICKED)):
                cd.App.handle_mouse(app)
            self.assertEqual(app.page, page)


if __name__ == "__main__":
    unittest.main()
