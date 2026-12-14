# App iPhone

L'app sta nel repository `TMAapp`. Non sostituisce il bot: è un secondo ingresso nella stessa quarantena. Una foto inviata dal telefono compare in `/coda` con il marchio `[app]`, si accetta, si rifiuta e si fa entrare nell'archivio con gli stessi comandi di una foto arrivata da Telegram.

Il telefono non scrive su `incoming/` da solo. Parla con `tools/intake_api.py`, e quello chiama `intake_queue.py`.

## Avviare l'API

Sulla macchina che ha già Hermes e la cartella `incoming/` (non su un altro computer: la coda è lì):

```bash
python3 tools/intake_api.py
```

Ascolta su `http://127.0.0.1:8787`. Un controllo:

```bash
curl -s http://127.0.0.1:8787/v1/health
```

Risponde `{"ok": true}`.

`MASONRY_API_HOST` e `MASONRY_API_PORT` cambiano indirizzo e porta. Il predefinito resta il solo localhost: l'API non va esposta in chiaro su `0.0.0.0`. `MASONRY_INCOMING` è la stessa variabile della coda, se la quarantena non sta nel repository.

Il codice d'invito è quello del bot:

```bash
python3 tools/intake_queue.py invite
```

Account, hash delle password e sessioni finiscono in `incoming/app_accounts.json` e `incoming/app_sessions.json`, fuori da git come il resto della quarantena. Il profilo ha id `app:…` e non ha una chat Telegram.

## HTTPS verso gli iPhone

Dal telefono, in aula o in cantiere, `127.0.0.1` è il telefono stesso. Serve un HTTPS che arrivi a questa porta, e il portatile con l'API deve restare acceso.

Prova rapida, con un indirizzo temporaneo che cambia a ogni avvio:

```bash
cloudflared tunnel --url http://127.0.0.1:8787
```

L'URL `https://….trycloudflare.com` che stampa va messo in `AppConfig.apiBaseURL` nell'app, poi l'app va ricompilata. Per un indirizzo stabile si usa un tunnel con nome e un dominio proprio, oppure Caddy sullo stesso host:

```caddyfile
archivio.example.com {
    reverse_proxy 127.0.0.1:8787
}
```

## Cosa cambia per la moderazione

Niente, nel gesto. `/coda`, `/accetta`, `/rifiuta`, `/applica` valgono anche per queste foto.

In più, il contributo può avere dei `tags` scelti dallo studente fra il vocabolario `TAGS`. All'`apply`, se il record nuovo non ha ancora tag, quelli dello studente vengono copiati. Il record nasce comunque `pending`: non è pubblico finché non lo approvi dal pannello.

`/avvisa` non manda un messaggio Telegram a chi si è registrato dall'app, perché non ha un id Telegram. Segna la notifica come già gestita, così non resta per sempre fra quelle da spedire. Lo studente lo stato lo legge nell'app (in moderazione, accettata, non accettata, in archivio). `/chiedi` su una foto dell'app risponde che quel contributore non ha una chat.

## Dare l'app alla classe

Il progetto Xcode è `TMAapp/MasonryArchive.xcodeproj`. Prima di archiviarla, in `MasonryArchive/AppConfig.swift` l'`apiBaseURL` deve essere l'HTTPS del tunnel, non `http://127.0.0.1:8787` (quello funziona solo sul simulatore, con l'API su questo Mac).

Per installarla sul proprio iPhone basta collegarlo e premere Run in Xcode, con il proprio Team in Signing. Per gli studenti serve l'Apple Developer Program e TestFlight: i passi stanno nel README di `TMAapp`.
