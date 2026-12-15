"""The Masonry Archive — comandi diretti del bot admin (/aiutom per l'elenco).

Ogni comando lancia uno script di `tools/` e restituisce l'output cosi' com'e':
nessun modello da interpellare, risposta in un paio di secondi, nessuna
interpretazione da verificare. Per le domande libere resta la chat normale.

Il plugin si abilita solo nel profilo `masonry-admin`, che risponde
esclusivamente all'amministratore. Collegato al profilo con un link simbolico
da `hermes/install.sh`; il percorso reale serve a ritrovare il repository.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

REPO = Path(os.environ.get("MASONRY_REPO") or Path(__file__).resolve().parents[3])
# Telegram tronca oltre 4096 caratteri: si tiene la coda, che di solito e' il riepilogo.
MAX_REPLY = 3800


def _run(*args: str, timeout: int = 120) -> str:
    try:
        result = subprocess.run(
            ["python3", *args], cwd=REPO, capture_output=True, text=True, timeout=timeout
        )
    except subprocess.TimeoutExpired:
        return f"⏱ Interrotto dopo {timeout} s: {' '.join(args)}"
    output = (result.stdout + ("\n" + result.stderr if result.returncode else "")).strip()
    if len(output) > MAX_REPLY:
        output = "…\n" + output[-MAX_REPLY:]
    return output or "(nessun output)"


def _queue(*args: str, timeout: int = 120) -> str:
    return _run("tools/intake_queue.py", *args, timeout=timeout)


def _queue_json(*args: str):
    """Dati dalla coda, interi: il taglio per Telegram di _run renderebbe il JSON illeggibile."""
    result = subprocess.run(
        ["python3", "tools/intake_queue.py", "--json", *args],
        cwd=REPO, capture_output=True, text=True, timeout=120,
    )
    return json.loads(result.stdout)


def _queue_preview(path: Path) -> Path | None:
    """Anteprima JPEG generata dalla coda (stesso codice usato dal bot dei contributori)."""
    code = ("import sys; sys.path.insert(0, 'tools'); import intake_queue as q; "
            f"p = q.preview_jpeg(__import__('pathlib').Path({str(path)!r})); print(p or '')")
    out = subprocess.run(["python3", "-c", code], cwd=REPO, capture_output=True, text=True, timeout=120)
    found = out.stdout.strip()
    return Path(found) if found else None


def _split(raw: str) -> list[str]:
    try:
        return shlex.split(raw or "")
    except ValueError:
        return (raw or "").split()


def _id_and_note(raw: str) -> tuple[str, str]:
    """`/accetta 3fa2 bella foto` → ("3fa2", "bella foto"): la nota non serve tra virgolette."""
    parts = (raw or "").strip().split(maxsplit=1)
    return (parts[0] if parts else ""), (parts[1].strip() if len(parts) > 1 else "")


# --------------------------------------------------------------------------
# Comandi


def stato(raw: str) -> str:
    del raw
    archive = _run("tools/archive_stats.py", "--next", "5")
    try:
        q = _queue_json("stats")
    except json.JSONDecodeError:
        return archive
    queue = (
        f"\n\n📥 Contributi: {q['pending']} da moderare · {q['accepted']} accettati da applicare · "
        f"{q['toNotify']} da avvisare · {q.get('inviteRequests', 0)} richieste d'invito · "
        f"{q['contributors']} contributori"
    )
    if q.get("deletionRequests"):
        queue += f"\n⚠️ {len(q['deletionRequests'])} richieste di cancellazione con record pubblicati"
    return archive + queue


# Comandi /f1…/f10: Telegram rende cliccabile solo un comando senza argomenti
# ("/foto 418af7" no, "/f1" si'), e Hermes rifiuta i comandi non registrati,
# quindi gli slot si registrano in anticipo e puntano all'n-esima foto in attesa.
SLOTS = 10


def _pending() -> list[dict]:
    try:
        rows = _queue_json("list", "--status", "pending")
    except json.JSONDecodeError:
        return []
    return sorted(rows, key=lambda r: r["createdAt"])


# I numeri di /f1, /accetta1, /rifiuta1 sono quelli dell'ultimo elenco di /coda,
# salvati qui: dopo una decisione non scorrono, quindi /rifiuta2 toccato nello
# stesso elenco resta la foto che si vedeva accanto, non quella che ne ha preso il posto.
QUEUE_NUMBERS = REPO / "incoming" / "reports" / "coda-numeri.json"


def _numbered(rows: list[dict]) -> None:
    QUEUE_NUMBERS.parent.mkdir(parents=True, exist_ok=True)
    QUEUE_NUMBERS.write_text(json.dumps([r["id"] for r in rows[:SLOTS]]))


def _slot_entry(n: int) -> tuple[dict | None, str]:
    """Foto n. n dell'ultimo /coda, se e' ancora in attesa; altrimenti il motivo."""
    rows = _pending()
    try:
        ids = json.loads(QUEUE_NUMBERS.read_text())
    except (OSError, ValueError):
        _numbered(rows)
        ids = [r["id"] for r in rows[:SLOTS]]
    if n > len(ids):
        return None, f"Non c'e' una foto n. {n} nell'ultimo elenco: /coda per quello aggiornato."
    row = next((r for r in rows if r["id"] == ids[n - 1]), None)
    if row is None:
        return None, f"La foto n. {n} e' gia' stata decisa: /coda per l'elenco aggiornato."
    return row, ""


MQI_VIEWS = {"front": "fronte", "thickness": "spessore", "isometric": "isometrica", "unit": "elemento"}


def coda(raw: str) -> str:
    del raw
    rows = _pending()
    _numbered(rows)
    if not rows:
        return "📥 Nessuna foto da moderare."
    lines = ["📥 Foto da moderare — /f vedi · /accetta · /rifiuta (ti chiedo il motivo)", ""]
    for n, row in enumerate(rows, 1):
        mark = ((" 🧱" if row.get("mqi") else "") + (" 📏" if row.get("metric") else "")
                + ("" if row.get("lat") is not None else " · senza posizione"))
        slot = f"/f{n} /accetta{n} /rifiuta{n}" if n <= SLOTS else f"/foto {row['id'][:6]}"
        lines.append(f"{slot} {row['originalName']}{mark}")
    if len(rows) > SLOTS:
        lines.append(f"\nDecise queste {SLOTS}, /coda mostra le successive.")
    return "\n".join(lines)


def foto(raw: str) -> str:
    submission_id, _ = _id_and_note(raw)
    if not submission_id:
        return "Uso: /foto <id>, oppure tocca /f1, /f2… nell'elenco di /coda"
    try:
        entry = _queue_json("show", submission_id)
    except json.JSONDecodeError:
        return _queue("show", submission_id)
    person = entry.get("contributor") or {}
    where = (f"{entry['lat']:.5f}, {entry['lng']:.5f} ({entry.get('positionSource')})"
             if entry.get("lat") is not None else (entry.get("locationHint") or "senza posizione"))
    lines = [
        f"🖼 {entry['originalName']} · {entry['id']} · {entry['status']}",
        f"👤 {person.get('firstName', '?')} {person.get('lastName', '')} — {person.get('role', '')}, {person.get('affiliation', '')}",
        f"📍 {where}",
        f"📅 {entry.get('capturedAt') or 'data sconosciuta'} · {entry.get('camera') or 'fotocamera sconosciuta'}",
    ]
    if entry.get("notes"):
        lines.append(f"💬 {entry['notes']}")
    if entry.get("mqi"):
        view = MQI_VIEWS.get(entry["mqi"].get("view"), entry["mqi"].get("view"))
        lines.append(f"🧱 MQI: pannello {entry['mqi'].get('panel')}, vista {view}")
    if entry.get("metric"):
        m = entry["metric"]
        sizes = " × ".join(f"{x['mm'] / 10:g} cm" for x in m["shapes"][0]["measures"])
        lines.append(f"📏 {sizes} · 1 px = {m['mmPerPx']:.2f} mm"
                     + (" · ⚠️ prospettiva" if m.get("warnings") else ""))
    try:
        ids = json.loads(QUEUE_NUMBERS.read_text())
    except (OSError, ValueError):
        ids = []
    n = ids.index(entry["id"]) + 1 if entry["id"] in ids else 0
    if entry.get("status") == "pending" and n:
        lines.append(f"\n/accetta{n}  ·  /rifiuta{n} (ti chiedo il motivo)")
    else:
        lines.append(f"\n/accetta {entry['id'][:6]} [nota]  ·  /rifiuta {entry['id'][:6]} <motivo>")
    lines.append(f"Chiedere all'autore: /chiedi {entry['id'][:6]} posizione   (o una domanda al posto di posizione)")
    # Telegram non mostra l'HEIC degli iPhone: si manda un'anteprima JPEG.
    original = Path(entry["path"])
    if original.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
        lines.append(f"MEDIA:{original}")
    else:
        preview = _queue_preview(original)
        lines.append(f"MEDIA:{preview}" if preview else f"(anteprima non disponibile: {original.name})")
    return "\n".join(lines)


def accetta(raw: str) -> str:
    submission_id, note = _id_and_note(raw)
    if not submission_id:
        return "Uso: /accetta <id> [nota per il contributore]"
    args = ["accept", submission_id] + (["--note", note] if note else [])
    out = _queue(*args)
    return ("✅ Accettata. /applica per farla entrare nell'archivio, /avvisa per informare il contributore."
            if '"status": "accepted"' in out else out)


def rifiuta(raw: str) -> str:
    submission_id, note = _id_and_note(raw)
    if not submission_id or not note:
        return "Uso: /rifiuta <id> <motivo>  (il motivo arriva al contributore)"
    out = _queue("reject", submission_id, "--note", note)
    return "🗑 Rifiutata: file eliminato, impronta in excluded.json. /avvisa per informare il contributore." \
        if '"status": "rejected"' in out else out


def applica(raw: str) -> str:
    del raw
    # Geocodifica (1 richiesta al secondo) e derivate: qualche secondo per foto.
    return _queue("apply", timeout=1800)


def avvisa(raw: str) -> str:
    """Cambi di stato (accettata, rifiutata, in archivio) e link alle foto gia' online."""
    del raw
    try:
        linked = _queue_json("notify-published")
        changed = _queue_json("notify")
    except (ValueError, OSError):
        return "⚠️ Avvisi non riusciti:\n" + _queue("notify")
    if not linked and not changed:
        return "✉️ Nessun contributore da avvisare."
    lines = ["✉️ Avvisi inviati"]
    if linked:
        lines += ["Link alle foto pubblicate:"] + [f"• {who}" for who in linked]
    if changed:
        lines += ["Cambi di stato:"] + [f"• {row}" for row in changed]
    return "\n".join(lines)


