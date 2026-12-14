"""Stato condiviso tra interfaccia e motore: i file analizzati restano in memoria
(pagine PDF già pronte) finché l'utente non scarica il PDF nell'ordine scelto.
Lo usano sia il worker del browser (Pyodide) sia il server locale del desktop."""
from __future__ import annotations

from pathlib import Path

from .core import Opzioni, Pagina, analizza, componi_pdf

_CAMPI = set(Opzioni.__dataclass_fields__)


class Sessione:
    def __init__(self) -> None:
        self.file: dict[str, list[Pagina]] = {}

    def analizza(self, id_: str, dati: bytes, nome: str, opzioni: dict, log=print) -> list[dict]:
        op = Opzioni(**{k: v for k, v in (opzioni or {}).items() if k in _CAMPI})
        pagine = analizza(bytes(dati), op, nome=nome, log=log, anteprime=True)
        self.file[id_] = pagine
        out = [p.info() for p in pagine]
        for p in pagine:      # l'SVG serve solo all'interfaccia: non lo teniamo in memoria
            p.svg = None
        return out

    def pdf(self, id_: str, ordine: list[int] | None, titolo: str = "") -> bytes:
        return componi_pdf(self.file[id_], ordine, Path(titolo).stem)

    def rimuovi(self, id_: str) -> None:
        self.file.pop(id_, None)
