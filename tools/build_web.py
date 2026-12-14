#!/usr/bin/env python3
"""Assembla il sito statico in _site/ (usato da GitHub Actions per GitHub Pages).

Il sito è autosufficiente: Pyodide, le librerie Python e il pacchetto dxf2pdf
sono serviti dallo stesso dominio, quindi il browser non contatta CDN o PyPI.

    python tools/build_web.py                    # scarica Pyodide (~340 MB, una volta)
    python tools/build_web.py --pyodide DIR      # usa una cartella pyodide già estratta
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

PYODIDE_VERSION = "314.0.8"
PACCHETTI = ["numpy", "pillow", "fonttools", "pyparsing", "typing-extensions"]
ROOT = Path(__file__).resolve().parent.parent
FILE_BASE = ("pyodide.js", "pyodide.mjs", "pyodide.asm.js", "pyodide.asm.mjs", "pyodide.asm.wasm",
             "python_stdlib.zip", "pyodide-lock.json", "package.json")


def versione_ezdxf() -> str:
    for riga in (ROOT / "requirements.txt").read_text().splitlines():
        if riga.strip().lower().startswith("ezdxf=="):
            return riga.split("==")[1].strip()
    raise SystemExit("requirements.txt: manca ezdxf==versione")


def dipendenze(lock: dict, nomi: list[str]) -> list[str]:
    tutti, da_fare = [], list(nomi)
    while da_fare:
        n = da_fare.pop()
        if n not in tutti:
            tutti.append(n)
            da_fare += lock["packages"][n]["depends"]
    return tutti


def scarica_pyodide(dest: Path, cache: Path) -> Path:
    """Estrae dalla release completa di Pyodide solo i file che servono."""
    if (cache / "pyodide-lock.json").exists():
        return cache
    url = f"https://github.com/pyodide/pyodide/releases/download/{PYODIDE_VERSION}/pyodide-{PYODIDE_VERSION}.tar.bz2"
    print("scarico", url)
    cache.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(url) as r, tarfile.open(fileobj=r, mode="r|bz2") as tar:
        for m in tar:
            nome = Path(m.name).name
            pacchetto = nome.split("-")[0].lower().replace("_", "-")
            if m.isfile() and (nome in FILE_BASE or (nome.endswith(".whl") and pacchetto in PACCHETTI)):
                f = tar.extractfile(m)
                (cache / nome).write_bytes(f.read())
    return cache


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pyodide", type=Path, help="cartella con una release di Pyodide già estratta")
    ap.add_argument("--out", type=Path, default=ROOT / "_site")
    a = ap.parse_args()

    src = a.pyodide or scarica_pyodide(a.out, ROOT / ".cache" / f"pyodide-{PYODIDE_VERSION}")
    out = a.out
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(ROOT / "web", out)

    # Pyodide: file base + pacchetti necessari
    py_out = out / "pyodide"
    py_out.mkdir()
    for n in FILE_BASE:
        if (src / n).exists():
            shutil.copy2(src / n, py_out / n)
    lock = json.loads((src / "pyodide-lock.json").read_text())
    nomi = dipendenze(lock, PACCHETTI)
    for n in nomi:
        shutil.copy2(src / lock["packages"][n]["file_name"], py_out)

    # ezdxf (wheel puro Python) da PyPI
    wh = out / "wheels"
    wh.mkdir()
    subprocess.run([sys.executable, "-m", "pip", "download", f"ezdxf=={versione_ezdxf()}", "--no-deps",
                    "--only-binary=:all:", "--platform", "any", "--python-version", "3.14",
                    "-d", str(wh), "-q"], check=True)
    ruote = sorted(f"wheels/{p.name}" for p in wh.glob("*.whl"))

    # pacchetto dxf2pdf
    with zipfile.ZipFile(out / "dxf2pdf.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted((ROOT / "dxf2pdf").rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts:
                z.write(p, p.relative_to(ROOT))

    (out / "pacchetti.json").write_text(json.dumps({"pyodide": nomi, "wheel": ruote}, indent=1))
    mb = sum(p.stat().st_size for p in out.rglob("*") if p.is_file()) / 1e6
    print(f"sito pronto in {out} ({mb:.1f} MB): pacchetti {nomi} + {ruote}")


if __name__ == "__main__":
    main()