def _requests() -> list[dict]:
    try:
        rows = _queue_json("requests")
    except json.JSONDecodeError:
        return []
    return sorted(rows, key=lambda r: r["createdAt"])


def richieste(raw: str) -> str:
    del raw
    rows = _requests()
    if not rows:
        return "🙋 Nessuna richiesta d'invito in attesa."
    lines = ["🙋 Richieste d'invito — tocca /ammetti… per accettare", ""]
    for n, row in enumerate(rows, 1):
        slot = f"/ammetti{n}" if n <= SLOTS else f"/ammetti {row['id']}"
        lines.append(f"{slot}  @{row['telegramUsername'] or '—'} · {row['createdAt'][:10]}\n    {row['text']}")
    lines.append(f"\nPer respingere: /respingi <id> [motivo]  (id: {', '.join(r['id'] for r in rows[:SLOTS])})")
    return "\n".join(lines)


def ammetti(raw: str) -> str:
    request_id, note = _id_and_note(raw)
    if not request_id:
        return "Uso: /ammetti <id> [messaggio]"
    out = _queue("approve-request", request_id, *(["--note", note] if note else []))
    return "✅ Accesso concesso: la persona ha ricevuto il benvenuto e la scelta della lingua." \
        if '"status": "approved"' in out else out


def respingi(raw: str) -> str:
    request_id, note = _id_and_note(raw)
    if not request_id:
        return "Uso: /respingi <id> [motivo]"
    out = _queue("reject-request", request_id, *(["--note", note] if note else []))
    return "Richiesta respinta, la persona e' stata avvisata." if '"status": "rejected"' in out else out


