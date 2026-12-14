// Motore di conversione nel browser: Pyodide (Python in WebAssembly) + pacchetto dxf2pdf.
// Tutti i file arrivano dallo stesso sito: nessuna richiesta a server esterni.
import { loadPyodide } from "./pyodide/pyodide.mjs";

const stato = (testo) => postMessage({ tipo: "stato", testo });
const log = (testo) => postMessage({ tipo: "log", testo });

async function avvia() {
  stato("Caricamento di Python nel browser (solo la prima volta è lento)…");
  const py = await loadPyodide({ indexURL: new URL("pyodide/", self.location).href });
  stato("Caricamento delle librerie…");
  const cfg = await (await fetch("pacchetti.json")).json();
  await py.loadPackage(cfg.pyodide.concat(cfg.wheel.map((w) => new URL(w, self.location).href)),
                       { messageCallback: () => {} });
  const zip = await (await fetch("dxf2pdf.zip")).arrayBuffer();
  py.unpackArchive(zip, "zip", { extractDir: "/app" });
  py.runPython(`
import sys, json
sys.path.insert(0, "/app")
from dxf2pdf import __version__
from dxf2pdf.sessione import Sessione
S = Sessione()
def analizza(id_, dati, nome, opz_json, log):
    return json.dumps(S.analizza(id_, dati.to_py(), nome, json.loads(opz_json), log))
def pdf(id_, ordine_json, titolo):
    return S.pdf(id_, json.loads(ordine_json), titolo)
`);
  log(`dxf2pdf ${py.globals.get("__version__")} pronto (Python ${py.version}, nel browser)`);
  return py;
}

const pronto = avvia().then((py) => { postMessage({ tipo: "pronto" }); return py; })
  .catch((e) => { stato("Impossibile avviare il motore: " + e); throw e; });

onmessage = async (ev) => {
  const m = ev.data;
  const py = await pronto;
  try {
    if (m.tipo === "analizza") {
      const f = py.globals.get("analizza");
      const t0 = performance.now();
      const json = f(m.id, new Uint8Array(m.dati), m.nome, JSON.stringify(m.opzioni), log);
      f.destroy();
      log(`  tempo: ${((performance.now() - t0) / 1000).toFixed(1)} s`);
      postMessage({ tipo: "risposta", req: m.req, valore: JSON.parse(json) });
    } else if (m.tipo === "pdf") {
      const f = py.globals.get("pdf");
      const b = f(m.id, JSON.stringify(m.ordine), m.titolo);
      const pdf = b.toJs();
      b.destroy(); f.destroy();
      postMessage({ tipo: "risposta", req: m.req, valore: pdf.buffer }, [pdf.buffer]);
    } else if (m.tipo === "rimuovi") {
      py.globals.get("S").rimuovi(m.id);
      postMessage({ tipo: "risposta", req: m.req, valore: true });
    }
  } catch (e) {
    postMessage({ tipo: "risposta", req: m.req, errore: String(e) });
  }
};
