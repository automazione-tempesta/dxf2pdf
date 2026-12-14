"""Motore di dxf2pdf: trova i fogli nel model space e li impagina in PDF.

Python puro (ezdxf + numpy): lo usano sia il programma desktop sia la
versione web (Pyodide).
"""
from __future__ import annotations

import fnmatch
import io
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import ezdxf
from ezdxf import bbox, recover
from ezdxf.addons.drawing import Frontend, RenderContext, layout, recorder
from ezdxf.addons.drawing.config import BackgroundPolicy, ColorPolicy, Configuration
from ezdxf.enums import TextEntityAlignment
from ezdxf.math import BoundingBox2d, Vec2

from .pdf import PdfDocument, render_page

__all__ = ["Opzioni", "Pagina", "analizza", "componi_pdf", "converti", "scegli_pagine",
           "trova_cornici", "ordina", "carica_font"]

FORMATI = {"A4": (297.0, 210.0), "A3": (420.0, 297.0)}  # mm, orizzontale
SQRT2 = math.sqrt(2.0)
UNITA_MM = {0: 1.0, 1: 25.4, 2: 304.8, 4: 1.0, 5: 10.0, 6: 1000.0}  # $INSUNITS -> mm
CARTELLA_FONT = Path(__file__).resolve().parent / "fonts"

Log = Callable[[str], None]


@dataclass
class Opzioni:
    formato: str = "auto"          # auto | A4 | A3
    margine: float = 5.0           # mm
    bianco_nero: bool = True
    ordine: str = "righe"          # righe | colonne
    blocco: str | None = None      # nome blocco cornice, accetta * e ?
    layer: str | None = None       # solo cornici su questo layer
    qualsiasi_rapporto: bool = False
    controllo: bool = False        # aggiunge in testa una pagina con le cornici numerate


# --------------------------------------------------------------------------- #
#  Rettangoli e ricerca delle cornici
# --------------------------------------------------------------------------- #
@dataclass
class Rett:
    x0: float
    y0: float
    x1: float
    y1: float
    origine: str = ""

    @property
    def w(self): return self.x1 - self.x0
    @property
    def h(self): return self.y1 - self.y0
    @property
    def area(self): return self.w * self.h
    @property
    def cx(self): return (self.x0 + self.x1) / 2
    @property
    def cy(self): return (self.y0 + self.y1) / 2

    def contiene(self, o: "Rett", tol: float) -> bool:
        return (o.x0 >= self.x0 - tol and o.y0 >= self.y0 - tol and
                o.x1 <= self.x1 + tol and o.y1 <= self.y1 + tol)


def _rett_da_punti(pts, origine) -> Rett | None:
    pts = [Vec2(p[0], p[1]) for p in pts]
    if len(pts) == 5 and pts[0].isclose(pts[4], abs_tol=1e-6):
        pts = pts[:4]
    if len(pts) != 4:
        return None
    xs = sorted(p.x for p in pts)
    ys = sorted(p.y for p in pts)
    w, h = xs[3] - xs[0], ys[3] - ys[0]
    if w <= 0 or h <= 0:
        return None
    tol = max(w, h) * 1e-4
    for p in pts:
        if not ((abs(p.x - xs[0]) < tol or abs(p.x - xs[3]) < tol) and
                (abs(p.y - ys[0]) < tol or abs(p.y - ys[3]) < tol)):
            return None
    return Rett(xs[0], ys[0], xs[3], ys[3], origine)


def _rett_da_linee(linee_h, linee_v, min_lato) -> list[Rett]:
    """Cornici disegnate con 4 LINE sciolte (DXF "esplosi")."""
    def k(v):
        return round(v, 1)
    vert: dict = {}
    for x, ya, yb in linee_v:
        vert.setdefault((k(ya), k(yb)), set()).add(k(x))
    oriz: dict = {}
    for y, xa, xb in linee_h:
        if xb - xa >= min_lato:
            oriz.setdefault((k(xa), k(xb)), []).append(y)
    out = []
    for (xa, xb), ys in oriz.items():
        ys = sorted(set(k(y) for y in ys))
        if len(ys) < 2 or len(ys) > 200:
            continue
        for i in range(len(ys)):
            for j in range(i + 1, len(ys)):
                xs_v = vert.get((ys[i], ys[j]))
                if xs_v and xa in xs_v and xb in xs_v:
                    out.append(Rett(xa, ys[i], xb, ys[j], "linee"))
    return out


