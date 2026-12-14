// dxf2pdf - interfaccia: anteprime, riordino manuale, download del PDF.
// Il motore è il worker Pyodide (sito web) oppure il programma desktop (API su localhost).
"use strict";

const $ = (id) => document.getElementById(id);
const CAMPI = ["formato", "margine", "ordine", "bianco_nero", "controllo", "qualsiasi_rapporto", "blocco", "layer"];

function log(t) { const l = $("log"); l.textContent += t + "\n"; l.scrollTop = l.scrollHeight; }
function stato(t) { $("stato").textContent = t; }

// --------------------------------------------------------------------------
//  Motori
// --------------------------------------------------------------------------
function motoreWorker() {
  const w = new Worker("worker.js", { type: "module" });
  const attese = new Map();
  let req = 0, prontoRes;
  const pronto = new Promise((r) => (prontoRes = r));
  w.onmessage = (ev) => {
    const m = ev.data;
    if (m.tipo === "log") log(m.testo);
    else if (m.tipo === "stato") stato(m.testo);
    else if (m.tipo === "pronto") prontoRes();
    else if (m.tipo === "risposta") {
      const a = attese.get(m.req); attese.delete(m.req);
      m.errore ? a.rej(new Error(m.errore)) : a.res(m.valore);
    }
  };
  w.onerror = (e) => stato("Errore nel motore: " + e.message);
  const chiama = (msg, trasferisci = []) => new Promise((res, rej) => {
    msg.req = ++req; attese.set(msg.req, { res, rej }); w.postMessage(msg, trasferisci);
  });
  return {
    pronto,
    analizza: (id, nome, dati, opzioni) => chiama({ tipo: "analizza", id, nome, dati, opzioni }, [dati]),
    pdf: (id, ordine, titolo) => chiama({ tipo: "pdf", id, ordine, titolo }),
    rimuovi: (id) => chiama({ tipo: "rimuovi", id }),
  };
}

function motoreLocale(info) {
  // programma desktop: stesso protocollo via HTTP su 127.0.0.1
  const post = async (url, corpo, tipo) => {
    const r = await fetch(url, { method: "POST", body: corpo, headers: { "Content-Type": tipo, "X-Dxf2pdf": "1" } });
    if (!r.ok) throw new Error(await r.text());
    return r;
  };
  setInterval(() => fetch("api/ping").catch(() => {}), 5000);
  $("esci").hidden = false;
  $("esci").onclick = async () => {
    await fetch("api/esci", { method: "POST", headers: { "X-Dxf2pdf": "1" } }).catch(() => {});
    document.body.innerHTML = "<main><h1>dxf2pdf</h1><p>Programma chiuso. Puoi chiudere questa scheda.</p></main>";
  };
  $("priv").textContent = "Programma desktop: i file vengono elaborati su questo computer, senza connessione a internet.";
  log(`dxf2pdf ${info.versione} pronto (Python ${info.python}, sul computer)`);
  return {
    pronto: Promise.resolve(),
    analizza: async (id, nome, dati, opzioni) => {
      const q = new URLSearchParams({ id, nome, opzioni: JSON.stringify(opzioni) });
      const r = await (await post("api/analizza?" + q, dati, "application/octet-stream")).json();
      r.log.forEach(log);
      return r.pagine;
    },
    pdf: async (id, ordine, titolo) =>
      (await post("api/pdf", JSON.stringify({ id, ordine, titolo }), "application/json")).arrayBuffer(),
    rimuovi: (id) => post("api/rimuovi", JSON.stringify({ id }), "application/json"),
  };
}

async function creaMotore() {
  try {
    const r = await fetch("api/info", { cache: "no-store" });
    if (r.ok && (r.headers.get("content-type") || "").includes("json")) return motoreLocale(await r.json());
  } catch (_) { /* sito statico */ }
  return motoreWorker();
}

// --------------------------------------------------------------------------
//  Stato
// --------------------------------------------------------------------------
const files = [];          // { id, nome, file, el, pagine:[{indice,..., url}], ordine:[indice], esclusi:Set, stato }
let motore = null;
let contatore = 0;
let opzioniUsate = null;

