# Bot Telegram dell'archivio (Hermes)

Due profili [Hermes](https://github.com/NousResearch/hermes-agent), serviti dallo stesso gateway del digital twin di PETRAS ma isolati da esso e fra loro: ognuno ha il suo bot, la sua memoria, i suoi strumenti.

| Profilo | Chi lo usa | Strumenti |
|---|---|---|
| `masonry-contrib` | studenti e ricercatori, ammessi con un codice d'invito | solo i cinque del plugin `masonry_contrib` |
| `masonry-admin` | solo l'amministratore | solo il terminale nel repository; le procedure sono nel suo SOUL |

## Il percorso di una foto

1. Il contributore apre il bot e scrive il codice d'invito (`python3 tools/intake_queue.py invite` per vederlo o cambiarlo). Finche' non lo scrive riceve una risposta fissa e il modello non viene chiamato: e' l'hook `post_gateway_admission` del plugin.
2. Si registra con tre domande (nome e cognome in un messaggio, ruolo, universita' o azienda) e un riepilogo da confermare, che porta anche il consenso a CC BY 4.0 e all'informativa (`correggi` rifa' le domande). Poi invia le foto **come file**, perche' Telegram toglie il GPS alle foto compresse.

Il benvenuto e la fine della registrazione linkano la **guida illustrata**, in italiano (`https://gcastellazzi.github.io/theMasonryArchive/guida/`) o in inglese (`.../guide/`): due pagine del sito non collegate dal menu. A registrazione completata il bot manda anche due figure (invio come file, didascalia). Pagine, figure SVG e PNG per il bot si rigenerano con `python3 tools/make_guide.py` (i PNG li disegna Firefox headless); i testi stanno nello script, in italiano e in inglese.
3. `masonry_submit_photo` controlla tipo reale, dimensione, duplicati e posizione e mette la foto in quarantena in `incoming/` (fuori da git e dal sito).
4. L'amministratore accetta o rifiuta (`tools/intake_queue.py`, oppure chiedendolo al bot admin). `apply` fa passare gli accettati da `ingest_photos.py`: nascono record `pending` con il contributore come autore, da catalogare e approvare dal pannello come gli altri.
5. `notify` avvisa il contributore dell'esito, dallo stesso bot.

Ogni notte alle 2 un cron del profilo admin lancia `tools/propose_tags.py`: un modello di visione locale guarda una dozzina di foto `pending` e scrive proposte di titolo, elemento, tecnica, materiale, epoca e tag in `src/data/suggestions.json`. Si accettano una per una nel pannello admin. **Salvare il pannello prima di sera**: salva `suggestions.json` per intero e cancellerebbe le proposte della notte.

## Sicurezza del bot dei contributori

Il bot parla con persone esterne, quindi i controlli stanno nel codice del plugin, non nelle istruzioni al modello:

- l'identita' viene dal gateway (ID Telegram del mittente), non da un argomento del modello;
- si accettano solo file presenti nella cache degli allegati del profilo, quindi un percorso arbitrario viene rifiutato;
- il tipo si riconosce dai primi byte, non dall'estensione; limite di 25 MB e di 30 foto al giorno;
- memoria del profilo spenta, perche' e' condivisa fra tutti gli utenti;
- solo chat private;
- il profilo e' aperto a tutti su Telegram (`TELEGRAM_ALLOW_ALL_USERS=true` nel suo `.env`, da aggiungere a mano): il filtro e' il codice d'invito.

## Installazione

```bash
bash hermes/install.sh                     # crea o riallinea i profili (rieseguibile)
hermes -p masonry-admin gateway setup      # token del bot admin; utenti: solo il tuo ID
hermes -p masonry-contrib gateway setup    # token del bot contributori; utenti: nessuno, canale home: nessuno
# poi, a mano: TELEGRAM_ALLOW_ALL_USERS=true nel .env del profilo masonry-contrib
python3 tools/intake_queue.py invite CODICE  # il codice d'invito
hermes gateway restart                     # il gateway attivo inizia a servire i due profili
ollama pull qwen3.5:9b && bash hermes/install.sh   # crea il cron delle proposte notturne
```

SOUL e plugin sono link simbolici a questa cartella: dopo un `git pull` basta `hermes gateway restart`.

`intake_queue.py apply` usa la pipeline di ingest, che richiede ImageMagick 7 (comando `magick`).

Ollama va avviato con un contesto di 64k token: Hermes si rifiuta di lavorare con meno di 64.000, e il default di Ollama (4096) non basta comunque per istruzioni, strumenti e una foto. L'API compatibile OpenAI usata da Hermes non permette di chiederne di piu' per singola richiesta, quindi si imposta sul server. Con `qwen3.5:4b` costa circa 2 GB di RAM oltre al modello (solo 8 strati su 32 hanno attenzione completa). `install.sh` imposta `model.context_length: 65536` nei due profili; sul server:

```bash
sudo mkdir -p /etc/systemd/system/ollama.service.d
printf '[Service]\nEnvironment="OLLAMA_CONTEXT_LENGTH=65536"\n' | sudo tee /etc/systemd/system/ollama.service.d/context.conf
sudo systemctl daemon-reload && sudo systemctl restart ollama
```

`propose_tags.py` usa invece l'API nativa di Ollama e chiede solo 8k: di notte il 9B non alloca 64k che non gli servono.

## Modelli su una workstation remota (facoltativo)

Sul portatile che ospita il gateway i modelli sono lenti e il 9B esaurisce la memoria. I due profili possono usare l'Ollama di una workstation, raggiunto con un tunnel SSH (servizio utente `masonry-ollama-tunnel`, porta locale 11435). La porta di Ollama non viene mai esposta in rete.

- Lato workstation: chiave SSH dedicata con `command="echo solo-tunnel",restrict,port-forwarding,permitopen="127.0.0.1:11434"` (niente comandi, niente altre porte), accesso con password disattivato, porta 22 aperta solo all'IP del portatile.
- Il contesto si incorpora in una variante del modello invece che nelle variabili d'ambiente del server: `curl localhost:11435/api/create -d '{"model":"qwen35-4b-hermes","from":"qwen3.5:4b","parameters":{"num_ctx":65536}}'`.
- Nei profili: `providers.ollama-server` con `api: http://127.0.0.1:11435/v1`, e `model.provider`/`model.base_url`/`model.default` che lo usano. Il bot dei contributori ha l'Ollama locale come riserva (`fallback_providers`); il bot admin no, perche' col 4B locale le sue risposte non arriverebbero in tempo.
- Proposte notturne: `MASONRY_OLLAMA_HOST=http://127.0.0.1:11435 MASONRY_PROPOSALS_LIMIT=100 bash hermes/install.sh`.

## Pubblicare dal bot admin

`/pubblica` mostra cosa cambierebbe sul sito (foto approvate prima e dopo, file di dati, immagini) e controlla che GitHub non abbia commit piu' recenti; `/pubblicaok` fa commit e push. Si pubblicano solo `src/data/` e `public/images/`, mai il codice.

Il push usa una **deploy key** valida solo per questo repository (`~/.ssh/masonry_github`): la parte pubblica va aggiunta una volta in GitHub → Settings → Deploy keys, con *Allow write access*. Si revoca da li' in un clic.

## Resoconto e promemoria

- `/aiutom` mette in cima cosa aspetta una tua mossa, con nomi e motivi (lo stesso testo del riepilogo delle 8).
- `/resoconto [giorni]` (predefinito 7) riassume foto ricevute e decise, nuovi contributori, richieste e cose da fare, e allega un PNG (numeri, mappa delle foto, foto ricevute per giorno) e una pagina HTML con l'elenco completo. Lo stesso resoconto arriva ogni lunedi' alle 8 (cron `masonry-report`). I file restano in `incoming/reports/`, fuori dal repository: contengono i nomi dei contributori. Script: `tools/weekly_report.py`; contorno delle terre in `tools/data/land-110m.json` (Natural Earth, dominio pubblico).
- `/avvisa` manda sia i cambi di stato (accettata, rifiutata, in archivio) sia il link alle foto gia' online, un messaggio per persona. Il link parte solo per le foto presenti su GitHub (`origin/main`), anche se il push e' stato fatto dal terminale; `/pubblicaok` lo manda da se'. Chi ha caricato dall'app iPhone non ha una chat: `/avvisa` segna la notifica come gia' gestita e lo stato lo vede nell'app.

## App iPhone

Un secondo ingresso, accanto al bot. L'API (`python3 tools/intake_api.py`, solo in locale) scrive nella stessa quarantena con canale `app`. Moderazione, ingest e sito non cambiano. Avvio, HTTPS verso i telefoni e TestFlight: [docs/iphone-app.md](../docs/iphone-app.md).

## Revisione delle proposte dal telefono

`/revisione` manda una pagina HTML con una scheda numerata per ogni foto da catalogare che ha proposte aperte: miniatura, valori attuali e proposti, motivazione, campi che mancherebbero per approvarla. Arriva anche da sola alla fine di `/proponi`. Poi si risponde al bot con i numeri della pagina:

- `/approva 1 3 5-8` (o `/approva tutte`): accetta le proposte e approva la foto, se la scheda e' completa (titolo, elemento, tecnica, tag, posizione);
- `/accetta_proposte 2`: accetta le proposte ma lascia la foto da approvare;
- `/scarta 4`: scarta le proposte;
- `/correggi 2 titolo Nuovo titolo`: cambia un campo (titolo, elemento, tecnica, materiale, epoca, note, tag separati da virgole); la proposta per quel campo si chiude.

I numeri restano quelli della pagina finche' non se ne chiede una nuova (`incoming/reports/proposte-numeri.json`). Le foto approvate vanno online con `/pubblica` → `/pubblicaok`. Il pannello aperto nel browser non sovrascrive queste modifiche: va ricaricato. Script: `tools/review_proposals.py`.

`/accetta_tutto [nota]` accetta tutte le foto in coda; poi `/applica` e `/avvisa`.

`/limite` mostra e cambia le foto al giorno per contributore (30 se non cambiato): `/limite 50` per tutti, `/limite Cognome off` senza limite per una persona, `/limite Cognome normale` per togliere l'eccezione. Sta in `incoming/settings.json`.


## Moderare la coda

`/coda` elenca le foto in attesa come `/f1 /accetta1 /rifiuta1 nome.jpg`: 🧱 indica una foto MQI, 📏 una foto con misure, «senza posizione» quelle da collocare. `/rifiutaN` chiede il motivo: il messaggio successivo lo diventa («annulla» lascia la foto in coda), oppure si scrive subito `/rifiuta1 motivo`. I numeri restano quelli dell'ultimo `/coda` (`incoming/reports/coda-numeri.json`): dopo una decisione non scorrono, e una foto gia' decisa viene segnalata.

## Foto MQI: pannello, vista e misure

Se il motivo dello scatto parla di MQI (o qualita'/quality), il bot dei contributori:

1. raggruppa le foto dello stesso invio in un **pannello** (`MQI-AAAA-MM-GG-xxxx`); una foto MQI che arriva entro 6 ore da un pannello porta la domanda «e' lo stesso pannello di prima?»;
2. chiede la **vista** di ogni foto: fronte, spessore, isometrica, elemento (mattone o concio singolo);
3. per fronte, spessore ed elemento offre le **misure**: il contributore rimanda la stessa foto con una retta o un rettangolo disegnati sopra (✏️ di Telegram) e ne scrive la misura; il bot rimanda la foto quotata da confermare. Sull'isometrica le misure non si chiedono: in prospettiva una scala sola non vale.

Pannello e vista finiscono nel campo `mqi` del contributo, le misure nel campo `metric` (scala in mm per pixel dell'originale e segni in coordinate relative 0-1); `/applica` li copia nel record. Il segno lo riconosce `tools/measure.py`, confrontando la foto disegnata con l'originale; se il rettangolo trovato non convince, il bot lo mostra e chiede conferma. L'esportazione verso rapidMQI e' da progettare.

**Esportazione per rapidMQI.** `/pubblica` lancia prima `tools/export_rapidmqi.py`, che per ogni pannello con almeno una foto approvata scrive `public/rapidmqi/<pannello>.json`, un rilievo rapidMQI (schema 2) pronto da aprire: fronte, spessore ed elemento diventano le viste face, section e block, l'isometrica la vista isometric (che rapidMQI non misura). Le foto vengono dagli originali, orientate, ridotte a 2000 px e senza metadati (niente GPS); la misura diventa la scala della vista, un rettangolo anche due righelli b e h e, sull'elemento, le dimensioni l e h. Se per una vista ci sono piu' foto vale quella con la misura, le altre sono citate nella descrizione con il loro link. I file dei pannelli che non hanno piu' foto approvate si cancellano. Il rilievo si apre con `https://gcastellazzi.github.io/rapidMQI/app/?survey=../../theMasonryArchive/rapidmqi/<pannello>.json`.
