"""Test di base con DXF generati al volo (nessun disegno reale nella repo).

    python tests/test_core.py
"""
import sys
import tempfile
from pathlib import Path

import ezdxf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from dxf2pdf import Opzioni, analizza, componi_pdf, converti, scegli_pagine  # noqa: E402
from dxf2pdf.sessione import Sessione  # noqa: E402


def _contenuto(msp, x0, y0, w, h, n):
    msp.add_line((x0 + 20, y0 + h - 30), (x0 + w - 20, y0 + h - 30), dxfattribs={"color": 1})
    for i in range(5):
        x = x0 + 40 + i * (w - 80) / 4
        msp.add_line((x, y0 + h - 30), (x, y0 + 60))
        msp.add_circle((x, y0 + h / 2), 6)
        # riquadro piccolo con proporzioni da foglio: non deve diventare una pagina
        msp.add_lwpolyline([(x - 7, y0 + 100), (x + 7, y0 + 100), (x + 7, y0 + 110), (x - 7, y0 + 110)], close=True)
        msp.add_text(f"K{n}{i}", height=3.5).set_placement((x + 8, y0 + h / 2))
    msp.add_text(f"PAGINA {n}", height=12).set_placement((x0 + 30, y0 + h - 60))


def dxf_polilinee() -> ezdxf.document.Drawing:
    """6 fogli A3 in griglia 3x2: cornici a polilinea (con cornice interna) e una a 4 linee."""
    doc = ezdxf.new("R2010", units=4)
    msp = doc.modelspace()
    n = 1
    for riga in range(2):
        for col in range(3):
            x0, y0, w, h = col * 470, -riga * 347, 420, 297
            if n == 5:
                pts = [(x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h)]
                for a, b in zip(pts, pts[1:] + pts[:1]):
                    msp.add_line(a, b)
            else:
                msp.add_lwpolyline([(x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h)], close=True)
                msp.add_lwpolyline([(x0 + 10, y0 + 10), (x0 + w - 10, y0 + 10),
                                    (x0 + w - 10, y0 + h - 10), (x0 + 10, y0 + h - 10)], close=True)
            _contenuto(msp, x0, y0, w, h, n)
            n += 1
    return doc


def dxf_blocchi() -> ezdxf.document.Drawing:
    """3 fogli A3 come blocco + 1 foglio A4 verticale."""
    doc = ezdxf.new("R2010", units=4)
    msp = doc.modelspace()
    b = doc.blocks.new("CARTIGLIO_A3")
    b.add_lwpolyline([(0, 0), (420, 0), (420, 297), (0, 297)], close=True)
    for i in range(3):
        msp.add_blockref("CARTIGLIO_A3", (i * 500, 0))
        _contenuto(msp, i * 500, 0, 420, 297, i + 1)
    b4 = doc.blocks.new("CARTIGLIO_A4")
    b4.add_lwpolyline([(0, 0), (210, 0), (210, 297), (0, 297)], close=True)
    msp.add_blockref("CARTIGLIO_A4", (1500, 0))
    _contenuto(msp, 1500, 0, 210, 297, 4)
    return doc


def _pdf(doc, op=None):
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "t.dxf"
        doc.saveas(f)
        return converti(f, op or Opzioni(), log=lambda s: None)


def test_polilinee():
    pdf, n = _pdf(dxf_polilinee())
    assert n == 6, n
    assert pdf.startswith(b"%PDF-") and pdf.rstrip().endswith(b"%%EOF")
    assert pdf.count(b"/Type /Page ") == 6


def test_blocchi_e_formati():
    pdf, n = _pdf(dxf_blocchi())
    assert n == 4, n
    assert pdf.count(b"/MediaBox [0 0 1190.551 841.89]") == 3   # A3 orizzontale
    assert pdf.count(b"/MediaBox [0 0 595.276 841.89]") == 1    # A4 verticale


def test_bytes_e_controllo():
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "t.dxf"
        dxf_blocchi().saveas(f)
        pdf, n = converti(f.read_bytes(), Opzioni(controllo=True, formato="A4"), log=lambda s: None)
    assert n == 4 and pdf.count(b"/Type /Page ") == 5


def test_blocco_per_nome():
    _, n = _pdf(dxf_blocchi(), Opzioni(blocco="cartiglio_a3"))
    assert n == 3, n


def test_riordino_e_anteprime():
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "t.dxf"
        dxf_blocchi().saveas(f)
        pagine = analizza(f, Opzioni(), log=lambda s: None, anteprime=True)
        assert [p.indice for p in pagine] == [1, 2, 3, 4]
        assert all(p.svg.startswith("<svg") for p in pagine)
        pdf = componi_pdf(pagine, [4, 2])           # solo due pagine, in ordine inverso
        assert pdf.count(b"/Type /Page ") == 2
        i_a4 = pdf.index(b"/MediaBox [0 0 595.276 841.89]")
        i_a3 = pdf.index(b"/MediaBox [0 0 1190.551 841.89]")
        assert i_a4 < i_a3                          # la pagina 4 (A4) viene prima
        s = Sessione()
        info = s.analizza("x", f.read_bytes(), "t.dxf", {"formato": "A3", "sconosciuta": 1}, log=lambda t: None)
        assert len(info) == 4 and info[3]["formato"] == "A3"
        assert s.pdf("x", [3, 1], "t").count(b"/Type /Page ") == 2


def test_scegli_pagine():
    assert scegli_pagine("3,1,2,5-7", 7) == [3, 1, 2, 5, 6, 7]
    assert scegli_pagine("4-2", 4) == [4, 3, 2]
    try:
        scegli_pagine("9", 4)
        raise AssertionError("doveva fallire")
    except ValueError:
        pass


if __name__ == "__main__":
    for nome, fn in list(globals().items()):
        if nome.startswith("test_"):
            fn()
            print("ok", nome)
