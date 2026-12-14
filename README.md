# dxf2pdf

Converte in PDF gli schemi elettrici DXF disegnati **tutti nel model space**, con ogni pagina dentro il proprio cartiglio.
Trova da solo le cornici dei fogli, le ordina e mette ogni pagina, vettoriale, su un foglio A4 o A3 di un unico PDF.

- **Versione web**: si apre dal browser e gira tutta in locale (Python nel browser con Pyodide). I DXF non vengono caricati su nessun server; anche Pyodide e le librerie sono serviti dallo stesso sito, senza CDN esterni.
- **Programmi desktop**: Windows, macOS e Linux, costruiti automaticamente da GitHub Actions. Usano la stessa interfaccia, aperta nel browser, ma il motore gira in Python nativo (più veloce) e senza internet.

## Anteprima e riordino

Dopo aver caricato un DXF compare la miniatura di ogni pagina, identica a come uscirà nel PDF:

- **riordinare**: trascinare le miniature, oppure usare ◀ ▶;
- **escludere** una pagina: togliere la spunta;
- **ingrandire**: clic sulla miniatura (frecce ← → per scorrere, zoom fino a 400%, Esc per chiudere);
- *Ordine automatico* ripristina l'ordine trovato dal programma, *Inverti* lo capovolge;
- **Scarica PDF** crea il PDF nell'ordine scelto.

Se si cambiano le opzioni (formato, margine, …) basta premere *Aggiorna le anteprime*: l'ordine scelto a mano viene mantenuto.

## Come trova le pagine

Cerca nel model space le cornici con proporzioni da foglio serie A (√2: A4, A3, …):

- inserimenti di **blocchi** (es. il blocco del cartiglio/cornice),
- **polilinee** rettangolari chiuse,
- rettangoli fatti di **4 linee** sciolte (DXF "esplosi").

Tiene la cornice più esterna (scarta cornici interne, cartiglio e riquadri dei componenti) e ordina le pagine per righe, dall'alto in basso e da sinistra a destra (oppure per colonne).
Se non trova nulla si può indicare il nome del blocco (`--blocco "JIS_border*"`), il layer della cornice o accettare qualsiasi proporzione.

## Opzioni

| Opzione | Default | |
|---|---|---|
| Formato | auto | A4 se la cornice è A4, altrimenti A3; oppure forzato A4/A3. L'orientamento segue la cornice. |
| Margine | 5 mm | con 0 una cornice A4 su carta A4 esce in scala 1:1 |
| Bianco e nero | sì | altrimenti mantiene i colori |
| Ordine | per righe | oppure per colonne |
| Pagina di controllo | no | prima pagina con il model space e le cornici trovate numerate in rosso |

## Font

I font CAD che mancano vengono sostituiti:

- `txt.shx` e altri font SHX, *Solid Edge ISO* → `standard.lff` (font ISO 3098 di LibreCAD, molto simile)
- font TrueType mancanti (es. Arial nel browser) → Liberation Sans (stesse misure di Arial)

Per usare i font originali, copiarli (`.shx`, `.lff`, `.ttf`) in `dxf2pdf/fonts/` oppure, da riga di comando, `--font CARTELLA`.

## Uso del programma desktop

Scaricare dalla pagina **Releases** il file del proprio sistema:

- **Windows**: `dxf2pdf-windows.exe`, si avvia con doppio clic (SmartScreen può chiedere conferma: *Ulteriori informazioni → Esegui comunque*).
- **macOS** (Apple Silicon): `dxf2pdf-macos.zip`, estrarre e spostare `dxf2pdf.app` in Applicazioni. L'app non è firmata da Apple: la prima volta *clic destro → Apri → Apri* (oppure `xattr -dr com.apple.quarantine /Applications/dxf2pdf.app`).
- **Linux**: `dxf2pdf-linux.tar.gz`, estrarre e lanciare `./dxf2pdf`.

Senza argomenti apre l'interfaccia nel browser predefinito (servita solo su `127.0.0.1`, nessun dato esce dal computer); il programma si chiude da solo circa 30 secondi dopo la chiusura della scheda, oppure con il pulsante *Chiudi programma*.

Con argomenti funziona da riga di comando:

```
dxf2pdf schema.dxf                      # crea schema.pdf accanto al DXF
dxf2pdf schema.dxf -p "14,2,1,4-13"     # sceglie pagine e ordine (numeri dell'ordine automatico)
dxf2pdf *.dxf -f A3 -m 0 --controllo
dxf2pdf -h                              # tutte le opzioni
```

## Sviluppo

```
pip install -r requirements.txt
python app.py                  # interfaccia nel browser, motore nativo
python app.py schema.dxf       # riga di comando
python tests/test_core.py      # test con DXF generati al volo
python tools/build_web.py      # sito in _site/ (scarica Pyodide la prima volta)
python -m http.server -d _site # prova del sito su http://localhost:8000
```

Struttura:

- `dxf2pdf/core.py` – ricerca delle cornici, font, analisi in pagine, composizione del PDF
- `dxf2pdf/pdf.py` – scrittura del PDF in Python puro (nessuna dipendenza nativa: gira anche nel browser)
- `dxf2pdf/svg.py` – anteprime SVG delle pagine
- `dxf2pdf/sessione.py` – file analizzati in memoria in attesa del download
- `app.py` – programma desktop (server locale per l'interfaccia) e riga di comando
- `web/index.html`, `web/app.js` – interfaccia (uguale per sito e desktop)
- `web/worker.js` – motore nel browser con Pyodide (solo sito)
- `dxf2pdf.spec` – configurazione PyInstaller
- `.github/workflows/desktop.yml` – eseguibili per Windows/macOS/Linux (avvio manuale o tag `v*`)
- `.github/workflows/sito.yml` – pubblicazione su GitHub Pages a ogni push su `main`

### Pubblicare

1. **Sito**: *Settings → Pages → Build and deployment → Source: GitHub Actions*. Ogni push su `main` aggiorna il sito.
2. **Programmi**: `git tag v1.0.0 && git push origin v1.0.0` crea una Release con i tre eseguibili.

`.gitignore` esclude `*.dxf` e `*.pdf`, così i disegni di lavoro non finiscono per sbaglio nella repo.

## Licenze di terze parti

- [ezdxf](https://github.com/mozman/ezdxf) – MIT
- `dxf2pdf/fonts/standard.lff` – dal progetto [LibreCAD](https://github.com/LibreCAD/LibreCAD), GPLv2
- `dxf2pdf/fonts/LiberationSans-*.ttf` – SIL Open Font License 1.1 (vedi `LICENSE-LiberationSans.txt`)
- [Pyodide](https://pyodide.org) – MPL 2.0 (solo nella versione web)
