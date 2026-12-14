"""Backend PDF per il drawing add-on di ezdxf, scritto in Python puro.

Sostituisce PyMuPDF (licenza AGPL, non installabile nel browser): genera
direttamente un PDF vettoriale multipagina. Dipende solo da ezdxf e numpy,
quindi funziona uguale su desktop e in Pyodide.
"""
from __future__ import annotations

import copy
import zlib
from typing import Iterable

import numpy as np

from ezdxf.addons.drawing import layout
from ezdxf.addons.drawing.backend import BackendInterface, BkPath2d, BkPoints2d, ImageData
from ezdxf.addons.drawing.config import Configuration, LineweightPolicy
from ezdxf.addons.drawing.properties import BackendProperties
from ezdxf.addons.drawing.recorder import Player
from ezdxf.colors import RGB
from ezdxf.math import BoundingBox2d, Vec2
from ezdxf.path import Command

MM_TO_PT = 72.0 / 25.4


def _n(v: float) -> str:
    """Numero compatto per lo stream PDF."""
    s = f"{v:.3f}".rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


class PdfPageBackend(BackendInterface):
    """Riceve le primitive già trasformate in punti PDF (origine in alto a
    sinistra, y verso il basso) e produce il content stream di una pagina."""

    def __init__(self, width_pt: float, height_pt: float) -> None:
        self.w = width_pt
        self.h = height_pt
        self.out: list[str] = [f"1 0 0 -1 0 {_n(height_pt)} cm 1 J 1 j"]
        self.images: list[tuple[bytes, int, int, bytes | None]] = []
        self._stroke = None
        self._fill = None
        self._width = None
        self._colors: dict[str, str] = {}
        self.min_lineweight = 0.05  # mm
        self.lineweight_scaling = 1.0
        self.lineweight_policy = LineweightPolicy.ABSOLUTE
        self.abs_min = 0.1  # pt

    # --- stato grafico ---------------------------------------------------
    def _rgb(self, color: str) -> str:
        key = color[:7]
        s = self._colors.get(key)
        if s is None:
            r, g, b = RGB.from_hex(key).to_floats()
            s = f"{_n(r)} {_n(g)} {_n(b)}"
            self._colors[key] = s
        return s

    def _set_stroke(self, p: BackendProperties) -> None:
        c = self._rgb(p.color)
        if c != self._stroke:
            self.out.append(f"{c} RG")
            self._stroke = c
        if self.lineweight_policy == LineweightPolicy.ABSOLUTE:
            w = max(self.min_lineweight, p.lineweight) * MM_TO_PT * self.lineweight_scaling
        else:
            w = 0.25 * MM_TO_PT
        w = max(self.abs_min, w)
        if w != self._width:
            self.out.append(f"{_n(w)} w")
            self._width = w

    def _set_fill(self, p: BackendProperties) -> None:
        c = self._rgb(p.color)
        if c != self._fill:
            self.out.append(f"{c} rg")
            self._fill = c

    # --- geometria -------------------------------------------------------
    def _path(self, path: BkPath2d, close: bool) -> None:
        o = self.out
        start = path.start
        sub = start
        o.append(f"{_n(start.x)} {_n(start.y)} m")
        for cmd in path.commands():
            end = cmd.end
            t = cmd.type
            if t == Command.MOVE_TO:
                if close:
                    o.append("h")
                o.append(f"{_n(end.x)} {_n(end.y)} m")
                sub = end
            elif t == Command.LINE_TO:
                o.append(f"{_n(end.x)} {_n(end.y)} l")
            elif t == Command.CURVE3_TO:  # quadratica -> cubica
                c = cmd.ctrl
                c1 = start + (c - start) * (2 / 3)
                c2 = end + (c - end) * (2 / 3)
                o.append(f"{_n(c1.x)} {_n(c1.y)} {_n(c2.x)} {_n(c2.y)} {_n(end.x)} {_n(end.y)} c")
            elif t == Command.CURVE4_TO:
                c1, c2 = cmd.ctrl1, cmd.ctrl2
                o.append(f"{_n(c1.x)} {_n(c1.y)} {_n(c2.x)} {_n(c2.y)} {_n(end.x)} {_n(end.y)} c")
            start = end
        if close:
            o.append("h")

    def draw_point(self, pos: Vec2, properties: BackendProperties) -> None:
        self._set_stroke(properties)
        self.out.append(f"{_n(pos.x)} {_n(pos.y)} m {_n(pos.x)} {_n(pos.y)} l S")

    def draw_line(self, start: Vec2, end: Vec2, properties: BackendProperties) -> None:
        self._set_stroke(properties)
        self.out.append(f"{_n(start.x)} {_n(start.y)} m {_n(end.x)} {_n(end.y)} l S")

    def draw_solid_lines(self, lines: Iterable[tuple[Vec2, Vec2]], properties: BackendProperties) -> None:
        self._set_stroke(properties)
        o = self.out
        for s, e in lines:
            o.append(f"{_n(s.x)} {_n(s.y)} m {_n(e.x)} {_n(e.y)} l")
        o.append("S")

    def draw_path(self, path: BkPath2d, properties: BackendProperties) -> None:
        if len(path) == 0:
            return
        self._set_stroke(properties)
        self._path(path, close=False)
        self.out.append("S")

    def draw_filled_paths(self, paths: Iterable[BkPath2d], properties: BackendProperties) -> None:
        self._set_fill(properties)
        n = len(self.out)
        for p in paths:
            if len(p):
                self._path(p, close=True)
        if len(self.out) > n:
            self.out.append("f*")

    def draw_filled_polygon(self, points: BkPoints2d, properties: BackendProperties) -> None:
        v = points.vertices()
        if len(v) < 3:
            return
        self._set_fill(properties)
        o = self.out
        o.append(f"{_n(v[0].x)} {_n(v[0].y)} m")
        for p in v[1:]:
            o.append(f"{_n(p.x)} {_n(p.y)} l")
        o.append("h f*")

    def draw_image(self, image_data: ImageData, properties: BackendProperties) -> None:
        img = image_data.image
        h, w, depth = img.shape
        t = image_data.transform
        # pixel (0,0) = alto-sinistra dell'immagine; spazio immagine PDF: (0,0) = basso-sinistra
        c0, c1, c2, c3 = t.transform_vertices([Vec2(0, 0), Vec2(w, 0), Vec2(w, h), Vec2(0, h)])
        a, b = c2 - c3, c0 - c3
        rgb = np.ascontiguousarray(img[:, :, :3]).tobytes()
        alpha = img[:, :, 3]
        smask = None if np.all(alpha == 255) else np.ascontiguousarray(alpha).tobytes()
        self.images.append((zlib.compress(rgb), w, h, zlib.compress(smask) if smask else None))
        name = f"Im{len(self.images)}"
        self.out.append(f"q {_n(a.x)} {_n(a.y)} {_n(b.x)} {_n(b.y)} {_n(c3.x)} {_n(c3.y)} cm /{name} Do Q")

    # --- interfaccia -----------------------------------------------------
    def configure(self, config: Configuration) -> None:
        self.lineweight_policy = config.lineweight_policy
        if config.min_lineweight:
            self.min_lineweight = max(0.05, config.min_lineweight * 25.4 / 300)
        self.lineweight_scaling = config.lineweight_scaling

    def set_background(self, color) -> None:
        pass  # sfondo bianco = carta

    def clear(self) -> None:
        pass

    def finalize(self) -> None:
        # comprime subito: le pagine restano in memoria finché l'utente non scarica il PDF
        self.compresso = zlib.compress("\n".join(self.out).encode("latin-1"), 6)
        self.out = []

    def enter_entity(self, entity, properties) -> None:
        pass

    def exit_entity(self, entity) -> None:
        pass



