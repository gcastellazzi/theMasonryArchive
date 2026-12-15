# The Masonry Archive

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.22698617.svg)](https://doi.org/10.5281/zenodo.22698617)

**Sito web: [gcastellazzi.github.io/theMasonryArchive](https://gcastellazzi.github.io/theMasonryArchive/)**

The Masonry Archive is an open, moderated web archive for geolocated masonry images. It is designed for public consultation, student teaching, and research-oriented documentation of masonry textures, structural details, construction periods, and optional aLoTiA JSON records.

## Com'è fatto

| Pezzo | Dove | Gira |
|---|---|---|
| Sito pubblico (mappa, schede, citazione) | `src/`, Vite + React | GitHub Pages, build automatica a ogni push su `main` |
| Pannello **Admin** (catalogazione, proposte, eliminazione) | `src/AdminPanel.tsx`, `tools/vite-admin-save.ts` | solo in locale, con `npm run dev` |
| Dati dell'archivio | `src/data/records.json`, `suggestions.json`, `excluded.json` | nel repository: online dopo il push |
| Immagini | `public/images/` (`_160` e `_480` versionate, `_1600` no) | nel repository |
| Pipeline foto (ingest, coda, statistiche, proposte) | `tools/*.py` | sul portatile, a mano o dai bot |
| Bot Telegram (contributori e amministratore) | `hermes/` | gateway Hermes sul portatile |
| Quarantena dei contributi | `incoming/` | sul portatile, **fuori da git**: dati personali |
| API per l'app iPhone (bozza) | `tools/intake_api.py`, [docs/iphone-app.md](docs/iphone-app.md) | sul portatile, solo localhost |

## Requisiti

- **Node.js ≥ 22.13** e npm. Sul portatile dei bot basta quello che Hermes porta con sé in `~/.hermes/tools/node-*`: `tools/dev.sh` lo trova da solo.
- **Python ≥ 3.10**, solo libreria standard.
- **ImageMagick 7** (comando `magick`) per ingest e resoconti: `brew install imagemagick` su macOS; su Ubuntu l'AppImage ufficiale copiata in `~/.local/bin/magick`.
- Facoltativo, per gli HEIC "ritratto" di iOS 18 che la libheif di Ubuntu 24.04 non apre:

  ```bash
  python3 -m venv ~/.local/share/masonry-heif
  ~/.local/share/masonry-heif/bin/pip install pillow-heif pillow
  ```

- Facoltativo, per i bot: [Hermes Agent](https://github.com/NousResearch/hermes-agent) e Ollama (in locale o su una workstation via tunnel). Vedi [hermes/README.md](hermes/README.md).

## Avvio rapido

### 1. Sito e pannello Admin in locale

```bash
git clone https://github.com/gcastellazzi/theMasonryArchive.git
cd theMasonryArchive
bash tools/dev.sh
```

`tools/dev.sh` installa le dipendenze la prima volta (`npm ci`) e avvia `npm run dev`. Con un Node.js di sistema si può fare anche a mano:

```bash
npm ci
npm run dev
```

Il sito risponde su **http://localhost:5180/theMasonryArchive/**. La porta è fissa (`strictPort`): se è occupata l'avvio fallisce invece di spostarsi su un'altra. La scheda **Admin** compare solo qui, mai nel sito pubblicato.

### 2. Controllare il build di produzione

```bash
npm run build      # controllo dei tipi + build in dist/
npm run preview    # serve dist/ in locale
npm run lint       # oxlint
```

### 3. Pubblicare

Il sito si aggiorna da solo a ogni push su `main`: il workflow `.github/workflows/deploy.yml` fa `npm ci`, `npm run build` e pubblica `dist/` su GitHub Pages (in *Settings → Pages* la sorgente deve essere "GitHub Actions"). Dopo aver catalogato:

```bash
git add src/data public/images
git commit -m "Archive data"
git push
```

Dal telefono lo stesso passo si fa con `/pubblica` e `/pubblicaok` del bot admin.

### 4. Bot Telegram

Sul portatile che ospita Hermes, la prima volta:

```bash
bash hermes/install.sh
```

poi i token dei bot e il codice d'invito, come spiegato in [hermes/README.md](hermes/README.md). Dopo ogni `git pull` che tocca `hermes/`, e in particolare dopo aver aggiunto o cambiato comandi:

```bash
systemctl --user restart hermes-gateway
```

Per controllare che giri:

```bash
systemctl --user status hermes-gateway masonry-ollama-tunnel
```

Sul bot admin, `/aiutom` elenca i comandi per gruppo e mette in cima cosa aspetta una tua mossa.

### 5. API per l'app iPhone (bozza)

```bash
python3 tools/intake_api.py
```

Ascolta su `http://127.0.0.1:8787`. HTTPS verso i telefoni e distribuzione dell'app: [docs/iphone-app.md](docs/iphone-app.md).

### Script dalla riga di comando

Si lanciano dalla radice del repository. Con un Node.js di sistema i primi quattro hanno anche la forma breve `npm run ingest|intake|stats|propose -- …`; sul portatile dei bot `npm` non è nel PATH, quindi conviene `python3`.

| Comando | Cosa fa |
|---|---|
| `python3 tools/ingest_photos.py --source CARTELLA --author "…"` | importa una cartella di foto (vedi sotto) |
| `python3 tools/intake_queue.py list` | coda dei contributi esterni (`--help` per tutti i sottocomandi) |
| `python3 tools/archive_stats.py` | avanzamento della catalogazione |
| `python3 tools/propose_tags.py --limit 10` | proposte di catalogazione da Ollama |
| `python3 tools/review_proposals.py doc` | pagina HTML delle proposte da approvare |
| `python3 tools/export_rapidmqi.py [--check]` | pannelli MQI approvati → `public/rapidmqi/*.json` per rapidMQI (lo fa gia' `/pubblica`) |
| `python3 tools/make_guide.py` | guida per i contributori (`public/guida/`, `public/guide/`) e figure per il bot |
| `python3 tools/weekly_report.py --days 7` | resoconto settimanale (PNG + HTML in `incoming/reports/`) |
| `python3 tools/fill_places.py` | compila località e paese dalle coordinate |
| `python3 tools/prune_images.py --dry-run` | immagini rimaste senza record |

## Recommended production architecture (future)

GitHub Pages can host the frontend, but it cannot safely handle image uploads, passwordless login, email delivery, CAPTCHA verification, or protected administrator actions on its own.

Recommended setup:

- Frontend: GitHub Pages.
- Authentication: passwordless magic links through Supabase Auth or Firebase Auth.
- Database: Supabase Postgres or Firebase Firestore.
- Image storage: Supabase Storage, Cloudflare R2, or Firebase Storage.
- Email notifications: Supabase Edge Function plus Resend, or another transactional email service.
- CAPTCHA: Cloudflare Turnstile or hCaptcha.
- Moderation: administrator dashboard updates record status from `pending` to `approved`.

## Content and licensing


The application source code can be released under the MIT License.

Images, notes, and metadata should use a content license instead of MIT. Recommended options:

- CC BY 4.0 if contributors must be credited.
- CC0 if the archive should place contributions as close as possible to the public domain.

Every upload should require the contributor to confirm that they own the image or have the right to publish it.

## Image policy

Initial proposal:

- Accepted formats: JPG, PNG, WebP.
- Maximum original upload size: 12 MB.
- Public derivatives: 1600 px long edge for detail view, 480 px thumbnail for maps and lists.
- Store original only if needed for research and if contributor consent is explicit.

## Importare le foto

La pipeline di ingest trasforma una cartella esportata da Foto di Apple nei dati
dell'archivio. Richiede ImageMagick (vedi *Requisiti*), che legge l'HEIC dell'iPhone.

Da Foto: seleziona l'album, `File > Esporta > Esporta originali non modificati`,
spuntando **Includi informazioni sulla posizione**. Poi:

```bash
npm run ingest -- --source ~/Downloads/Masonry_photos \
  --author "Giovanni Castellazzi" --affiliation "University of Bologna"
```

Per ogni foto lo script legge coordinate, quota, direzione di ripresa e data dal
sidecar XMP (in mancanza, dall'EXIF), risolve il toponimo con la geocodifica
inversa di OpenStreetMap e genera tre derivate WebP prive di metadati:

| Derivata | Lato lungo | Uso | Versionata |
|---|---|---|---|
| `*_1600.webp` | 1600 px | scheda pubblica | no, vedi sotto |
| `*_480.webp` | 480 px | mappa, elenchi, anteprima admin | sì |
| `*_160.webp` | 160 px | rullino del pannello admin | sì |

Le immagini di dettaglio sono escluse dal versionamento: su 761 foto pesano circa
236 MB, e l'archivio è destinato a crescere. Vanno spostate su uno storage
esterno come raccomandato più sopra. Miniature e card restano nel repo perché
pesano circa 31 MB in tutto e servono al lavoro di catalogazione.

L'ingest è **incrementale e non distruttivo**: riconosce le foto già importate
dall'impronta del file e conserva tutti i campi compilati a mano — titolo,
epoca, tecnica, elemento, materiale, tag, note, stato. Rieseguirlo dopo aver
aggiunto foto nuove non cancella la catalogazione già fatta. Le derivate già
presenti non vengono rigenerate, salvo `--force`.

Opzioni utili: `--dry-run` per vedere cosa farebbe, `--no-geocode` per lavorare
senza rete. La cache delle geocodifiche sta in `tools/.geocache.json`.

## Catalogare e moderare

La scheda **Admin** è il banco di lavoro: rullino di miniature, anteprima con i
dati di scatto, campi di catalogazione, vocabolario dei tag e coda delle proposte
arrivate dagli utenti.

Le modifiche restano in bozza nel browser (`localStorage`) finché non premi
**Salva le modifiche**, che le scrive direttamente in `src/data/`. Il pulsante
funziona perché il pannello gira sul server di sviluppo: un plugin Vite
(`tools/vite-admin-save.ts`) espone un endpoint di scrittura che esiste solo in
locale e non finisce nel build di produzione. Accanto c'è un pulsante di
download, se preferisci spostare i JSON a mano.

Il salvataggio scrive i file ma **non li committa**: le modifiche diventano
pubbliche solo dopo

```bash
git add src/data && git commit -m "Catalogazione" && git push
```

Finché non pushi, l'archivio online resta com'era: puoi catalogare per giorni e
pubblicare quando sei pronto.

Un record diventa approvabile solo quando ha titolo, elemento, tecnica, almeno un
tag e una posizione. Sulla mappa pubblica compaiono unicamente i record
approvati e georiferiti.

### Proposte degli utenti

Dalla scheda **Suggest** chiunque può proporre un tag o il testo di un campo
(`title`, `period`, `technique`, `element`, `material`, `notes`), con una
motivazione facoltativa. La proposta nasce in stato `pending` e non tocca il
record: solo l'accettazione da parte dell'amministratore ne riporta il valore
sul record. Le proposte vivono in `src/data/suggestions.json`, separate dai
record, e la pipeline di ingest non le tocca mai.

### Chi può accedere al pannello

Il pannello esiste **solo quando il sito gira in locale** (`npm run dev`). Nel
build di produzione la voce di menu non viene generata e il codice del pannello
viene eliminato dal bundle: sul sito pubblicato non è raggiungibile, nemmeno
conoscendo l'indirizzo.

Non è autenticazione, ed è bene essere espliciti sul perché: **un sito statico
non può autenticare nessuno**. Qualunque password messa nel JavaScript sarebbe
leggibile aprendo il sorgente della pagina, e darebbe una falsa sicurezza. Una
vera autenticazione — magic link, due fattori, ruoli — richiede il servizio di
backend descritto più sopra: Supabase Auth o equivalente, con le operazioni di
moderazione eseguite dal server e non dal browser.

Va tenuto presente anche che tutto ciò che sta nel repository è pubblico,
`records.json` compreso: chiunque può leggere i record non ancora approvati e le
loro coordinate. Se questo diventa un problema, il passo successivo è generare
in fase di build un `records.public.json` con i soli record approvati e tenere
l'archivio completo fuori dal sito pubblicato.

### Eliminare una foto

Il pulsante **Elimina** toglie il record dall'archivio e ne registra l'impronta
in `excluded.json`. Il file serve a rendere l'eliminazione definitiva: senza,
il primo reimport della stessa cartella riporterebbe dentro la foto.
L'esportazione dal pannello scarica quindi tre file — `records.json`,
`suggestions.json` ed `excluded.json` — tutti da salvare in `src/data/`.

Le immagini restano su disco finché non si esegue:

```bash
python3 tools/prune_images.py --dry-run   # mostra cosa toglierebbe
python3 tools/prune_images.py             # rimuove
```

Lo stesso strumento ripulisce le derivate lasciate da un ingest interrotto.

## Citare l'archivio

Il file `CITATION.cff` alla radice del repository fornisce a GitHub il pulsante
*Cite this repository*, e la home del sito mostra la citazione pronta da copiare,
in testo semplice e in BibTeX, insieme alla licenza.

L'archivio è archiviato su Zenodo e ha un DOI:

| DOI | A cosa punta | Quando usarlo |
|---|---|---|
| [10.5281/zenodo.22698617](https://doi.org/10.5281/zenodo.22698617) | sempre l'ultima release | **citazione normale** |
| [10.5281/zenodo.22698618](https://doi.org/10.5281/zenodo.22698618) | release v1.0.0 | per citare la versione esatta consultata |

Citazione:

> Castellazzi, G. (2026). *The Masonry Archive* [Data set]. University of
> Bologna. https://doi.org/10.5281/zenodo.22698617

A ogni nuova release taggata su GitHub, Zenodo crea automaticamente un nuovo DOI
di versione e aggiorna il concept DOI. Dopo una release vanno aggiornati
`version` e `date-released` in `CITATION.cff`, e la costante `VERSION` in
`src/CitationPanel.tsx`; il concept DOI resta invece sempre lo stesso.

Licenza dei contenuti: **CC BY 4.0** per immagini, note e metadati; **MIT** per
il codice dell'applicazione.