def invito(raw: str) -> str:
    args = _split(raw)[:1]
    try:
        current = _queue_json("invite", *args)
    except json.JSONDecodeError:
        return _queue("invite", *args)
    if current["open"]:
        return "🔓 Nessun codice: chiunque puo' registrarsi. /invito <CODICE> per richiederne uno."
    return f"🔑 Codice d'invito: {current['inviteCode']}\n/invito <NUOVO> per cambiarlo · /invito off per aprire a tutti"


# --------------------------------------------------------------------------
# Pubblicazione su GitHub
#
# Solo i dati dell'archivio (src/data, public/images): il codice si committa a
# mano, cosi' una modifica a meta' non finisce online da un comando del bot. Il
# push usa una deploy key, valida solo per questo repository e revocabile da
# GitHub (Settings → Deploy keys); il remote https resta com'e' per l'uso normale.

DATA_PATHS = ["src/data", "public/images", "public/rapidmqi"]
GITHUB_SSH = os.environ.get("MASONRY_GITHUB_SSH", "git@github.com:gcastellazzi/theMasonryArchive.git")
DEPLOY_KEY = Path(os.environ.get("MASONRY_DEPLOY_KEY", Path.home() / ".ssh" / "masonry_github"))


def _git(*args: str, ssh: bool = False, timeout: int = 120) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    if ssh:
        env["GIT_SSH_COMMAND"] = (
            f"ssh -i {DEPLOY_KEY} -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=accept-new"
        )
    return subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, timeout=timeout, env=env)


def _approved(ref: str | None) -> int:
    """Foto approvate in records.json, nel file attuale o in un commit."""
    try:
        if ref:
            text = _git("show", f"{ref}:src/data/records.json").stdout
        else:
            text = (REPO / "src" / "data" / "records.json").read_text(encoding="utf-8")
        return sum(1 for record in json.loads(text) if record.get("status") == "approved")
    except (OSError, ValueError):
        return 0


def _publish_check() -> tuple[str, list[str]]:
    """Errore bloccante (o "") e righe di riepilogo delle modifiche da pubblicare."""
    if not DEPLOY_KEY.exists():
        return "Manca la deploy key: vedi hermes/README.md.", []
    fetch = _git("fetch", GITHUB_SSH, "main", ssh=True)
    if fetch.returncode:
        return "GitHub non raggiungibile con la deploy key:\n" + fetch.stderr.strip()[-500:], []
    behind = _git("rev-list", "--count", "HEAD..FETCH_HEAD").stdout.strip()
    if behind not in ("", "0"):
        return (f"Su GitHub ci sono {behind} commit che qui mancano (es. pushati dal Mac). "
                "Sincronizza prima con git pull, poi riprova."), []
    # I pannelli MQI per rapidMQI si rigenerano dalle foto approvate prima di ogni confronto.
    exported = subprocess.run([sys.executable, str(REPO / "tools" / "export_rapidmqi.py"), "--json"],
                              cwd=REPO, capture_output=True, text=True, timeout=600)
    if exported.returncode:
        return "Esportazione per rapidMQI non riuscita:\n" + exported.stderr.strip()[-500:], []
    changed = [line for line in _git("status", "--porcelain", "--", *DATA_PATHS).stdout.splitlines() if line.strip()]
    if not changed:
        return "", []
    images = sum(1 for line in changed if "public/images/" in line)
    data = [line[3:] for line in changed if "src/data/" in line]
    lines = [f"Foto approvate: {_approved('HEAD')} → {_approved(None)}"]
    if data:
        lines.append("Dati: " + ", ".join(Path(path).name for path in data))
    if images:
        lines.append(f"Immagini nuove o cambiate: {images}")
    panels = sum(1 for line in changed if "public/rapidmqi/" in line)
    if panels:
        lines.append(f"Pannelli MQI per rapidMQI: {panels}")
    others = [line[3:] for line in _git("status", "--porcelain").stdout.splitlines()
              if line.strip() and not any(line[3:].startswith(path) for path in DATA_PATHS)]
    if others:
        lines.append(f"(non inclusi: {len(others)} file di codice o altro, da committare a mano)")
    return "", lines


