#!/usr/bin/env python3
"""dxf2pdf - programma desktop e riga di comando.

    python app.py                      -> apre l'interfaccia nel browser (motore sul computer)
    python app.py schema.dxf           -> crea schema.pdf accanto al DXF
    python app.py schema.dxf --pagine "3,1,2,5-14"
    python app.py -h                   -> tutte le opzioni

L'interfaccia è la stessa del sito: un server locale (solo 127.0.0.1) la serve e
fa girare il motore in Python nativo. Il programma si chiude da solo quando la
scheda del browser viene chiusa.
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import platform
import sys
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from dxf2pdf import Opzioni, __version__, analizza, componi_pdf, scegli_pagine
from dxf2pdf.sessione import Sessione

CARTELLA_WEB = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "web"
MAX_DXF = 300 * 1024 * 1024


# --------------------------------------------------------------------------- #
#  Server locale per l'interfaccia
# --------------------------------------------------------------------------- #
class Stato:
    def __init__(self) -> None:
        self.sessione = Sessione()
        self.lock = threading.Lock()
        self.ultimo_contatto = time.monotonic()
        self.connesso = False


class Gestore(BaseHTTPRequestHandler):
    server: "Server"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # niente log su console
        pass

    # --- utilità ---------------------------------------------------------
    def _rispondi(self, codice: int, corpo: bytes, tipo: str) -> None:
        self.send_response(codice)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(corpo)

    def _json(self, dati, codice: int = 200) -> None:
        self._rispondi(codice, json.dumps(dati).encode(), "application/json")

    def _errore(self, codice: int, testo: str) -> None:
        self._rispondi(codice, testo.encode(), "text/plain; charset=utf-8")

    def _host_valido(self) -> bool:
        # protezione da DNS rebinding: accetta solo richieste indirizzate a localhost
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        return host in ("127.0.0.1", "localhost")

    def _corpo(self) -> bytes:
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_DXF:
            raise ValueError("file troppo grande")
        return self.rfile.read(n)

    def _contatto(self) -> None:
        st = self.server.stato
        st.ultimo_contatto = time.monotonic()
        st.connesso = True

    # --- GET -------------------------------------------------------------
    def do_GET(self):
        if not self._host_valido():
            return self._errore(403, "host non valido")
        url = urllib.parse.urlparse(self.path)
        self._contatto()
        if url.path == "/api/info":
            return self._json({"versione": __version__, "python": platform.python_version()})
        if url.path == "/api/ping":
            return self._json(True)
        nome = url.path.lstrip("/") or "index.html"
        f = (CARTELLA_WEB / nome).resolve()
        if CARTELLA_WEB.resolve() not in f.parents or not f.is_file():
            return self._errore(404, "non trovato")
        tipo = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
        if tipo.startswith("text/") or tipo.endswith("javascript"):
            tipo += "; charset=utf-8"
        self._rispondi(200, f.read_bytes(), tipo)

    # --- POST ------------------------------------------------------------
    def do_POST(self):
        # l'intestazione personalizzata impedisce le richieste da altri siti (CORS)
        if not self._host_valido() or self.headers.get("X-Dxf2pdf") != "1":
            return self._errore(403, "richiesta non permessa")
        self._contatto()
        st = self.server.stato
        url = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(url.query))
        try:
            if url.path == "/api/analizza":
                dati = self._corpo()
                righe: list[str] = []
                with st.lock:
                    pagine = st.sessione.analizza(q["id"], dati, q.get("nome", "disegno.dxf"),
                                                  json.loads(q.get("opzioni") or "{}"), righe.append)
                return self._json({"pagine": pagine, "log": righe})
            if url.path == "/api/pdf":
                r = json.loads(self._corpo())
                with st.lock:
                    pdf = st.sessione.pdf(r["id"], r.get("ordine"), r.get("titolo", ""))
                return self._rispondi(200, pdf, "application/pdf")
            if url.path == "/api/rimuovi":
                r = json.loads(self._corpo())
                with st.lock:
                    st.sessione.rimuovi(r["id"])
                return self._json(True)
            if url.path == "/api/esci":
                self._json(True)
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return None
            return self._errore(404, "non trovato")
        except Exception as ex:  # noqa: BLE001
            return self._errore(500, f"{type(ex).__name__}: {ex}")


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, porta: int) -> None:
        super().__init__(("127.0.0.1", porta), Gestore)
        self.stato = Stato()


def avvia_interfaccia(porta: int = 0, browser: bool = True, attesa_max: float = 30.0) -> None:
    srv = Server(porta)
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    print(f"dxf2pdf {__version__}: interfaccia su {url}  (Ctrl+C per uscire)", flush=True)

    def sorveglia():
        # chiude il programma quando la scheda non risponde più
        # (la pagina manda un segnale ogni 5 s; all'avvio si aspettano fino a 3 minuti)
        while True:
            time.sleep(2)
            st = srv.stato
            limite = attesa_max if st.connesso else 180
            if time.monotonic() - st.ultimo_contatto > limite and not st.lock.locked():
                srv.shutdown()
                return

    threading.Thread(target=sorveglia, daemon=True).start()
    if browser:
        threading.Timer(0.3, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


# --------------------------------------------------------------------------- #
#  Riga di comando
# --------------------------------------------------------------------------- #
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="dxf2pdf",
                                 description="Esporta in PDF A4/A3 le pagine di schemi DXF disegnati nel model space. "
                                             "Senza file apre l'interfaccia con anteprime e riordino.")
    ap.add_argument("dxf", nargs="*", help="uno o più file DXF (accetta * e ?)")
    ap.add_argument("-o", "--uscita", help="PDF di uscita (solo con un file in ingresso)")
    ap.add_argument("-f", "--formato", choices=["auto", "A4", "A3"], default="auto",
                    help="carta: auto = A4 se la cornice è A4, altrimenti A3")
    ap.add_argument("-m", "--margine", type=float, default=5.0, help="margine in mm (0 = scala 1:1)")
    ap.add_argument("--colori", action="store_true", help="mantiene i colori (default bianco e nero)")
    ap.add_argument("--ordine", choices=["righe", "colonne"], default="righe", help="ordine automatico")
    ap.add_argument("-p", "--pagine", metavar="ELENCO",
                    help='pagine e ordine nel PDF, numerate come nell\'ordine automatico, es. "3,1,2,5-14"')
    ap.add_argument("--blocco", help="nome del blocco della cornice/cartiglio (accetta * e ?)")
    ap.add_argument("--layer", help="considera come cornici solo gli oggetti su questo layer")
    ap.add_argument("--qualsiasi-rapporto", action="store_true",
                    help="accetta cornici con proporzioni diverse dai fogli serie A")
    ap.add_argument("--controllo", action="store_true",
                    help="aggiunge in testa una pagina con le cornici trovate numerate")
    ap.add_argument("--font", action="append", default=[], metavar="CARTELLA",
                    help="cartella con font CAD (.shx .lff .ttf), ripetibile")
    ap.add_argument("--porta", type=int, default=0, help="porta dell'interfaccia (default: libera a caso)")
    ap.add_argument("--no-browser", action="store_true", help="non apre il browser (solo interfaccia)")
    ap.add_argument("--version", action="version", version=__version__)
    a = ap.parse_args(argv)

    if not a.dxf:
        avvia_interfaccia(a.porta, browser=not a.no_browser)
        return 0
    if a.uscita and len(a.dxf) > 1:
        ap.error("-o si può usare solo con un file in ingresso")
    files: list[Path] = []
    for d in a.dxf:  # su Windows il * non viene espanso dalla shell
        files += sorted(Path().glob(d)) if any(c in d for c in "*?") else [Path(d)]
    op = Opzioni(formato=a.formato, margine=a.margine, bianco_nero=not a.colori, ordine=a.ordine,
                 blocco=a.blocco, layer=a.layer, qualsiasi_rapporto=a.qualsiasi_rapporto,
                 controllo=a.controllo)
    errori = 0
    for f in files:
        pagine = analizza(f, op, log=print, cartelle_font=a.font)
        if not pagine:
            errori += 1
            continue
        ordine = None
        if a.pagine:
            n = sum(1 for p in pagine if p.indice)
            try:
                ordine = ([0] if op.controllo else []) + scegli_pagine(a.pagine, n)
            except ValueError as ex:
                print(f"  ERRORE --pagine: {ex}")
                errori += 1
                continue
        uscita = Path(a.uscita) if a.uscita else f.with_suffix(".pdf")
        uscita.write_bytes(componi_pdf(pagine, ordine, f.stem))
        print(f"  -> {uscita}" + (f"  (pagine: {a.pagine})" if a.pagine else ""))
    return 1 if errori else 0


if __name__ == "__main__":
    sys.argv = [x for x in sys.argv if not x.startswith("-psn_")]  # avvio dal Finder (macOS)
    sys.exit(main())
