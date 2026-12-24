"""The browser demo: the real deck and VESPER on made-up hardware. Needs a copy of VESPER in ./vesper or next to this
repository. Runs in its own process, because the demo swaps out curses and a few other modules."""
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VESPER = next((d for d in (os.path.join(ROOT, "vesper"), os.path.join(ROOT, "..", "vesper"), os.path.join(ROOT, "..", "Vesper"))
               if os.path.isfile(os.path.join(d, "vesper", "router.py"))), None)

SCRIPT = r"""
import sys, time
import deck_web
demo = deck_web.Demo(COLS, 34, "America/New_York")
app = demo.app

def run(seconds, until=lambda: False):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not until():
        demo.frame()
        time.sleep(0.01)

def text():
    return "\n".join("".join(c for c, _ in row) for row in demo.screen.cells)

def ask(question):
    demo.say(question)
    run(8, lambda: not app.vesper.busy)
    return [m for m in app.vesper.messages if m.who == "ai"][-1].text

run(3, lambda: app.mesh.synced and app.vesper.online)
assert app.mesh.synced and app.vesper.online
for key, page in zip("1234567890", demo.deck.PAGES):
    demo.key(key)
    run(0.1)
    rows = text().splitlines()
    assert demo.deck.PAGES[app.page] == page and all(len(r) == COLS for r in rows), page
demo.key("8")
run(0.1)
assert "ttyACM0" in text() and "ttyUSB0" in text(), "SERIAL lists the ports at any width"
demo.key("0")
assert "Send to Dave" in ask("tell Dave on the mesh I'm on my way")
assert ask("yes") == "Sent to Dave."
assert app.mesh.messages[-1].text == "I'm on my way"
printers = ask("what's printing?")
assert "\n" in printers and "\n" not in "".join(c for row in demo.screen.cells for c, _ in row), "a two-line reply takes two rows"
assert "Timer set" in ask("set a timer for 1 second")
run(4, lambda: app.alarm)
assert app.alarm and app.can_snooze()
print("fine")
"""


@unittest.skipUnless(VESPER, "no copy of VESPER here")
class Demo(unittest.TestCase):
    def play(self, cols):
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, HOME=home, CYBERDECK_MESH_HISTORY=os.path.join(home, "mesh.jsonl"),
                       PYTHONPATH=os.pathsep.join([os.path.join(ROOT, "demo"), os.path.join(ROOT, "UI"), VESPER]))
            r = subprocess.run([sys.executable, "-c", SCRIPT.replace("COLS", str(cols))], env=env, capture_output=True, text=True, timeout=60)
        self.assertTrue(r.stdout.endswith("fine\n"), r.stdout + r.stderr)

    def test_phone_width(self):
        self.play(48)

    def test_desktop_width(self):
        self.play(110)


if __name__ == "__main__":
    unittest.main()