def pubblica(raw: str) -> str:
    del raw
    error, lines = _publish_check()
    if error:
        return "⚠️ " + error
    if not lines:
        return "Niente da pubblicare: i dati dell'archivio sono gia' su GitHub."
    return "📦 Da pubblicare sul sito\n" + "\n".join(lines) + "\n\nConferma con /pubblicaok"


def pubblicaok(raw: str) -> str:
    del raw
    error, lines = _publish_check()
    if error:
        return "⚠️ " + error
    if not lines:
        # Dati gia' su GitHub (magari pushati dal terminale): restano da mandare i link.
        notified = _queue_json("notify-published")
        told = f"\n✉️ Avvisati con il link: {', '.join(notified)}" if notified else ""
        return "Niente da pubblicare: i dati sono gia' su GitHub." + told
    approved_before, approved_now = _approved("HEAD"), _approved(None)
    _git("add", "--", *DATA_PATHS)
    message = f"Archive data: {approved_now} approved photos ({approved_now - approved_before:+d})"
    commit = _git("commit", "-m", message, "--", *DATA_PATHS)
    if commit.returncode:
        return "⚠️ Commit non riuscito:\n" + (commit.stderr or commit.stdout).strip()[-800:]
    push = _git("push", GITHUB_SSH, "HEAD:main", ssh=True, timeout=300)
    if push.returncode:
        return ("⚠️ Commit fatto in locale ma push non riuscito:\n" + push.stderr.strip()[-800:]
                + "\n\nRiprova /pubblicaok, oppure git push dal terminale.")
    _git("fetch", "origin")  # aggiorna origin/main (lettura anonima, repository pubblico)
    sha = _git("rev-parse", "--short", "HEAD").stdout.strip()
    # Gli autori delle foto appena pubblicate ricevono il link (la pagina e' online in 2-3 minuti).
    try:
        notified = _queue_json("notify-published")
    except (ValueError, OSError):
        notified = []
    told = f"\n✉️ Avvisati con il link: {', '.join(notified)}" if notified else ""
    return f"✅ Pubblicato ({sha}): {message}.\nIl sito si aggiorna in 2–3 minuti.{told}"