function opzioni() {
  const o = {};
  for (const k of CAMPI) {
    const el = $(k);
    o[k] = el.type === "checkbox" ? el.checked : el.type === "number" ? (parseFloat(el.value) || 0) : (el.value.trim() || null);
  }
  return o;
}

function aggiungi(lista) {
  for (const f of lista) {
    if (!/\.dxf$/i.test(f.name)) { log(`Ignorato ${f.name}: non è un DXF`); continue; }
    const voce = { id: "f" + ++contatore, nome: f.name, file: f, pagine: [], ordine: [], esclusi: new Set(), stato: "in attesa" };
    voce.el = document.createElement("section");
    voce.el.className = "card file";
    $("files").appendChild(voce.el);
    files.push(voce);
    disegnaFile(voce);
  }
  elabora();
}

let inCorso = false;
async function elabora() {
  if (inCorso || !motore) return;
  inCorso = true;
  await motore.pronto;
  stato("Pronto.");
  for (const v of files) {
    if (v.stato !== "in attesa") continue;
    v.stato = "analisi…"; disegnaFile(v);
    try {
      const op = opzioni();
      opzioniUsate = JSON.stringify(op);
      const dati = await v.file.arrayBuffer();
      const pagine = await motore.analizza(v.id, v.nome, dati, op);
      v.pagine.forEach((p) => URL.revokeObjectURL(p.url));
      const vecchio = v.ordine.slice();
      v.pagine = pagine.map((p) => ({ ...p, url: URL.createObjectURL(new Blob([p.svg], { type: "image/svg+xml" })), svg: null }));
      const indici = v.pagine.map((p) => p.indice);
      // ri-analisi con le stesse pagine: mantiene l'ordine scelto a mano
      const stesse = vecchio.length === indici.length && vecchio.every((i) => indici.includes(i));
      v.ordine = stesse ? vecchio : indici;
      if (!stesse) v.esclusi = new Set();
      v.stato = v.pagine.length ? "pronto" : "nessuna pagina";
    } catch (e) {
      v.stato = "errore"; log(String(e));
    }
    disegnaFile(v);
  }
  inCorso = false;
  if (files.some((v) => v.stato === "in attesa")) elabora();
}

function sposta(v, indice, nuovaPos) {
  const da = v.ordine.indexOf(indice);
  v.ordine.splice(da, 1);
  v.ordine.splice(Math.max(0, Math.min(nuovaPos, v.ordine.length)), 0, indice);
  disegnaFile(v);
}

async function scarica(v, bottone) {
  const ordine = v.ordine.filter((i) => !v.esclusi.has(i));
  if (!ordine.length) { alert("Nessuna pagina selezionata."); return; }
  bottone.disabled = true; bottone.textContent = "Creazione PDF…";
  try {
    const buf = await motore.pdf(v.id, ordine, v.nome);
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([buf], { type: "application/pdf" }));
    a.download = v.nome.replace(/\.dxf$/i, "") + ".pdf";
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 60000);
    log(`${a.download}: ${ordine.length} pagine`);
  } catch (e) { log("Errore: " + e); }
  bottone.disabled = false; bottone.textContent = "Scarica PDF";
}

// --------------------------------------------------------------------------
//  Disegno
// --------------------------------------------------------------------------
const etichetta = (p) => p.indice === 0 ? "controllo" : `orig. ${p.indice}`;
let trascinata = null;     // { v, indice }

