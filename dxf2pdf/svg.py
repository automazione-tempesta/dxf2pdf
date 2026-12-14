"""Backend SVG per le anteprime: riceve le stesse primitive del backend PDF
(punti PDF, origine in alto a sinistra) e produce un SVG leggero."""
from __future__ import annotations

import base64
import io
from typing import Iterable

from ezdxf.addons.drawing.backend import BackendInterface, BkPath2d, BkPoints2d, ImageData
from ezdxf.addons.drawing.config import Configuration, LineweightPolicy
from ezdxf.addons.drawing.properties import BackendProperties
from ezdxf.math import Vec2
from ezdxf.path import Command

MM_TO_PT = 72.0 / 25.4


def _n(v: float) -> str:
    s = f"{v:.1f}"
    if s.endswith(".0"):
        s = s[:-2]
    return "0" if s == "-0" else s


class SvgPageBackend(BackendInterface):
    def __init__(self, width_pt: float, height_pt: float) -> None:
        self.w, self.h = width_pt, height_pt
        self.parti: list[str] = []
        self._stile: tuple | None = None   # tratti consecutivi con lo stesso stile -> un solo <path>
        self._d: list[str] = []
        self.min_lineweight = 0.05
        self.lineweight_scaling = 1.0
        self.lineweight_policy = LineweightPolicy.ABSOLUTE

    # --- stile -----------------------------------------------------------
    def _larghezza(self, p: BackendProperties) -> float:
        if self.lineweight_policy == LineweightPolicy.ABSOLUTE:
            w = max(self.min_lineweight, p.lineweight) * MM_TO_PT * self.lineweight_scaling
        else:
            w = 0.25 * MM_TO_PT
        return max(0.1, w)

    def _tratto(self, p: BackendProperties) -> None:
        stile = (p.color[:7], round(self._larghezza(p), 2))
        if stile != self._stile:
            self._chiudi()
            self._stile = stile

    def _chiudi(self) -> None:
        if self._stile and self._d:
            c, w = self._stile
            self.parti.append(f'<path d="{"".join(self._d)}" stroke="{c}" stroke-width="{w}"/>')
        self._d = []
        self._stile = None

    @staticmethod
    def _path_d(path: BkPath2d, close: bool) -> str:
        s = path.start
        d = [f"M{_n(s.x)} {_n(s.y)}"]
        for cmd in path.commands():
            e = cmd.end
            t = cmd.type
            if t == Command.MOVE_TO:
                if close:
                    d.append("Z")
                d.append(f"M{_n(e.x)} {_n(e.y)}")
            elif t == Command.LINE_TO:
                d.append(f"L{_n(e.x)} {_n(e.y)}")
            elif t == Command.CURVE3_TO:
                c = cmd.ctrl
                d.append(f"Q{_n(c.x)} {_n(c.y)} {_n(e.x)} {_n(e.y)}")
            elif t == Command.CURVE4_TO:
                c1, c2 = cmd.ctrl1, cmd.ctrl2
                d.append(f"C{_n(c1.x)} {_n(c1.y)} {_n(c2.x)} {_n(c2.y)} {_n(e.x)} {_n(e.y)}")
        if close:
            d.append("Z")
        return "".join(d)

    # --- primitive -------------------------------------------------------
    def draw_point(self, pos: Vec2, properties: BackendProperties) -> None:
        self._tratto(properties)
        self._d.append(f"M{_n(pos.x)} {_n(pos.y)}h0")

    def draw_line(self, start: Vec2, end: Vec2, properties: BackendProperties) -> None:
        self._tratto(properties)
        self._d.append(f"M{_n(start.x)} {_n(start.y)}L{_n(end.x)} {_n(end.y)}")

    def draw_solid_lines(self, lines: Iterable[tuple[Vec2, Vec2]], properties: BackendProperties) -> None:
        self._tratto(properties)
        for s, e in lines:
            self._d.append(f"M{_n(s.x)} {_n(s.y)}L{_n(e.x)} {_n(e.y)}")

    def draw_path(self, path: BkPath2d, properties: BackendProperties) -> None:
        if len(path):
            self._tratto(properties)
            self._d.append(self._path_d(path, close=False))

    def draw_filled_paths(self, paths: Iterable[BkPath2d], properties: BackendProperties) -> None:
        d = "".join(self._path_d(p, close=True) for p in paths if len(p))
        if d:
            self._chiudi()
            self.parti.append(f'<path d="{d}" fill="{properties.color[:7]}" stroke="none" fill-rule="evenodd"/>')

    def draw_filled_polygon(self, points: BkPoints2d, properties: BackendProperties) -> None:
        v = points.vertices()
        if len(v) < 3:
            return
        self._chiudi()
        d = "M" + "L".join(f"{_n(p.x)} {_n(p.y)}" for p in v) + "Z"
        self.parti.append(f'<path d="{d}" fill="{properties.color[:7]}" stroke="none"/>')

    def draw_image(self, image_data: ImageData, properties: BackendProperties) -> None:
        from PIL import Image
        img = image_data.image
        h, w, _ = img.shape
        t = image_data.transform
        c0, c1, _c2, c3 = t.transform_vertices([Vec2(0, 0), Vec2(w, 0), Vec2(w, h), Vec2(0, h)])
        a, b = (c1 - c0) / w, (c3 - c0) / h   # pixel -> pagina
        buf = io.BytesIO()
        Image.fromarray(img, "RGBA").save(buf, "PNG")
        self._chiudi()
        self.parti.append(
            f'<image width="{w}" height="{h}" transform="matrix({a.x:.5f} {a.y:.5f} {b.x:.5f} {b.y:.5f} '
            f'{c0.x:.2f} {c0.y:.2f})" href="data:image/png;base64,{base64.b64encode(buf.getvalue()).decode()}"/>')

    # --- interfaccia -----------------------------------------------------
    def configure(self, config: Configuration) -> None:
        self.lineweight_policy = config.lineweight_policy
        if config.min_lineweight:
            self.min_lineweight = max(0.05, config.min_lineweight * 25.4 / 300)
        self.lineweight_scaling = config.lineweight_scaling

    def set_background(self, color) -> None:
        pass

    def clear(self) -> None:
        pass

    def finalize(self) -> None:
        self._chiudi()

    def enter_entity(self, entity, properties) -> None:
        pass

    def exit_entity(self, entity) -> None:
        pass

    def svg(self) -> str:
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {_n(self.w)} {_n(self.h)}" '
                f'width="{_n(self.w)}pt" height="{_n(self.h)}pt">'
                f'<rect width="100%" height="100%" fill="#fff"/>'
                f'<g fill="none" stroke-linecap="round" stroke-linejoin="round">{"".join(self.parti)}</g></svg>')