def render_page(player: Player, page: layout.Page, render_box: BoundingBox2d,
                settings: layout.Settings | None = None, anteprima: bool = False):
    """Adatta `render_box` alla pagina e ridisegna il player (che viene modificato).
    Restituisce il backend PDF e, se richiesto, l'anteprima SVG (altrimenti None)."""
    settings = copy.copy(settings or layout.Settings(fit_page=True))
    lay = layout.Layout(render_box, flip_y=True)
    page = lay.get_final_page(page, settings)
    w_pt = page.width_in_mm * MM_TO_PT
    h_pt = page.height_in_mm * MM_TO_PT
    settings.output_coordinate_space = max(w_pt, h_pt)
    player.transform(lay.get_placement_matrix(page, settings=settings, top_origin=True))
    be = PdfPageBackend(w_pt, h_pt)
    player.replay(be)
    svg = None
    if anteprima:
        from .svg import SvgPageBackend
        sb = SvgPageBackend(w_pt, h_pt)
        player.replay(sb)
        svg = sb.svg()
    return be, svg


class PdfDocument:
    """Scrittore PDF minimale: pagine con content stream e immagini."""

    def __init__(self) -> None:
        self.objs: list[bytes] = []
        self.pages: list[int] = []

    def _add(self, data: bytes) -> int:
        self.objs.append(data)
        return len(self.objs)

    def _stream(self, dic: str, data: bytes) -> int:
        return self._add(f"<< {dic} /Length {len(data)} >>\nstream\n".encode() + data + b"\nendstream")

    def add_page(self, be: PdfPageBackend) -> None:
        xobj = []
        for i, (rgb, w, h, mask) in enumerate(be.images, 1):
            sm = ""
            if mask:
                m = self._stream(f"/Type /XObject /Subtype /Image /Width {w} /Height {h} "
                                 f"/ColorSpace /DeviceGray /BitsPerComponent 8 /Filter /FlateDecode", mask)
                sm = f" /SMask {m} 0 R"
            o = self._stream(f"/Type /XObject /Subtype /Image /Width {w} /Height {h} "
                             f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /FlateDecode{sm}", rgb)
            xobj.append(f"/Im{i} {o} 0 R")
        res = f"<< /XObject << {' '.join(xobj)} >> >>" if xobj else "<< >>"
        cont = self._stream("/Filter /FlateDecode", be.compresso)
        self.pages.append(self._add(
            f"<< /Type /Page /Parent {{PARENT}} 0 R /MediaBox [0 0 {_n(be.w)} {_n(be.h)}] "
            f"/Resources {res} /Contents {cont} 0 R >>".encode()))

    def __len__(self) -> int:
        return len(self.pages)

    def tobytes(self, title: str = "") -> bytes:
        objs = list(self.objs)
        parent = len(objs) + 1
        kids = " ".join(f"{p} 0 R" for p in self.pages)
        objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(self.pages)} >>".encode())
        catalog = len(objs) + 1
        objs.append(f"<< /Type /Catalog /Pages {parent} 0 R >>".encode())
        t = title.encode("latin-1", "replace").replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")
        info = len(objs) + 1
        objs.append(b"<< /Producer (dxf2pdf + ezdxf) /Title (" + t + b") >>")
        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offs = []
        pref = f"{{PARENT}} 0 R".encode()
        for i, o in enumerate(objs, 1):
            if i in self.pages:
                o = o.replace(pref, f"{parent} 0 R".encode())
            offs.append(len(out))
            out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
        xref = len(out)
        out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
        out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offs)
        out += (f"trailer\n<< /Size {len(objs) + 1} /Root {catalog} 0 R /Info {info} 0 R >>\n"
                f"startxref\n{xref}\n%%EOF\n").encode()
        return bytes(out)