def trova_cornici(msp, op: Opzioni) -> list[Rett]:
    cand: list[Rett] = []
    linee_h, linee_v = [], []
    for e in msp:
        t = e.dxftype()
        if op.layer and e.dxf.get("layer", "0").lower() != op.layer.lower():
            continue
        if t == "INSERT":
            nome = e.dxf.name
            if op.blocco and not fnmatch.fnmatch(nome.lower(), op.blocco.lower()):
                continue
            try:
                b = bbox.extents([e], fast=True)
            except Exception:
                continue
            if b.has_data and b.size.x > 0 and b.size.y > 0:
                cand.append(Rett(b.extmin.x, b.extmin.y, b.extmax.x, b.extmax.y, f"blocco {nome}"))
        elif op.blocco:
            continue
        elif t == "LWPOLYLINE":
            if any(abs(b[0]) > 1e-9 for b in e.get_points("b")):
                continue
            pts = list(e.vertices())
            if e.closed or len(pts) == 5:
                r = _rett_da_punti(pts, "polilinea")
                if r:
                    cand.append(r)
        elif t == "POLYLINE" and e.is_2d_polyline:
            r = _rett_da_punti([v.dxf.location for v in e.vertices], "polilinea")
            if r:
                cand.append(r)
        elif t == "LINE":
            s, f = e.dxf.start, e.dxf.end
            if abs(s.y - f.y) < 1e-6 and abs(s.x - f.x) > 0:
                linee_h.append((s.y, min(s.x, f.x), max(s.x, f.x)))
            elif abs(s.x - f.x) < 1e-6 and abs(s.y - f.y) > 0:
                linee_v.append((s.x, min(s.y, f.y), max(s.y, f.y)))

    if not op.blocco and linee_h and linee_v:
        lungh = max(b - a for _, a, b in linee_h)
        cand += _rett_da_linee(linee_h, linee_v, lungh * 0.3)

    if not op.qualsiasi_rapporto and not op.blocco:  # proporzioni da foglio serie A
        cand = [r for r in cand if abs(max(r.w, r.h) / min(r.w, r.h) - SQRT2) / SQRT2 <= 0.04]
    if not cand:
        return []
    amax = max(r.area for r in cand)
    cand = [r for r in cand if r.area >= 0.2 * amax]   # via i riquadri piccoli
    tol = max(max(r.w, r.h) for r in cand) * 0.002
    cand.sort(key=lambda r: -r.area)
    tenuti: list[Rett] = []
    for r in cand:                                      # tiene la cornice più esterna
        if not any(t.contiene(r, tol) for t in tenuti):
            tenuti.append(r)
    return tenuti


def _raggruppa(items, key, tol):
    gruppi: list[list] = []
    for r in sorted(items, key=key):
        if gruppi and abs(key(r) - key(gruppi[-1][-1])) <= tol:
            gruppi[-1].append(r)
        else:
            gruppi.append([r])
    return gruppi


