#!/usr/bin/env python3
"""Puts the browser demo together: python3 demo/build.py --vesper ../vesper --pyodide DIR --out DIR

--pyodide is an unpacked `npm pack pyodide@0.28.3`. --tzdata is the tzdata wheel from PyPI, for time zones.
"""
import argparse
import pathlib
import shutil
import zipfile

HERE = pathlib.Path(__file__).resolve().parent
RUNTIME = ("pyodide.js", "pyodide.asm.js", "pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json")

p = argparse.ArgumentParser(description=__doc__)
p.add_argument("--vesper", type=pathlib.Path, default=HERE.parent.parent / "vesper")
p.add_argument("--pyodide", type=pathlib.Path, required=True)
p.add_argument("--tzdata", type=pathlib.Path, required=True)
p.add_argument("--out", type=pathlib.Path, required=True)
a = p.parse_args()

(a.out / "py").mkdir(parents=True, exist_ok=True)
for name in RUNTIME:
    shutil.copyfile(a.pyodide / name, a.out / "py" / name)
shutil.copyfile(HERE / "index.html", a.out / "index.html")
with zipfile.ZipFile(a.out / "app.zip", "w", zipfile.ZIP_DEFLATED) as z:
    def add(path, name):
        z.writestr(zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)), path.read_bytes(), zipfile.ZIP_DEFLATED)   # same input, same zip
    add(HERE / "deck_web.py", "deck_web.py")
    for name in ("cyberdeck", "meshlink", "vesperlink"):
        add(HERE.parent / "UI" / f"{name}.py", f"{name}.py")
    for f in sorted((a.vesper / "vesper").glob("*.py")):
        add(f, f"vesper/{f.name}")
    with zipfile.ZipFile(a.tzdata) as tz:
        for name in sorted(tz.namelist()):
            if name.startswith("tzdata/") and not name.endswith("/"):
                z.writestr(zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)), tz.read(name), zipfile.ZIP_DEFLATED)
print(f"{sum(f.stat().st_size for f in a.out.rglob('*') if f.is_file()) / 1e6:.1f} MB in {a.out}")