def contributori(raw: str) -> str:
    """Chi ha contribuito dal bot (foto per stato) e gli autori presenti nell'archivio."""
    del raw
    try:
        people = _queue_json("contributors")
        sent = _queue_json("list")
    except json.JSONDecodeError:
        return "⚠️ Coda dei contributi non leggibile."
    by_person: dict[str, dict[str, int]] = {}
    for entry in sent:
        counts = by_person.setdefault(entry["contributorId"], {})
        counts[entry["status"]] = counts.get(entry["status"], 0) + 1
    labels = (("pending", "da moderare"), ("accepted", "accettate"), ("ingested", "in archivio"), ("rejected", "rifiutate"))
    rows = []
    for person in people:
        counts = by_person.get(person["id"], {})
        detail = " · ".join(f"{counts[k]} {label}" for k, label in labels if counts.get(k))
        rows.append((sum(counts.values()), f"{person.get('firstName', '')} {person.get('lastName', '')}".strip(),
                     f"{person.get('role', '')}, {person.get('affiliation', '')}", detail))
    rows.sort(key=lambda row: (-row[0], row[1].lower()))
    lines = [f"👥 Contributori dal bot: {len(rows)}"]
    lines += [f"• {name} ({who}) — {total} foto" + (f": {detail}" if detail else "") for total, name, who, detail in rows]
    if not rows:
        lines.append("nessuno per ora")

    try:
        records = json.loads((REPO / "src" / "data" / "records.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        records = []
    authors: dict[str, list[int]] = {}
    for record in records:
        tally = authors.setdefault(record.get("author") or "(senza autore)", [0, 0])
        tally[0] += 1
        tally[1] += record.get("status") == "approved"
    lines += ["", f"🗂 Autori nell'archivio: {len(authors)}"]
    lines += [f"• {name} — {total} foto, {approved} approvate"
              for name, (total, approved) in sorted(authors.items(), key=lambda item: -item[1][0])]
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Proposte di catalogazione su richiesta
#
# Lo stesso lavoro del cron notturno (tools/propose_tags.py), lanciato subito.
# Dura minuti, quindi parte staccato: il comando risponde, e il riepilogo arriva
# dal bot admin quando ha finito.

def _local_setting(key: str, default: str) -> str:
    """Impostazioni di questa macchina in hermes/local.env (es. l'Ollama della workstation)."""
    env = REPO / "hermes" / "local.env"
    for line in env.read_text().splitlines() if env.exists() else []:
        name, _, value = line.partition("=")
        if name.strip() == key:
            return value.strip()
    return os.environ.get(key, default)


def _awaiting_proposals() -> list[str]:
    try:
        records = json.loads((REPO / "src" / "data" / "records.json").read_text(encoding="utf-8"))
        suggestions = json.loads((REPO / "src" / "data" / "suggestions.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    done = {s["recordId"] for s in suggestions if str(s.get("author", "")).startswith("Hermes")}
    return [r["id"] for r in records
            if r.get("status") == "pending" and r["id"] not in done
            and (not r.get("title") or not r.get("tags"))
            and (REPO / "public" / r.get("thumbnail", "")).is_file()]


def proponi(raw: str) -> str:
    if subprocess.run(["pgrep", "-f", "[p]ropose_tags.py"], capture_output=True).returncode == 0:
        return "⏳ Le proposte stanno gia' girando: il riepilogo arriva qui quando finiscono."
    waiting = _awaiting_proposals()
    if not waiting:
        return "Nessuna foto da catalogare senza proposte: niente da fare."
    limit = int(raw.strip()) if raw.strip().isdigit() else int(_local_setting("MASONRY_PROPOSALS_LIMIT", "100"))
    host = _local_setting("MASONRY_OLLAMA_HOST", "http://127.0.0.1:11434")
    # Output in un file e invio solo se non vuoto: hermes send con stdin vuoto non ha senso.
    script = (
        f'out=$(mktemp); OLLAMA_HOST="{host}" python3 tools/propose_tags.py --limit {limit} > "$out" 2>&1; '
        f'[ -s "$out" ] && hermes -p masonry-admin send -q --to telegram --file "$out" '
        # Subito dopo, la pagina da rivedere sul telefono (/approva, /scarta… con i suoi numeri).
        f'&& hermes -p masonry-admin send -q --to telegram "$(python3 tools/review_proposals.py --telegram doc)"; '
        f'rm -f "$out"'
    )
    subprocess.Popen(["bash", "-c", script], cwd=REPO, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    n = min(limit, len(waiting))
    return (f"🔎 Avviate le proposte per {n} foto (circa {max(1, n * 30 // 60)} min sulla workstation).\n"
            "Ti scrivo qui quando hanno finito. Nel frattempo salva il lavoro nel pannello: "
            "quando arrivano le proposte la pagina si ricarica.")


# --------------------------------------------------------------------------
# Proposte di catalogazione, domande agli autori, richieste di modifica


def _reviewable() -> list[tuple[dict, list[dict]]]:
    """Foto da catalogare con proposte aperte (stesso criterio del pannello), le piu' vecchie prima."""
    try:
        records = json.loads((REPO / "src" / "data" / "records.json").read_text(encoding="utf-8"))
        suggestions = json.loads((REPO / "src" / "data" / "suggestions.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    by_record: dict[str, list[dict]] = {}
    for item in suggestions:
        if item.get("status") == "pending":
            by_record.setdefault(item["recordId"], []).append(item)
    return [(r, by_record[r["id"]]) for r in records
            if r.get("status") != "approved" and r["id"] in by_record]


def proposte(raw: str) -> str:
    del raw
    rows = _reviewable()
    if not rows:
        return "Nessuna proposta da esaminare."
    lines = [f"🔎 Proposte da esaminare: {len(rows)} foto — tocca /p… per vederle", ""]
    for n, (record, items) in enumerate(rows[:SLOTS], 1):
        title = next((i["value"] for i in items if i.get("field") == "title"), record.get("title") or "")
        lines.append(f"/p{n}  {record.get('location') or record['id']} — {title[:50]} ({len(items)})")
    if len(rows) > SLOTS:
        lines.append(f"… e altre {len(rows) - SLOTS}: per vederle tutte e approvarle: /revisione")
    return "\n".join(lines)


def _proposal_slot(n: int):
    def show(raw: str) -> str:
        del raw
        rows = _reviewable()
        if n > len(rows):
            return f"Non c'e' una foto n. {n} con proposte: /proposte per l'elenco aggiornato."
        record, items = rows[n - 1]
        lines = [f"🔎 {record.get('location') or '—'} · {record['id']}"]
        fields = [i for i in items if i.get("kind") == "text"]
        tags = [i["value"] for i in items if i.get("kind") == "tag"]
        lines += [f"• {i['field']}: {i['value']}" for i in fields]
        if tags:
            lines.append("• tag: " + ", ".join(tags))
        authors = sorted({i.get("author", "?") for i in items})
        lines.append(f"\nDa: {', '.join(authors)}")
        why = next((i.get("rationale") for i in items if i.get("rationale")), "")
        if why:
            lines.append(f"Perche': {why[:300]}")
        author = _author_of(record["id"])
        if author:
            lines.append(f"\nAutore: {author}. Per scrivere all'autore:\n/chiedi p{n} posizione   oppure   /chiedi p{n} seguito dalla domanda")
        else:
            lines.append("\nFoto non arrivata dal bot: l'autore non si puo' contattare da qui.")
        lines.append("Per accettarle, scartarle o approvare: /revisione (pagina con i numeri da usare).")
        thumb = REPO / "public" / record.get("thumbnail", "")
        if thumb.is_file():
            preview = _queue_preview(thumb)
            if preview:
                lines.append(f"MEDIA:{preview}")
        return "\n".join(lines)
    return show


def _author_of(record_id: str) -> str:
    """Nome dell'autore se la foto e' arrivata dal bot (solo allora lo si puo' contattare)."""
    try:
        for entry in _queue_json("list"):
            if entry.get("recordId") == record_id:
                people = {c["id"]: c for c in _queue_json("contributors")}
                person = people.get(entry["contributorId"], {})
                return f"{person.get('firstName', '')} {person.get('lastName', '')}".strip() or "?"
    except (ValueError, OSError):
        pass
    return ""


def _resolve_ref(ref: str) -> str:
    """p1… (foto di /proposte) e f1… (foto di /coda) diventano l'id vero."""
    ref = ref.strip().strip("<>\"'«»").lstrip("/")
    slot = re.fullmatch(r"([pf])(\d+)", ref.lower())
    if slot:
        n = int(slot[2])
        rows = [r["id"] for r, _ in _reviewable()] if slot[1] == "p" else [r["id"] for r in _pending()]
        return rows[n - 1] if 0 < n <= len(rows) else ""
    return ref


def chiedi(raw: str) -> str:
    ref, question = _id_and_note(raw)
    typed = ref
    ref = _resolve_ref(ref)
    question = question.strip().strip("<>").strip()
    if typed and not ref:
        listing = "/proposte" if typed.lower().lstrip("/<").startswith("p") else "/coda"
        return f"⚠️ {typed} non c'e' piu' nell'elenco (si rinumera dopo ogni revisione): controlla {listing}."
    if not ref or not question:
        return ("Uso: /chiedi p1 Ciao, dove hai scattato questa foto?\n"
                "Al posto di p1: f1 (foto di /coda) o l'id del record.\n"
                "Con «posizione» come domanda il bot chiede il luogo all'autore e lo salva nel record:\n"
                "/chiedi p1 posizione")
    code = ("import sys, json; sys.path.insert(0, 'tools'); import intake_queue as q\n"
            "try:\n    e = q.ask_contributor(sys.argv[1], sys.argv[2]); print(json.dumps({'ok': e['originalName']}))\n"
            "except q.IntakeError as err:\n    print(json.dumps({'error': err.message}))")
    out = subprocess.run(["python3", "-c", code, ref, question], cwd=REPO, capture_output=True, text=True, timeout=120)
    try:
        result = json.loads(out.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return "⚠️ " + (out.stderr.strip()[-300:] or "nessuna risposta")
    if "error" in result:
        return "⚠️ " + result["error"]
    return f"📩 Domanda inviata all'autore di «{result['ok']}». La risposta ti arriva qui."


def modifiche(raw: str) -> str:
    del raw
    try:
        changes = [c for c in _queue_json("changes") if c["status"] == "open"]
    except (ValueError, OSError):
        return "⚠️ Elenco delle richieste non leggibile."
    if not changes:
        return "✏️ Nessuna richiesta di modifica aperta."
    lines = ["✏️ Richieste di modifica aperte", ""]
    for c in changes:
        lines.append(f"{c['id']} · {c.get('recordId') or c['submission']} · {c['createdAt'][:10]}\n    {c['request']}")
    lines.append("\nQuando l'hai fatta: /risolta <id> [messaggio per l'autore]")
    return "\n".join(lines)


def risolta(raw: str) -> str:
    change_id, note = _id_and_note(raw)
    if not change_id:
        return "Uso: /risolta <id> [messaggio per l'autore]"
    out = _queue("resolve-change", change_id, *(["--note", note] if note else []))
    return "✅ Richiesta chiusa, l'autore e' stato avvisato." if '"status": "done"' in out else out


def resoconto(raw: str) -> str:
    """Ultimi giorni in sintesi, cosa resta da fare (con nomi), grafico e pagina HTML."""
    days = raw.strip().split()[0] if raw.strip() else "7"
    if not days.isdigit():
        return "Uso: /resoconto [giorni], ad esempio /resoconto 30 (predefinito 7)"
    return _run("tools/weekly_report.py", "--days", days, "--telegram")


def accetta_tutto(raw: str) -> str:
    """Accetta in un colpo tutte le foto in coda (la nota, se c'e', vale per tutte)."""
    note = raw.strip()
    rows = _pending()
    if not rows:
        return "📥 Nessuna foto da moderare."
    done, failed = [], []
    for row in rows:
        out = _queue("accept", row["id"], *(["--note", note] if note else []))
        (done if '"status": "accepted"' in out else failed).append(f"{row['originalName']} ({row['id'][:6]})")
    lines = [f"✅ Accettate {len(done)} foto:"] + [f"• {name}" for name in done]
    if failed:
        lines += ["", f"⚠️ Non accettate ({len(failed)}):"] + [f"• {name}" for name in failed]
    lines += ["", "/applica per farle entrare nell'archivio, poi /avvisa per informare i contributori."]
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Revisione delle proposte dal telefono: pagina HTML numerata (/revisione) e
# comandi che usano quei numeri. Il lavoro e' in tools/review_proposals.py.


def _review(*args: str) -> str:
    return _run("tools/review_proposals.py", "--telegram", *args)


def revisione(raw: str) -> str:
    del raw
    return _review("doc")


def _review_action(action: str, usage: str):
    def run(raw: str) -> str:
        refs = raw.split()
        return _review(action, *refs) if refs else usage
    return run


approva = _review_action("approve", "Uso: /approva 1 3 5-8 oppure /approva tutte (numeri della pagina di /revisione)")
accetta_proposte = _review_action("accept", "Uso: /accetta_proposte 1 3 5-8 (numeri della pagina di /revisione)")
scarta = _review_action("reject", "Uso: /scarta 1 3 5-8 (numeri della pagina di /revisione)")


def correggi(raw: str) -> str:
    parts = raw.split(maxsplit=2)
    if len(parts) < 3:
        return ("Uso: /correggi <n> <campo> <valore>\n"
                "Campi: titolo, elemento, tecnica, materiale, epoca, note, tag (separati da virgole)")
    return _review("set", *parts)


def limite(raw: str) -> str:
    """Foto al giorno per contributore: per tutti, o un'eccezione per una persona."""
    parts = raw.split()
    if len(parts) == 1:
        args = ["limit", parts[0]]
    elif len(parts) > 1:
        args = ["limit", parts[-1], "--who", " ".join(parts[:-1])]
    else:
        args = ["limit"]
    result = subprocess.run(["python3", "tools/intake_queue.py", *args], cwd=REPO,
                            capture_output=True, text=True, timeout=60)
    if result.returncode:
        return "⚠️ " + (result.stderr.strip() or result.stdout.strip())
    data = json.loads(result.stdout)

    def show(value) -> str:
        return "senza limite" if value is None else f"{value} al giorno"

    lines = [f"📸 Limite di foto: {show(data['default'])} per tutti"]
    lines += [f"• {who}: {show(value)}" for who, value in data["exceptions"].items()]
    lines += ["", "/limite 50 — per tutti",
              "/limite Castellazzi off — senza limite per una persona",
              "/limite Castellazzi normale — torna al limite di tutti"]
    return "\n".join(lines)


# Comandi per gruppi, nell'ordine in cui si usano. /aiutom li elenca cosi', e
# in questo ordine finiscono anche nel menu di Telegram.
GROUPS = [
    ("📊 Panoramica", [
        ("resoconto", resoconto, "Resoconto degli ultimi giorni con mappa e grafico: /resoconto [giorni]"),
        ("archivio", stato, "Archivio e contributi in sintesi"),
    ]),
    ("📥 Foto dei contributori", [
        ("coda", coda, "Foto da moderare (/f1… per vederle, /accetta1… per accettarle, /rifiuta1… per rifiutarle)"),
        ("foto", foto, "Dettagli e anteprima di una foto: /foto <id>"),
        ("accetta", accetta, "Accetta una foto: /accetta <id> [nota]"),
        ("accetta_tutto", accetta_tutto, "Accetta tutte le foto in coda: /accetta_tutto [nota]"),
        ("rifiuta", rifiuta, "Rifiuta una foto: /rifiuta <id> <motivo>"),
        ("applica", applica, "Fa entrare nell'archivio le foto accettate"),
        ("avvisa", avvisa, "Avvisa i contributori dell'esito e manda i link alle foto pubblicate"),
    ]),
    ("🔎 Catalogazione", [
        ("proponi", proponi, "Fa proporre al modello titolo, tecnica, tag… alle foto che non li hanno: /proponi [n]"),
        ("revisione", revisione, "Pagina con tutte le proposte numerate, da rivedere sul telefono"),
        ("approva", approva, "Accetta le proposte e approva le foto: /approva 1 3 5-8 | tutte"),
        ("accetta_proposte", accetta_proposte, "Accetta le proposte senza approvare: /accetta_proposte 1 3"),
        ("scarta", scarta, "Scarta le proposte: /scarta 4"),
        ("correggi", correggi, "Cambia un campo: /correggi 2 titolo Nuovo titolo"),
        ("proposte", proposte, "Elenco breve delle proposte (/p1, /p2… una per volta)"),
    ]),
    ("💬 Autori e inviti", [
        ("richieste", richieste, "Richieste d'invito in attesa (/ammetti1… per accettarle)"),
        ("ammetti", ammetti, "Accetta una richiesta d'invito: /ammetti <id>"),
        ("respingi", respingi, "Respinge una richiesta d'invito: /respingi <id> [motivo]"),
        ("invito", invito, "Mostra o cambia il codice d'invito: /invito [CODICE|off]"),
        ("limite", limite, "Foto al giorno per contributore: /limite [nome] [numero|off|normale]"),
        ("contributori", contributori, "Chi ha contribuito e con quante foto"),
        ("chiedi", chiedi, "Chiede qualcosa all'autore di una foto: /chiedi <id> <domanda|posizione>"),
        ("modifiche", modifiche, "Richieste di modifica degli autori"),
        ("risolta", risolta, "Chiude una richiesta di modifica: /risolta <id> [messaggio]"),
    ]),
    ("🌐 Pubblicazione", [
        ("pubblica", pubblica, "Mostra cosa verrebbe pubblicato su GitHub (non pubblica)"),
        ("pubblicaok", pubblicaok, "Pubblica su GitHub i dati dell'archivio (commit + push)"),
    ]),
]
COMMANDS = [command for _, commands in GROUPS for command in commands]


def _slot(n: int):
    def show(raw: str) -> str:
        del raw
        row, why = _slot_entry(n)
        return foto(row["id"]) if row else why
    return show


def _accept_slot(n: int):
    def accept(raw: str) -> str:
        row, why = _slot_entry(n)
        if not row:
            return why
        return f"{row['originalName']} ({row['id'][:6]}): " + accetta(f"{row['id']} {raw}".strip())
    return accept


# /rifiutaN senza motivo: il motivo e' il messaggio successivo, raccolto dal portiere
# (post_gateway_admission) prima che arrivi al modello. In memoria: un riavvio lo annulla.
_REJECTING: dict[str, object] = {}
REJECT_TTL = 15 * 60  # secondi
CANCEL = {"annulla", "no", "stop", "lascia stare"}


def _reject_slot(n: int):
    def reject(raw: str) -> str:
        row, why = _slot_entry(n)
        if not row:
            return why
        if raw.strip():
            return f"{row['originalName']} ({row['id'][:6]}): " + rifiuta(f"{row['id']} {raw}".strip())
        import time

        _REJECTING.clear()
        _REJECTING.update({"id": row["id"], "name": row["originalName"], "at": time.time()})
        return (f"🗑 Motivo del rifiuto di {row['originalName']}? Scrivilo nel prossimo messaggio: "
                "arriva al contributore. (annulla per non rifiutarla)")
    return reject


def gate(platform, source, text, **kwargs):
    """Raccoglie il motivo dopo /rifiutaN; ogni altro messaggio prosegue come sempre."""
    del platform, source, kwargs
    if not _REJECTING:
        return None
    import time

    text = (text or "").strip()
    pending = dict(_REJECTING)
    if text.startswith("/") or time.time() - float(pending["at"]) > REJECT_TTL:
        _REJECTING.clear()  # un altro comando, o una domanda dimenticata: si lascia perdere
        return None
    if not text:
        return None
    _REJECTING.clear()
    if text.lower().strip(".!") in CANCEL:
        return {"action": "handled", "reply": f"Va bene, {pending['name']} resta in coda."}
    reply = f"{pending['name']} ({str(pending['id'])[:6]}): " + rifiuta(f"{pending['id']} {text}")
    return {"action": "handled", "reply": reply}


def _admit_slot(n: int):
    def admit(raw: str) -> str:
        rows = _requests()
        if n > len(rows):
            return f"Non c'e' una richiesta n. {n} in attesa: /richieste per l'elenco aggiornato."
        row = rows[n - 1]
        return f"@{row['telegramUsername'] or '—'} ({row['id']}): " + ammetti(f"{row['id']} {raw}".strip())
    return admit


def aiuto(raw: str) -> str:
    del raw
    lines = ["🧱 The Masonry Archive — comandi", ""]
    # In cima cosa aspetta una tua mossa, con nomi e motivi (lo stesso testo del digest delle 8).
    todo = subprocess.run(["python3", "tools/intake_queue.py", "digest"], cwd=REPO,
                          capture_output=True, text=True, timeout=60).stdout.strip().splitlines()[1:]
    lines += (["📌 Da fare ora:"] + todo if todo else ["✅ Niente in sospeso."]) + [""]
    for title, commands in GROUPS:
        lines.append(title)
        lines += [f"/{name} — {description}" for name, _, description in commands]
        lines.append("")
    lines += ["Per tutto il resto scrivi normalmente: risponde il modello."]
    return "\n".join(lines)


def register(ctx) -> None:
    # Nomi diversi da quelli di PETRAS (/aiuto, /stato sono comandi rapidi del
    # profilo principale e avrebbero la precedenza).
    ctx.register_hook("post_gateway_admission", gate)
    ctx.register_command("aiutom", aiuto, description="Elenco dei comandi dell'archivio")
    for name, handler, description in COMMANDS:
        # Hermes cerca i comandi con i trattini bassi trasformati in trattini
        # (/accetta_tutto → accetta-tutto): si registrano cosi', e su Telegram
        # si scrivono e compaiono nel menu col trattino basso.
        ctx.register_command(name.replace("_", "-"), handler, description=description)
    for n in range(1, SLOTS + 1):
        ctx.register_command(f"f{n}", _slot(n), description=f"Foto n. {n} della coda")
        ctx.register_command(f"accetta{n}", _accept_slot(n), description=f"Accetta la foto n. {n} della coda")
        ctx.register_command(f"rifiuta{n}", _reject_slot(n), description=f"Rifiuta la foto n. {n} della coda (chiede il motivo)")
        ctx.register_command(f"ammetti{n}", _admit_slot(n), description=f"Accetta la richiesta d'invito n. {n}")
        ctx.register_command(f"p{n}", _proposal_slot(n), description=f"Proposte per la foto n. {n}")