def ordina(cornici: list[Rett], per: str = "righe") -> list[Rett]:
    if not cornici:
        return []
    if per == "colonne":
        passo = sorted(r.w for r in cornici)[len(cornici) // 2] / 2
        gruppi = _raggruppa(cornici, key=lambda r: r.cx, tol=passo)
        gruppi.sort(key=lambda g: min(r.cx for r in g))
        return [r for g in gruppi for r in sorted(g, key=lambda r: -r.cy)]
    passo = sorted(r.h for r in cornici)[len(cornici) // 2] / 2
    gruppi = _raggruppa(cornici, key=lambda r: r.cy, tol=passo)
    gruppi.sort(key=lambda g: -max(r.cy for r in g))
    return [r for g in gruppi for r in sorted(g, key=lambda r: r.cx)]


# --------------------------------------------------------------------------- #
#  Font
# --------------------------------------------------------------------------- #
_cartelle_lette: set = set()


def carica_font(cartelle=()) -> None:
    """Aggiunge a ezdxf i font della cartella 'fonts' del pacchetto e di quelle indicate."""
    from ezdxf.fonts import fonts
    for c in [CARTELLA_FONT, *map(Path, cartelle)]:
        c = Path(c).resolve()
        if c.is_dir() and c not in _cartelle_lette:
            fonts.font_manager.scan_folder(c)
            fonts.font_manager._fallback_font_name = ""   # ricalcola il font di riserva
            _cartelle_lette.add(c)


def sostituisci_font(doc, log: Log) -> None:
    """Font CAD mancanti (txt.shx, Solid Edge ISO...) -> standard.lff (ISO 3098)."""
    from ezdxf.fonts import fonts
    fm = fonts.font_manager
    lff = "standard.lff" if fm.has_font("standard.lff") else None
    for s in doc.styles:
        font = (s.dxf.get("font", "") or "").strip()
        famiglia = ""
        try:
            famiglia = s.get_extended_font_data()[0]
        except Exception:
            pass
        nuovo = None
        if font.lower().endswith((".shx", ".shp")) or (font and "." not in font):
            if not fm.has_font(font if "." in font else font + ".shx"):
                alt = fonts.map_shx_to_lff(font)
                nuovo = alt if fm.has_font(alt) else lff
        elif not font and famiglia:
            if fm.find_best_match(family=famiglia) is None and "iso" in famiglia.lower():
                nuovo = lff
        if nuovo:
            s.dxf.font = nuovo
            if s.has_xdata("ACAD"):
                s.discard_xdata("ACAD")
            log(f"  font '{font or famiglia}' non trovato -> {nuovo}")


# --------------------------------------------------------------------------- #
#  Conversione
# --------------------------------------------------------------------------- #
def _leggi(sorgente) -> "ezdxf.document.Drawing":
    if isinstance(sorgente, (bytes, bytearray, memoryview)):
        doc, _ = recover.read(io.BytesIO(bytes(sorgente)))
    else:
        doc, _ = recover.readfile(str(sorgente))
    return doc


def _formato(r: Rett, formato: str, mm_u: float):
    lungo_mm = max(r.w, r.h) * mm_u
    if formato == "auto":
        formato = "A4" if lungo_mm <= FORMATI["A4"][0] * 1.05 else "A3"
    L, C = FORMATI[formato]
    return (formato, L, C) if r.w >= r.h else (formato, C, L)


@dataclass
class Pagina:
    """Una pagina pronta: contenuto PDF già generato e anteprima SVG."""
    indice: int                 # posizione nell'ordine automatico (1, 2, ...); 0 = pagina di controllo
    formato: str
    larghezza_mm: float
    altezza_mm: float
    scala: float
    pdf: object                 # PdfPageBackend
    svg: str | None = None

    def info(self) -> dict:
        return {"indice": self.indice, "formato": self.formato, "larghezza_mm": round(self.larghezza_mm, 1),
                "altezza_mm": round(self.altezza_mm, 1), "scala": round(self.scala, 3), "svg": self.svg}


def analizza(sorgente, op: Opzioni | None = None, nome: str = "", log: Log = print,
             cartelle_font=(), anteprime: bool = False) -> list[Pagina]:
    """Legge il DXF (percorso o bytes), trova i fogli e prepara le pagine nell'ordine
    automatico. Con `anteprime=True` genera anche l'SVG di ogni pagina."""
    op = op or Opzioni()
    nome = nome or (Path(sorgente).name if not isinstance(sorgente, (bytes, bytearray, memoryview)) else "disegno.dxf")
    log(f"== {nome}")
    carica_font(cartelle_font)
    doc = _leggi(sorgente)
    msp = doc.modelspace()
    mm_u = UNITA_MM.get(doc.header.get("$INSUNITS", 0), 1.0)

    cornici = ordina(trova_cornici(msp, op), op.ordine)
    if not cornici:
        log("  Nessuna cornice trovata: prova a indicare il nome del blocco del cartiglio,\n"
            "  il layer della cornice, o ad accettare qualsiasi proporzione.")
        return []
    if not 100 <= max(cornici[0].w, cornici[0].h) * mm_u <= 1500:
        mm_u = 1.0  # unità dichiarate male: si assume mm
    log(f"  {len(cornici)} pagine ({cornici[0].origine}, "
        f"{cornici[0].w * mm_u:.0f}x{cornici[0].h * mm_u:.0f} mm)")
    sostituisci_font(doc, log)

    cfg = Configuration(background_policy=BackgroundPolicy.WHITE,
                        color_policy=ColorPolicy.BLACK if op.bianco_nero else ColorPolicy.COLOR)
    log("  lettura del disegno...")
    rec = recorder.Recorder()
    Frontend(RenderContext(doc), rec, config=cfg).draw_layout(msp, finalize=True)
    player = rec.player()

    pagine: list[Pagina] = []
    if op.controllo:
        be, svg = _pagina_controllo(doc, msp, cornici, anteprime)
        pagine.append(Pagina(0, "A3", 420, 297, 0.0, be, svg))
    margini = layout.Margins(op.margine, op.margine, op.margine, op.margine)
    for n, r in enumerate(cornici, 1):
        fmt, pw, ph = _formato(r, op.formato, mm_u)
        eps = max(r.w, r.h) * 0.0005
        box = BoundingBox2d([(r.x0 - eps, r.y0 - eps), (r.x1 + eps, r.y1 + eps)])
        p = player.copy()
        p.crop_rect(box.extmin, box.extmax, max(r.w, r.h) / 5000)
        be, svg = render_page(p, layout.Page(pw, ph, layout.Units.mm, margins=margini), box, anteprima=anteprime)
        scala = min((pw - 2 * op.margine) / (r.w * mm_u), (ph - 2 * op.margine) / (r.h * mm_u))
        pagine.append(Pagina(n, fmt, pw, ph, scala, be, svg))
        log(f"  pag. {n:>3}/{len(cornici)}: {fmt} {'orizz.' if pw > ph else 'vert.'}  scala {scala:.3f}")
    return pagine


def componi_pdf(pagine: list[Pagina], ordine: list[int] | None = None, titolo: str = "") -> bytes:
    """PDF con le pagine nell'ordine indicato (lista di `Pagina.indice`; quelle non
    elencate vengono escluse). Senza `ordine` usa l'ordine automatico."""
    per_indice = {p.indice: p for p in pagine}
    scelte = pagine if ordine is None else [per_indice[i] for i in ordine]
    pdf = PdfDocument()
    for p in scelte:
        pdf.add_page(p.pdf)
    return pdf.tobytes(title=titolo)


def scegli_pagine(testo: str, n: int) -> list[int]:
    """'3,1,2,5-7' -> [3, 1, 2, 5, 6, 7] (pagine dell'ordine automatico, da 1 a n)."""
    out: list[int] = []
    for parte in testo.replace(" ", "").split(","):
        if not parte:
            continue
        if "-" in parte:
            a, b = (int(x) for x in parte.split("-", 1))
            out += list(range(a, b + 1)) if a <= b else list(range(a, b - 1, -1))
        else:
            out.append(int(parte))
    for i in out:
        if not 1 <= i <= n:
            raise ValueError(f"pagina {i} inesistente (il disegno ha {n} pagine)")
    return out


def converti(sorgente, op: Opzioni | None = None, nome: str = "", log: Log = print,
             cartelle_font=(), ordine: list[int] | None = None) -> tuple[bytes, int]:
    """Converte un DXF (percorso o bytes) e restituisce (pdf_bytes, numero_pagine).
    Se non trova cornici restituisce (b"", 0)."""
    nome = nome or (Path(sorgente).name if not isinstance(sorgente, (bytes, bytearray, memoryview)) else "disegno.dxf")
    pagine = analizza(sorgente, op, nome, log, cartelle_font)
    if not pagine:
        return b"", 0
    if ordine is not None and any(p.indice == 0 for p in pagine):
        ordine = [0] + list(ordine)
    pdf = componi_pdf(pagine, ordine, Path(nome).stem)
    return pdf, sum(1 for p in pagine if p.indice) if ordine is None else len([i for i in ordine if i])


def _pagina_controllo(doc, msp, cornici, anteprima=False):
    """Pagina A3 con tutto il model space e le cornici trovate numerate in rosso."""
    lay = "_DXF2PDF_CONTROLLO"
    if lay not in doc.layers:
        doc.layers.add(lay, color=1)
    h_txt = min(min(r.w, r.h) for r in cornici) * 0.25
    for n, r in enumerate(cornici, 1):
        a = {"layer": lay, "color": 1, "lineweight": 100}
        msp.add_lwpolyline([(r.x0, r.y0), (r.x1, r.y0), (r.x1, r.y1), (r.x0, r.y1)], close=True, dxfattribs=a)
        msp.add_text(str(n), height=h_txt, dxfattribs=a).set_placement(
            (r.cx, r.cy), align=TextEntityAlignment.MIDDLE_CENTER)
    rec = recorder.Recorder()
    cfg = Configuration(background_policy=BackgroundPolicy.WHITE, color_policy=ColorPolicy.COLOR)
    Frontend(RenderContext(doc), rec, config=cfg).draw_layout(msp, finalize=True)
    pl = rec.player()
    for e in msp.query(f'*[layer=="{lay}"]'):
        msp.delete_entity(e)
    box = BoundingBox2d([(min(r.x0 for r in cornici), min(r.y0 for r in cornici)),
                         (max(r.x1 for r in cornici), max(r.y1 for r in cornici))])
    return render_page(pl, layout.Page(420, 297, layout.Units.mm, margins=layout.Margins.all(5)), box,
                       anteprima=anteprima)