function disegnaFile(v) {
  const el = v.el;
  el.innerHTML = "";
  const testa = document.createElement("div");
  testa.className = "testa";
  const h = document.createElement("h2");
  const inclusi = v.ordine.filter((i) => !v.esclusi.has(i)).length;
  h.textContent = v.nome;
  const sx = document.createElement("div");
  sx.appendChild(h);
  const sub = document.createElement("div");
  sub.className = "muted";
  sub.textContent = v.stato === "pronto"
    ? `${inclusi} di ${v.pagine.length} pagine nel PDF · trascina le miniature o usa ◀ ▶ per riordinare, clic per ingrandire`
    : v.stato;
  sx.appendChild(sub);
  testa.appendChild(sx);

  const az = document.createElement("div");
  az.className = "azioni";
  if (v.stato === "pronto") {
    const rip = document.createElement("button");
    rip.textContent = "Ordine automatico";
    rip.title = "Ripristina l'ordine trovato dal programma e include tutte le pagine";
    rip.onclick = () => { v.ordine = v.pagine.map((p) => p.indice); v.esclusi.clear(); disegnaFile(v); };
    const inv = document.createElement("button");
    inv.textContent = "Inverti";
    inv.onclick = () => { v.ordine.reverse(); disegnaFile(v); };
    const dl = document.createElement("button");
    dl.className = "primario";
    dl.textContent = "Scarica PDF";
    dl.onclick = () => scarica(v, dl);
    az.append(rip, inv, dl);
  }
  const x = document.createElement("button");
  x.textContent = "✕";
  x.title = "Togli il file dall'elenco";
  x.onclick = () => {
    files.splice(files.indexOf(v), 1); el.remove();
    v.pagine.forEach((p) => URL.revokeObjectURL(p.url));
    if (motore && v.stato === "pronto") motore.rimuovi(v.id);
  };
  az.appendChild(x);
  testa.appendChild(az);
  el.appendChild(testa);
  if (v.stato !== "pronto") return;

  const griglia = document.createElement("div");
  griglia.className = "griglia";
  const perIndice = new Map(v.pagine.map((p) => [p.indice, p]));
  let pos = 0;
  v.ordine.forEach((indice, i) => {
    const p = perIndice.get(indice);
    const escl = v.esclusi.has(indice);
    if (!escl) pos++;
    const c = document.createElement("div");
    c.className = "pag" + (escl ? " esclusa" : "");
    c.draggable = true;
    c.dataset.indice = indice;
    c.innerHTML = `<img alt="" draggable="false"><div class="piede">
      <span class="num"></span><span class="info"></span>
      <button data-a="su" title="Sposta indietro">◀</button><button data-a="giu" title="Sposta avanti">▶</button>
      <input type="checkbox" title="Includi nel PDF"></div>`;
    const img = c.querySelector("img");
    img.src = p.url;
    img.style.aspectRatio = `${p.larghezza_mm} / ${p.altezza_mm}`;
    img.onclick = () => apriVista(v, indice);
    c.querySelector(".num").textContent = escl ? "–" : pos;
    c.querySelector(".info").textContent = `${etichetta(p)} · ${p.formato}`;
    c.querySelector('[data-a="su"]').disabled = i === 0;
    c.querySelector('[data-a="giu"]').disabled = i === v.ordine.length - 1;
    c.querySelector('[data-a="su"]').onclick = () => sposta(v, indice, i - 1);
    c.querySelector('[data-a="giu"]').onclick = () => sposta(v, indice, i + 1);
    const cb = c.querySelector("input");
    cb.checked = !escl;
    cb.onchange = () => { cb.checked ? v.esclusi.delete(indice) : v.esclusi.add(indice); disegnaFile(v); };

    c.addEventListener("dragstart", (e) => {
      trascinata = { v, indice };
      e.dataTransfer.effectAllowed = "move";
      e.dataTransfer.setData("text/plain", String(indice));
      setTimeout(() => c.classList.add("trascinata"), 0);
    });
    c.addEventListener("dragend", () => { trascinata = null; disegnaFile(v); });
    c.addEventListener("dragover", (e) => {
      if (!trascinata || trascinata.v !== v) return;
      e.preventDefault();
      const r = c.getBoundingClientRect();
      const dopo = e.clientX > r.left + r.width / 2;
      griglia.querySelectorAll(".prima,.dopo").forEach((n) => n.classList.remove("prima", "dopo"));
      c.classList.add(dopo ? "dopo" : "prima");
    });
    c.addEventListener("drop", (e) => {
      if (!trascinata || trascinata.v !== v) return;
      e.preventDefault(); e.stopPropagation();
      const r = c.getBoundingClientRect();
      const dopo = e.clientX > r.left + r.width / 2;
      const da = v.ordine.indexOf(trascinata.indice);
      let a = v.ordine.indexOf(indice) + (dopo ? 1 : 0);
      if (da < a) a--;
      const ind = trascinata.indice;
      trascinata = null;
      sposta(v, ind, a);
    });
    griglia.appendChild(c);
  });
  el.appendChild(griglia);
}

// --------------------------------------------------------------------------
//  Vista ingrandita
// --------------------------------------------------------------------------
const vista = { v: null, indice: null, zoom: "adatta" };

function apriVista(v, indice) {
  vista.v = v; vista.indice = indice;
  $("vista").classList.add("aperta");
  mostraVista();
}

function mostraVista() {
  const { v, indice } = vista;
  const p = v.pagine.find((q) => q.indice === indice);
  const i = v.ordine.indexOf(indice);
  const img = $("v_img");
  img.src = p.url;
  const area = $("v_area");
  if (vista.zoom === "adatta") {
    const k = Math.min((area.clientWidth - 30) / p.larghezza_mm, (area.clientHeight - 30) / p.altezza_mm);
    img.style.width = `${p.larghezza_mm * k}px`;
  } else {
    img.style.width = `${p.larghezza_mm * 96 / 25.4 * vista.zoom}px`;  // 100% = scala reale sullo schermo
  }
  const pos = v.ordine.slice(0, i + 1).filter((q) => !v.esclusi.has(q)).length;
  $("v_tit").textContent = `${v.nome} — ${v.esclusi.has(indice) ? "esclusa" : "pagina " + pos} (${etichetta(p)}, ${p.formato}, scala ${p.scala})`;
  $("v_prec").disabled = i === 0;
  $("v_succ").disabled = i === v.ordine.length - 1;
}

function scorri(d) {
  const i = vista.v.ordine.indexOf(vista.indice) + d;
  if (i >= 0 && i < vista.v.ordine.length) { vista.indice = vista.v.ordine[i]; mostraVista(); }
}

$("v_prec").onclick = () => scorri(-1);
$("v_succ").onclick = () => scorri(1);
$("v_chiudi").onclick = () => $("vista").classList.remove("aperta");
document.querySelectorAll("[data-zoom]").forEach((b) => (b.onclick = () => {
  vista.zoom = b.dataset.zoom === "adatta" ? "adatta" : parseFloat(b.dataset.zoom); mostraVista();
}));
document.addEventListener("keydown", (e) => {
  if (!$("vista").classList.contains("aperta")) return;
  if (e.key === "Escape") $("vista").classList.remove("aperta");
  else if (e.key === "ArrowLeft") scorri(-1);
  else if (e.key === "ArrowRight") scorri(1);
});
window.addEventListener("resize", () => { if ($("vista").classList.contains("aperta")) mostraVista(); });

// --------------------------------------------------------------------------
//  File e opzioni
// --------------------------------------------------------------------------
const drop = $("drop");
drop.onclick = () => $("pick").click();
$("pick").onchange = (e) => { aggiungi(e.target.files); e.target.value = ""; };
const haFile = (e) => [...(e.dataTransfer?.types || [])].includes("Files");
window.addEventListener("dragover", (e) => { if (haFile(e)) { e.preventDefault(); drop.classList.add("over"); } });
window.addEventListener("dragleave", (e) => { if (!e.relatedTarget) drop.classList.remove("over"); });
window.addEventListener("drop", (e) => {
  if (!haFile(e)) return;
  e.preventDefault(); drop.classList.remove("over"); aggiungi(e.dataTransfer.files);
});

for (const k of CAMPI) $(k).addEventListener("change", () => {
  const pronti = files.some((v) => v.stato === "pronto" || v.stato === "nessuna pagina");
  $("avviso").style.display = pronti && JSON.stringify(opzioni()) !== opzioniUsate ? "block" : "none";
});
$("aggiorna").onclick = () => {
  $("avviso").style.display = "none";
  files.forEach((v) => { if (v.stato !== "analisi…") v.stato = "in attesa"; disegnaFile(v); });
  elabora();
};

creaMotore().then((m) => { motore = m; m.pronto.then(() => { stato("Pronto."); elabora(); }); });
