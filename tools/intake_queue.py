#!/usr/bin/env python3
"""Coda dei contributi esterni: foto in attesa di moderazione.

Le foto arrivano dal bot Telegram dei contributori (plugin Hermes in
`hermes/plugins/masonry_contrib/`) oppure dall'app iPhone (`tools/intake_api.py`)
e restano in quarantena in `incoming/`, fuori dal repository e fuori dal sito,
finche' l'amministratore non decide:

    incoming/
      contributors.json   chi ha contribuito (dati personali: mai in git)
      submissions.json    una voce per foto, con stato e decisione
      app_accounts.json   email e hash della password, solo per l'app
      app_sessions.json   sessioni dell'app (hash del token, mai il token)
      files/              i file ricevuti, intatti, EXIF compreso
      originals/          gli originali dei contributi gia' entrati nell'archivio

Il bot non cambia: `submit` scrive `channel: "telegram"` se non gli si dice
altro. L'app scrive `channel: "app"` e un profilo `app:{id}`, senza chat Telegram.

Due cancelli distinti, come nel resto dell'archivio: `accept` ammette il
contributo, `apply` lo fa passare dalla pipeline di ingest e lo trasforma in un
record `pending`, che si cataloga e si approva dal pannello come ogni altro.

Il modulo e' solo libreria standard, perche' gira in due interpreti: quello di
sistema (CLI e bot admin) e quello isolato di Hermes (plugin del bot dei
contributori), che non ha Pillow ne' ImageMagick.

Uso da riga di comando:

    python3 tools/intake_queue.py list [--status pending]
    python3 tools/intake_queue.py show <id>
    python3 tools/intake_queue.py accept <id> [--note "..."]
    python3 tools/intake_queue.py reject <id> --note "motivo"
    python3 tools/intake_queue.py apply [--dry-run]
    python3 tools/intake_queue.py notify [--dry-run]
    python3 tools/intake_queue.py contributors
    python3 tools/intake_queue.py stats
    python3 tools/intake_queue.py invite [CODICE | off]
    python3 tools/intake_queue.py requests
    python3 tools/intake_queue.py approve-request <id> | reject-request <id> [--note "..."]

Ogni comando accetta `--json` per un output leggibile da un altro programma.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import hmac
import json
import re
import os
import secrets
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

ROOT = Path(__file__).resolve().parent.parent
INCOMING = Path(os.environ.get("MASONRY_INCOMING") or ROOT / "incoming").expanduser()
RECORDS = ROOT / "src" / "data" / "records.json"
EXCLUDED = ROOT / "src" / "data" / "excluded.json"
INGEST = ROOT / "tools" / "ingest_photos.py"

# Telegram non scarica file oltre i 20 MB; il margine copre un server locale.
MAX_BYTES = 25 * 1024 * 1024
# Un tetto giornaliero per contributore: abbastanza per una giornata di
# rilievo, troppo poco per riempire il disco per errore o per dispetto.
DAILY_LIMIT = 30

ROLES = ("Student", "PhD candidate", "Researcher", "Professional")
STATUSES = ("pending", "accepted", "rejected", "ingested")
CHANNELS = ("telegram", "app")
# Tag che lo studente puo' allegare dall'app: solo il vocabolario, non testo libero.
MAX_APP_TAGS = 8
MIN_PASSWORD = 8
# Un corso dura piu' di tre mesi: il token nel portachiavi non deve scadere a meta'.
SESSION_DAYS = 180
APP_ACCOUNTS = "app_accounts.json"
APP_SESSIONS = "app_sessions.json"

# Il profilo Hermes che possiede il bot dei contributori: le notifiche partono
# da li', cosi' lo studente le riceve nella stessa chat in cui ha caricato.
CONTRIB_PROFILE = os.environ.get("MASONRY_CONTRIB_PROFILE", "masonry-contrib")
ADMIN_PROFILE = os.environ.get("MASONRY_ADMIN_PROFILE", "masonry-admin")
# Il sito pubblico: le foto approvate hanno un link diretto #/record/<id>.
SITE = os.environ.get("MASONRY_SITE", "https://gcastellazzi.github.io/theMasonryArchive/")


def record_url(record_id: str) -> str:
    return f"{SITE}#/record/{record_id}"


# --------------------------------------------------------------------------
# Archiviazione


def now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _load(path: Path, fallback: Any) -> Any:
    if not path.exists():
        return fallback
    return json.loads(path.read_text(encoding="utf-8"))


def _save(path: Path, payload: Any) -> None:
    """Scrittura atomica: un'interruzione lascia il file vecchio, mai uno a meta'."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


@contextlib.contextmanager
def locked() -> Iterator[None]:
    """Il bot e la riga di comando scrivono gli stessi file: uno alla volta."""
    INCOMING.mkdir(parents=True, exist_ok=True)
    os.chmod(INCOMING, 0o700)
    with (INCOMING / ".lock").open("w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def load_contributors() -> dict[str, dict[str, Any]]:
    return _load(INCOMING / "contributors.json", {})


def load_submissions() -> list[dict[str, Any]]:
    return _load(INCOMING / "submissions.json", [])


def contributor_key(telegram_user_id: str | int) -> str:
    return f"telegram:{telegram_user_id}"


# --------------------------------------------------------------------------
# Riconoscimento del file

# Firma iniziale → (estensione, MIME). L'estensione dichiarata non conta:
# un PDF rinominato .jpg resta un PDF.
def sniff(head: bytes) -> tuple[str, str] | None:
    if head.startswith(b"\xff\xd8\xff"):
        return ".jpg", "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png", "image/png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp", "image/webp"
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        return ".tif", "image/tiff"
    if head[4:8] == b"ftyp" and head[8:12] in (b"heic", b"heix", b"hevc", b"heim", b"heis", b"mif1", b"msf1"):
        return ".heic", "image/heic"
    return None


def sha1_of(path: Path) -> str:
    digest = hashlib.sha1()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


# --------------------------------------------------------------------------
# EXIF minimo: posizione, data e fotocamera, senza dipendenze.
#
# Basta per dire subito allo studente se la foto ha perso il GPS (succede
# quando Telegram la riceve come "foto" invece che come "file"). La lettura
# completa la fa comunque `ingest_photos.py` al momento di `apply`.

_TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 9: 4, 10: 8}


def _find_tiff(data: bytes, ext: str) -> bytes | None:
    if ext == ".tif":
        return data
    if ext == ".jpg":
        pos = 2
        while pos + 4 <= len(data) and data[pos] == 0xFF:
            marker = data[pos + 1]
            if marker in (0xD9, 0xDA):  # fine immagine o inizio dei dati compressi
                break
            size = struct.unpack(">H", data[pos + 2 : pos + 4])[0]
            segment = data[pos + 4 : pos + 2 + size]
            if marker == 0xE1 and segment.startswith(b"Exif\x00\x00"):
                return segment[6:]
            pos += 2 + size
        return None
    # HEIC, PNG (eXIf) e WebP (EXIF): il blocco TIFF e' riconoscibile dalla firma.
    for prefix in (b"Exif\x00\x00II*\x00", b"Exif\x00\x00MM\x00*"):
        at = data.find(prefix)
        if at >= 0:
            return data[at + 6 :]
    for chunk in (b"eXIf", b"EXIF"):
        at = data.find(chunk)
        if at >= 0 and data[at + 8 : at + 12] in (b"II*\x00", b"MM\x00*"):
            return data[at + 8 :]
    return None


def _read_ifd(tiff: bytes, offset: int, endian: str) -> dict[int, Any]:
    entries: dict[int, Any] = {}
    if offset + 2 > len(tiff):
        return entries
    count = struct.unpack(endian + "H", tiff[offset : offset + 2])[0]
    for index in range(min(count, 512)):
        base = offset + 2 + index * 12
        if base + 12 > len(tiff):
            break
        tag, kind, n = struct.unpack(endian + "HHI", tiff[base : base + 8])
        size = _TYPE_SIZE.get(kind, 0) * n
        if not size:
            continue
        if size <= 4:
            raw = tiff[base + 8 : base + 8 + size]
        else:
            ptr = struct.unpack(endian + "I", tiff[base + 8 : base + 12])[0]
            raw = tiff[ptr : ptr + size]
        if len(raw) < size:
            continue
        if kind == 2:
            entries[tag] = raw.split(b"\x00", 1)[0].decode("latin-1").strip()
        elif kind == 3:
            entries[tag] = struct.unpack(endian + "H" * n, raw)
        elif kind in (4, 9):
            entries[tag] = struct.unpack(endian + ("I" if kind == 4 else "i") * n, raw)
        elif kind in (5, 10):
            values = struct.unpack(endian + ("I" if kind == 5 else "i") * (2 * n), raw)
            entries[tag] = tuple(values[i] / values[i + 1] if values[i + 1] else 0.0 for i in range(0, len(values), 2))
        else:
            entries[tag] = raw
    return entries


def _degrees(value: Any, ref: Any, negative: str) -> float | None:
    if not isinstance(value, tuple) or len(value) != 3:
        return None
    degrees = value[0] + value[1] / 60 + value[2] / 3600
    return round(-degrees if str(ref).upper().startswith(negative) else degrees, 7)


def read_exif(path: Path, ext: str) -> dict[str, Any]:
    """Posizione, data e fotocamera; chiavi assenti quando l'EXIF non le ha."""
    found: dict[str, Any] = {}
    try:
        tiff = _find_tiff(path.read_bytes(), ext)
        if not tiff or len(tiff) < 8:
            return found
        endian = "<" if tiff[:2] == b"II" else ">"
        ifd0 = _read_ifd(tiff, struct.unpack(endian + "I", tiff[4:8])[0], endian)
        make, model = ifd0.get(0x010F, ""), ifd0.get(0x0110, "")
        if model:
            found["camera"] = model if make and model.startswith(make) else f"{make} {model}".strip()
        if 0x8769 in ifd0:
            exif = _read_ifd(tiff, ifd0[0x8769][0], endian)
            stamp = exif.get(0x9003) or ifd0.get(0x0132)
            if stamp and len(stamp) >= 19:
                iso = stamp[:10].replace(":", "-") + "T" + stamp[11:19]
                offset = exif.get(0x9011)
                found["capturedAt"] = iso + (offset if isinstance(offset, str) and len(offset) == 6 else "")
        if 0x8825 in ifd0:
            gps = _read_ifd(tiff, ifd0[0x8825][0], endian)
            lat = _degrees(gps.get(2), gps.get(1, "N"), "S")
            lng = _degrees(gps.get(4), gps.get(3, "E"), "W")
            if lat is not None and lng is not None and (lat, lng) != (0.0, 0.0):
                found["lat"], found["lng"] = lat, lng
    except (struct.error, IndexError, ValueError, OSError):
        pass
    return found


# --------------------------------------------------------------------------
# Operazioni usate dal bot dei contributori


class IntakeError(Exception):
    """Errore da riferire al contributore: `code` per il bot, `message` per le persone."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def public_profile(contributor: dict[str, Any]) -> dict[str, Any]:
    keys = ("firstName", "lastName", "affiliation", "role", "orcid", "lab", "email", "language", "acceptedTermsAt")
    return {key: contributor.get(key) for key in keys if contributor.get(key)}


def register_contributor(user_id: str, username: str, fields: dict[str, Any]) -> dict[str, Any]:
    first, last = (fields.get("firstName") or "").strip(), (fields.get("lastName") or "").strip()
    affiliation = (fields.get("affiliation") or "").strip()
    role = (fields.get("role") or "").strip()
    if not (first and last and affiliation):
        raise IntakeError("missing_fields", "Servono nome, cognome e affiliazione.")
    if role not in ROLES:
        raise IntakeError("bad_role", f"Il ruolo deve essere uno fra: {', '.join(ROLES)}.")
    if not fields.get("acceptTerms"):
        raise IntakeError(
            "terms_not_accepted",
            "Per caricare foto bisogna accettare la licenza CC BY 4.0 e l'informativa privacy.",
        )
    with locked():
        contributors = load_contributors()
        key = contributor_key(user_id)
        current = contributors.get(key, {"id": key, "createdAt": now(), "blocked": False})
        if current.get("blocked"):
            raise IntakeError("blocked", "Questo account non puo' piu' contribuire.")
        current.update(
            {
                "telegramUserId": str(user_id),
                "telegramUsername": username or current.get("telegramUsername", ""),
                "firstName": first[:80],
                "lastName": last[:80],
                "affiliation": affiliation[:160],
                "role": role,
                "orcid": (fields.get("orcid") or "").strip()[:40],
                "lab": (fields.get("lab") or "").strip()[:160],
                "email": (fields.get("email") or "").strip()[:160],
                "language": _language(fields.get("language")) or current.get("language") or get_language(user_id),
                "acceptedTermsAt": current.get("acceptedTermsAt") or now(),
                "updatedAt": now(),
            }
        )
        contributors[key] = current
        _save(INCOMING / "contributors.json", contributors)
        return current


def get_contributor(user_id: str) -> dict[str, Any] | None:
    """Profilo dal id Telegram, oppure da un id gia' completo `app:…`."""
    key = str(user_id)
    if not key.startswith("app:"):
        key = contributor_key(user_id)
    return load_contributors().get(key)


# --------------------------------------------------------------------------
# Codice d'invito
#
# Il bot e' aperto a chiunque su Telegram, ma chi non e' registrato deve prima
# scrivere il codice d'invito (uno per corso o per gruppo, si cambia quando si
# vuole). Senza codice il plugin risponde con un testo fisso e il modello non
# viene nemmeno chiamato. Codice vuoto = bot aperto a tutti.


def invite_code() -> str:
    return str(_load(INCOMING / "settings.json", {}).get("inviteCode") or "")


def daily_limit(contributor_id: str) -> int | None:
    """Foto al giorno per questo contributore; None = nessun limite.

    In settings.json: "dailyLimit" vale per tutti (predefinito DAILY_LIMIT),
    "dailyLimits" ha le eccezioni per persona; 0 vuol dire senza limite.
    Si cambiano dal bot admin con /limite.
    """
    settings = _load(INCOMING / "settings.json", {})
    value = settings.get("dailyLimits", {}).get(contributor_id, settings.get("dailyLimit", DAILY_LIMIT))
    return int(value) or None


def find_contributor(ref: str) -> dict[str, Any]:
    """Un contributore dall'id, dall'id Telegram, dallo username o da una parte del nome."""
    ref = ref.strip().lstrip("@").lower()
    people = list(load_contributors().values())
    exact = [p for p in people if ref in (p["id"].lower(), str(p.get("telegramUserId", "")),
                                          str(p.get("telegramUsername") or "").lower())]
    if len(exact) == 1:
        return exact[0]
    matches = [p for p in people if ref and ref in f"{p.get('firstName', '')} {p.get('lastName', '')}".lower()]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise IntakeError("not_found", f"Nessun contributore corrisponde a «{ref}».")
    names = ", ".join(f"{p.get('firstName', '')} {p.get('lastName', '')}".strip() for p in matches)
    raise IntakeError("ambiguous", f"«{ref}» corrisponde a piu' persone: {names}. Scrivi anche il cognome.")


def set_daily_limit(value: str, who: str = "") -> dict[str, Any]:
    """value: un numero, 'off' (senza limite) o, per una persona, 'normale' (torna al limite di tutti)."""
    value = value.strip().lower()
    reset = value in ("normale", "default", "reset")
    if not reset and value not in ("off", "0") and not value.isdigit():
        raise IntakeError("bad_limit", "Il limite e' un numero di foto al giorno, oppure off per toglierlo.")
    number = 0 if value in ("off", "0") else (int(value) if value.isdigit() else None)
    person = find_contributor(who) if who else None
    with locked():
        settings = _load(INCOMING / "settings.json", {})
        exceptions = settings.setdefault("dailyLimits", {})
        if person and reset:
            exceptions.pop(person["id"], None)
        elif person:
            exceptions[person["id"]] = number
        elif reset:
            settings.pop("dailyLimit", None)
        else:
            settings["dailyLimit"] = number
        _save(INCOMING / "settings.json", settings)
    return limits()


def limits() -> dict[str, Any]:
    settings = _load(INCOMING / "settings.json", {})
    people = load_contributors()

    def name(key: str) -> str:
        person = people.get(key, {})
        return f"{person.get('firstName', '')} {person.get('lastName', '')}".strip() or key

    return {"default": int(settings.get("dailyLimit", DAILY_LIMIT)) or None,
            "exceptions": {name(k): (int(v) or None) for k, v in settings.get("dailyLimits", {}).items()}}


def set_invite_code(code: str) -> str:
    code = "".join(code.split()).upper()
    if code and len(code) < 6:
        # Il codice si cerca dentro il messaggio: se e' corto, compare per caso.
        raise IntakeError("short_code", "Il codice d'invito deve avere almeno 6 caratteri.")
    with locked():
        settings = _load(INCOMING / "settings.json", {})
        settings["inviteCode"] = code
        _save(INCOMING / "settings.json", settings)
    return code


def is_admitted(user_id: str) -> bool:
    key = contributor_key(user_id)
    return key in load_contributors() or key in _load(INCOMING / "invited.json", {})


def admit(user_id: str) -> None:
    with locked():
        invited = _load(INCOMING / "invited.json", {})
        invited.setdefault(contributor_key(user_id), now())
        _save(INCOMING / "invited.json", invited)


# --------------------------------------------------------------------------
# Lingua e prime battute
#
# La lingua (it/en) si sceglie subito dopo il codice d'invito e vale per i
# messaggi del bot e per le notifiche di esito. Sta in preferences.json, insieme
# al segno che lo sconosciuto ha gia' ricevuto il messaggio di benvenuto, cosi'
# la volta dopo il suo testo si legge come richiesta d'invito.

LANGUAGES = ("it", "en")
_LANGUAGE_WORDS = {
    "it": {"it", "ita", "italiano", "italian", "🇮🇹"},
    "en": {"en", "eng", "english", "inglese", "🇬🇧", "🇺🇸"},
}


def _language(value: Any) -> str:
    value = str(value or "").strip().lower()
    return value if value in LANGUAGES else ""


def language_choice(text: str) -> str:
    """'it' o 'en' se il messaggio e' solo una scelta di lingua, altrimenti ''."""
    word = (text or "").strip().lower().strip(".!")
    return next((lang for lang, words in _LANGUAGE_WORDS.items() if word in words), "")


def _preferences() -> dict[str, dict[str, Any]]:
    return _load(INCOMING / "preferences.json", {})


def _set_preference(user_id: str, **values: Any) -> None:
    with locked():
        prefs = _preferences()
        prefs.setdefault(contributor_key(user_id), {}).update(values)
        _save(INCOMING / "preferences.json", prefs)


def get_language(user_id: str) -> str:
    contributor = get_contributor(user_id) or {}
    return contributor.get("language") or _preferences().get(contributor_key(user_id), {}).get("language", "")


def set_language(user_id: str, language: str) -> str:
    language = _language(language)
    if not language:
        raise IntakeError("bad_language", "Lingue disponibili: it, en.")
    _set_preference(user_id, language=language)
    with locked():
        contributors = load_contributors()
        key = contributor_key(user_id)
        if key in contributors:
            contributors[key]["language"] = language
            _save(INCOMING / "contributors.json", contributors)
    return language


def get_registration(user_id: str) -> dict[str, Any] | None:
    """Stato della registrazione guidata in corso (passo e risposte), se c'e'."""
    return _preferences().get(contributor_key(user_id), {}).get("registration")


def set_registration(user_id: str, state: dict[str, Any] | None) -> None:
    _set_preference(user_id, registration=state)


def was_welcomed(user_id: str) -> bool:
    return bool(_preferences().get(contributor_key(user_id), {}).get("welcomedAt"))


def mark_welcomed(user_id: str) -> None:
    _set_preference(user_id, welcomedAt=now())


# --------------------------------------------------------------------------
# Richieste d'invito
#
# Chi non ha il codice scrive al bot chi e'; la richiesta arriva
# all'amministratore, che la approva (accesso diretto, senza codice) o la rifiuta.


def load_requests() -> list[dict[str, Any]]:
    return _load(INCOMING / "invite_requests.json", [])


def request_invite(user_id: str, username: str, text: str) -> dict[str, Any]:
    text = " ".join((text or "").split())
    with locked():
        requests = load_requests()
        key = contributor_key(user_id)
        if any(r["userId"] == key and r["status"] == "pending" for r in requests):
            raise IntakeError("already_requested", "Richiesta gia' inviata: attendi la risposta.")
        if sum(1 for r in requests if r["userId"] == key) >= 3:
            raise IntakeError("too_many_requests", "Hai gia' inviato troppe richieste.")
        entry = {
            "id": uuid.uuid4().hex[:8],
            "userId": key,
            "telegramUserId": str(user_id),
            "telegramUsername": username or "",
            "text": text[:800],
            "createdAt": now(),
            "status": "pending",
        }
        requests.append(entry)
        _save(INCOMING / "invite_requests.json", requests)
        return entry


def decide_request(request_id: str, approve: bool, note: str = "") -> dict[str, Any]:
    with locked():
        requests = load_requests()
        matches = [r for r in requests if r["id"].startswith(request_id) and r["status"] == "pending"]
        if len(matches) != 1:
            raise IntakeError("not_found", f"richiesta in attesa non trovata o ambigua: {request_id}")
        entry = matches[0]
        entry.update({"status": "approved" if approve else "rejected", "decidedAt": now(), "note": note.strip()})
        _save(INCOMING / "invite_requests.json", requests)
    if approve:
        admit(entry["telegramUserId"])
    text = WELCOME_APPROVED if approve else REQUEST_REJECTED
    if note.strip():
        text += f"\n\n{note.strip()}"
    send_to_contributor(entry["telegramUserId"], text)
    return entry


WELCOME_APPROVED = (
    "✅ Your request has been approved: welcome to The Masonry Archive!\n"
    "Type EN to continue in English.\n\n"
    "✅ La tua richiesta e' stata accettata: benvenuto in The Masonry Archive!\n"
    "Scrivi IT per continuare in italiano."
)
REQUEST_REJECTED = (
    "Your request to join The Masonry Archive was not approved.\n"
    "La tua richiesta di accesso a The Masonry Archive non e' stata accettata."
)


def send_to_contributor(telegram_user_id: str, text: str) -> bool:
    """Messaggio dal bot dei contributori, senza passare dal modello."""
    result = subprocess.run(
        ["hermes", "-p", CONTRIB_PROFILE, "send", "-q", "--to", f"telegram:{telegram_user_id}", text],
        capture_output=True,
    )
    return result.returncode == 0


# --------------------------------------------------------------------------
# Account dell'app
#
# Separati da Telegram: l'id del profilo e' `app:{uuid}`, non `telegram:{id}`.
# La password non sta nel profilo (quello lo legge anche il resoconto) ma in
# app_accounts.json, e in app_sessions.json finisce solo l'hash del token.


def vocabulary_tags() -> list[str]:
    """Lista `TAGS` di src/vocabulary.ts, letta come in propose_tags.vocabulary."""
    source = (ROOT / "src" / "vocabulary.ts").read_text(encoding="utf-8")
    block = re.search(r"export const TAGS = \[(.*?)\];", source, re.S)
    return re.findall(r"'([^']+)'", block.group(1)) if block else []


def normalize_tags(tags: list[str] | None) -> list[str]:
    """Tag ammessi, nell'ordine scelto, senza ripetizioni. Lista vuota se non ce ne sono."""
    if not tags:
        return []
    allowed = set(vocabulary_tags())
    chosen: list[str] = []
    for raw in tags:
        value = str(raw).strip()
        if not value:
            continue
        if value not in allowed:
            raise IntakeError("bad_tag", f"Tag non previsto: {value}.")
        if value not in chosen:
            chosen.append(value)
    if len(chosen) > MAX_APP_TAGS:
        raise IntakeError("too_many_tags", f"Al massimo {MAX_APP_TAGS} tag.")
    return chosen


def load_app_accounts() -> dict[str, dict[str, Any]]:
    return _load(INCOMING / APP_ACCOUNTS, {})


def load_app_sessions() -> list[dict[str, Any]]:
    return _load(INCOMING / APP_SESSIONS, [])


def _email(value: str) -> str:
    return (value or "").strip().lower()


def _valid_email(value: str) -> bool:
    return bool(re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value))


def invite_matches(code: str) -> bool:
    """Vero se il codice e' quello del corso, o se il corso e' aperto (codice vuoto)."""
    expected = invite_code()
    if not expected:
        return True
    given = "".join((code or "").split()).upper()
    if len(given) != len(expected):
        return False
    return hmac.compare_digest(given, expected)


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${digest.hex()}"


def password_matches(password: str, stored: str) -> bool:
    try:
        scheme, salt_hex, digest_hex = stored.split("$", 2)
        if scheme != "scrypt":
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
    except (ValueError, TypeError):
        return False
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return hmac.compare_digest(digest, expected)


def _dummy_password_hash() -> str:
    """Hash vero, di una password che nessuno usa: serve solo a pareggiare i tempi del login."""
    global _DUMMY_PASSWORD_HASH
    if not _DUMMY_PASSWORD_HASH:
        _DUMMY_PASSWORD_HASH = hash_password("not-a-real-password")
    return _DUMMY_PASSWORD_HASH


_DUMMY_PASSWORD_HASH = ""


def _profile_fields(fields: dict[str, Any]) -> dict[str, str]:
    first, last = (fields.get("firstName") or "").strip(), (fields.get("lastName") or "").strip()
    affiliation = (fields.get("affiliation") or "").strip()
    role = (fields.get("role") or "").strip()
    if not (first and last and affiliation):
        raise IntakeError("missing_fields", "Servono nome, cognome e affiliazione.")
    if role not in ROLES:
        raise IntakeError("bad_role", f"Il ruolo deve essere uno fra: {', '.join(ROLES)}.")
    if not fields.get("acceptTerms"):
        raise IntakeError(
            "terms_not_accepted",
            "Per caricare foto bisogna accettare la licenza CC BY 4.0 e l'informativa privacy.",
        )
    language = _language(fields.get("language")) or "it"
    return {
        "firstName": first[:80],
        "lastName": last[:80],
        "affiliation": affiliation[:160],
        "role": role,
        "orcid": (fields.get("orcid") or "").strip()[:40],
        "lab": (fields.get("lab") or "").strip()[:160],
        "language": language,
    }


def _new_session(sessions: list[dict[str, Any]], contributor_id: str) -> str:
    """Aggiunge una sessione e restituisce il token in chiaro. Il file tiene solo l'hash.

    Va chiamata dentro `locked()`: non prende il lucchetto da sola, perche' flock
    sullo stesso processo non si puo' annidare.
    """
    token = secrets.token_urlsafe(32)
    stamp = now()
    expires = (datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS)).replace(microsecond=0).isoformat()
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    kept: list[dict[str, Any]] = []
    mine: list[dict[str, Any]] = []
    for row in sessions:
        if row.get("expiresAt", "") < stamp:
            continue
        if row.get("contributorId") == contributor_id:
            mine.append(row)
        else:
            kept.append(row)
    kept.extend(mine[-9:])
    kept.append({
        "tokenHash": digest,
        "contributorId": contributor_id,
        "createdAt": stamp,
        "expiresAt": expires,
    })
    sessions[:] = kept
    return token


def register_app_account(fields: dict[str, Any]) -> dict[str, Any]:
    """Crea profilo `app:…`, account e una sessione. Restituisce token e profilo."""
    if not invite_matches(str(fields.get("inviteCode") or "")):
        raise IntakeError("bad_invite", "Codice d'invito non valido.")
    profile = _profile_fields(fields)
    email = _email(str(fields.get("email") or ""))
    password = str(fields.get("password") or "")
    if not _valid_email(email):
        raise IntakeError("bad_email", "Serve un indirizzo email valido.")
    if len(password) < MIN_PASSWORD:
        raise IntakeError("bad_password", f"La password deve avere almeno {MIN_PASSWORD} caratteri.")
    with locked():
        accounts = load_app_accounts()
        if email in accounts:
            raise IntakeError("email_taken", "Questa email e' gia' registrata.")
        key = f"app:{uuid.uuid4().hex}"
        stamp = now()
        contributor = {
            "id": key,
            "createdAt": stamp,
            "blocked": False,
            "updatedAt": stamp,
            "acceptedTermsAt": stamp,
            "email": email,
            **profile,
        }
        contributors = load_contributors()
        contributors[key] = contributor
        _save(INCOMING / "contributors.json", contributors)
        accounts[email] = {
            "email": email,
            "passwordHash": hash_password(password),
            "contributorId": key,
            "createdAt": stamp,
        }
        _save(INCOMING / APP_ACCOUNTS, accounts)
        sessions = load_app_sessions()
        token = _new_session(sessions, key)
        _save(INCOMING / APP_SESSIONS, sessions)
    return {"token": token, "contributor": contributor}


def login_app_account(email: str, password: str) -> dict[str, Any]:
    email = _email(email)
    account = load_app_accounts().get(email)
    # Un'email sconosciuta passa comunque da scrypt, cosi' non risponde piu' in fretta.
    stored = account.get("passwordHash") if account else _dummy_password_hash()
    contributor = load_contributors().get(account["contributorId"]) if account else None
    if not account or not contributor or not password_matches(password or "", stored):
        raise IntakeError("bad_login", "Email o password non corrette.")
    if contributor.get("blocked"):
        raise IntakeError("blocked", "Questo account non puo' piu' contribuire.")
    with locked():
        sessions = load_app_sessions()
        token = _new_session(sessions, contributor["id"])
        _save(INCOMING / APP_SESSIONS, sessions)
    return {"token": token, "contributor": contributor}


def contributor_from_app_token(token: str) -> dict[str, Any] | None:
    if not token:
        return None
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    stamp = now()
    match = None
    for row in load_app_sessions():
        stored = row.get("tokenHash") or ""
        if len(stored) == len(digest) and hmac.compare_digest(stored, digest) and row.get("expiresAt", "") >= stamp:
            match = row
            break
    if not match:
        return None
    person = load_contributors().get(match["contributorId"])
    if not person or person.get("blocked"):
        return None
    return person


def submissions_of(contributor_id: str) -> list[dict[str, Any]]:
    return [s for s in load_submissions() if s.get("contributorId") == contributor_id]


def public_submission(entry: dict[str, Any]) -> dict[str, Any]:
    """Quanto l'app puo' mostrare: niente percorso del file, niente impronta."""
    view = {
        "id": entry.get("id"),
        "status": entry.get("status"),
        "originalName": entry.get("originalName") or "",
        "createdAt": entry.get("createdAt"),
        "lat": entry.get("lat"),
        "lng": entry.get("lng"),
        "tags": list(entry.get("tags") or []),
        "notes": entry.get("notes") or "",
        "recordId": entry.get("recordId"),
        "positionSource": entry.get("positionSource"),
        "reviewNote": entry.get("reviewNote") or "",
        "channel": entry.get("channel") or "telegram",
    }
    return view


def submit(
    user_id: str,
    source: Path,
    *,
    original_name: str = "",
    notes: str = "",
    lat: float | None = None,
    lng: float | None = None,
    location_hint: str = "",
    require_position: bool = True,
    channel: str = "telegram",
    tags: list[str] | None = None,
) -> dict[str, Any]:
    """Mette in quarantena una foto. Solleva `IntakeError` se non e' accettabile.

    Con `require_position=False` una foto senza GPS entra lo stesso, e la
    provenienza si chiede subito dopo con `set_position` (flusso guidato del bot).
    `channel` resta `telegram` per il bot. L'app passa `app` e, se vuole, dei tag
    presi dal vocabolario.
    """
    contributor = get_contributor(user_id)
    if not contributor:
        raise IntakeError("not_registered", "Prima di caricare serve la registrazione.")
    if contributor.get("blocked"):
        raise IntakeError("blocked", "Questo account non puo' piu' contribuire.")
    if channel not in CHANNELS:
        raise IntakeError("bad_channel", "Canale sconosciuto.")
    chosen_tags = normalize_tags(tags)

    size = source.stat().st_size
    if not 0 < size <= MAX_BYTES:
        raise IntakeError("too_large", f"Il file supera {MAX_BYTES // (1024 * 1024)} MB o e' vuoto.")
    with source.open("rb") as handle:
        kind = sniff(handle.read(16))
    if not kind:
        raise IntakeError("not_an_image", "Il file non e' un'immagine JPEG, HEIC, PNG, WebP o TIFF.")
    ext, mime = kind

    if (lat is None) != (lng is None):
        raise IntakeError("bad_position", "Servono sia la latitudine sia la longitudine.")
    if lat is not None and not (-90 <= lat <= 90 and -180 <= lng <= 180 and (lat, lng) != (0, 0)):
        raise IntakeError("bad_position", "Coordinate fuori dai limiti geografici.")

    exif = read_exif(source, ext)
    # La posizione serve: senza, la foto non puo' essere pubblicata sulla mappa.
    # Meglio chiederla subito che scoprirlo in moderazione.
    if require_position and "lat" not in exif and lat is None and not location_hint.strip():
        raise IntakeError(
            "missing_position",
            "La foto non contiene coordinate GPS. Invia la foto come FILE (non come foto), "
            "oppure indica il luogo o le coordinate.",
        )

    digest = sha1_of(source)
    with locked():
        submissions = load_submissions()
        mine_today = [
            s for s in submissions
            if s["contributorId"] == contributor["id"] and s["createdAt"][:10] == now()[:10]
        ]
        cap = daily_limit(contributor["id"])
        if cap is not None and len(mine_today) >= cap:
            raise IntakeError("daily_limit", f"Raggiunto il limite di {cap} foto al giorno. Riprova domani.")
        if any(s["sha1"] == digest for s in submissions):
            raise IntakeError("duplicate", "Questa foto e' gia' stata inviata.")
        known = {r.get("sourceHash") for r in _load(RECORDS, [])} | set(_load(EXCLUDED, []))
        if digest in known:
            raise IntakeError("duplicate", "Questa foto e' gia' nell'archivio.")

        submission_id = uuid.uuid4().hex[:12]
        target = INCOMING / "files" / f"{submission_id}{ext}"
        target.parent.mkdir(parents=True, exist_ok=True)
        # Copia, non spostamento: la cache di Hermes ha un suo ciclo di pulizia.
        shutil.copyfile(source, target)
        os.chmod(target, 0o600)

        entry = {
            "id": submission_id,
            "contributorId": contributor["id"],
            "channel": channel,
            "file": f"files/{target.name}",
            "originalName": (original_name or source.name)[:200],
            "bytes": size,
            "contentType": mime,
            "sha1": digest,
            "lat": exif.get("lat", lat),
            "lng": exif.get("lng", lng),
            "positionSource": "exif" if "lat" in exif else ("contributor" if lat is not None else None),
            "locationHint": location_hint.strip()[:200],
            "capturedAt": exif.get("capturedAt"),
            "camera": exif.get("camera"),
            "notes": notes.strip()[:2000],
            "tags": chosen_tags,
            "status": "pending",
            "createdAt": now(),
            "reviewedAt": None,
            "reviewNote": "",
            "recordId": None,
            "notifiedStatus": "pending",
        }
        submissions.append(entry)
        _save(INCOMING / "submissions.json", submissions)
        return entry


_COORD_PART = re.compile(
    r"(-?\d+(?:\.\d+)?)\s*°?\s*(?:(\d+(?:\.\d+)?)\s*['′’]\s*)?(?:(\d+(?:\.\d+)?)\s*(?:\"|″|'')\s*)?([NSEWnsew])?"
)


def parse_coordinates(text: str) -> tuple[float, float] | None:
    """Latitudine e longitudine da come le scrive una persona o le passa Telegram.

    Capisce: la puntina di Telegram ("latitude: 44.50 longitude: 11.33"), i decimali
    ("44.4938, 11.3426"), la virgola decimale e gli emisferi ("44,35958° N, 11,63010° E"),
    gradi-primi-secondi ("44°21'34.5\"N 11°37'48\"E"). None se non sono coordinate.
    """
    text = (text or "").strip()
    pin = re.search(r"latitude:\s*(-?\d+(?:\.\d+)?)\s+longitude:\s*(-?\d+(?:\.\d+)?)", text, re.I)
    if pin:
        lat, lng = float(pin[1]), float(pin[2])
    else:
        if "." not in text:
            text = re.sub(r"(\d),(\d)", r"\1.\2", text)  # virgola decimale all'italiana
        values = []
        for m in _COORD_PART.finditer(text):
            if not m.group(0).strip() or m[1] is None:
                continue
            # Due numeri qualsiasi ("1, 2") non sono una posizione: servono decimali,
            # gradi/primi o l'emisfero.
            if not ("." in m[1] or "°" in m.group(0) or m[2] or m[4]):
                continue
            value = float(m[1]) + float(m[2] or 0) / 60 + float(m[3] or 0) / 3600
            hemisphere = (m[4] or "").upper()
            if hemisphere in ("S", "W"):
                value = -abs(value)
            values.append((value, hemisphere))
            if len(values) == 2:
                break
        if len(values) != 2:
            return None
        (lat, h1), (lng, h2) = values
        if h1 in ("E", "W") or h2 in ("N", "S"):
            lat, lng = lng, lat
    if not (-90 <= lat <= 90 and -180 <= lng <= 180) or (lat, lng) == (0, 0):
        return None
    return round(lat, 7), round(lng, 7)


def set_position(user_id: str, submission_ids: list[str], *, lat: float | None = None,
                 lng: float | None = None, hint: str = "") -> int:
    """Provenienza indicata dal contributore per foto sue arrivate senza GPS."""
    if lat is not None and not (-90 <= lat <= 90 and -180 <= (lng or 0) <= 180):
        raise IntakeError("bad_position", "Coordinate fuori dai limiti geografici.")
    key = contributor_key(user_id)
    with locked():
        submissions = load_submissions()
        changed, records_to_fix = 0, []
        for entry in submissions:
            if entry["id"] in submission_ids and entry["contributorId"] == key and entry["positionSource"] != "exif":
                if lat is not None:
                    entry.update({"lat": lat, "lng": lng, "positionSource": "contributor"})
                    if entry.get("status") == "ingested" and entry.get("recordId"):
                        records_to_fix.append(entry["recordId"])
                entry["locationHint"] = hint.strip()[:200] or entry.get("locationHint", "")
                changed += 1
        _save(INCOMING / "submissions.json", submissions)
    # Foto gia' nell'archivio (es. dopo /chiedi posizione): la posizione va anche nel record.
    if records_to_fix:
        update_record_position(records_to_fix, lat, lng, hint)
    return changed


def update_record_position(record_ids: list[str], lat: float, lng: float, place: str = "") -> int:
    """Posizione arrivata dopo l'ingest: si scrive nel record (il pannello, se aperto,
    rifiutera' il salvataggio e chiedera' di ricaricare, vedi vite-admin-save.ts)."""
    records = _load(RECORDS, [])
    fixed = 0
    for record in records:
        if record["id"] in record_ids:
            record["lat"], record["lng"] = lat, lng
            if place and not record.get("location"):
                record["location"] = place.split(",")[0].strip()[:80]
            fixed += 1
    if fixed:
        RECORDS.write_text(json.dumps(records, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return fixed


def add_answer(user_id: str, submission_id: str, question: str, answer: str) -> dict[str, Any] | None:
    """Risposta del contributore a una domanda dell'admin: resta sulla foto."""
    key = contributor_key(user_id)
    with locked():
        submissions = load_submissions()
        entry = next((s for s in submissions if s["id"] == submission_id and s["contributorId"] == key), None)
        if entry is None:
            return None
        entry.setdefault("answers", []).append({"question": question, "answer": answer[:2000], "at": now()})
        _save(INCOMING / "submissions.json", submissions)
        return entry


def metric_reference(user_id: str, submission_id: str) -> tuple[dict[str, Any], Path, int, int]:
    """Foto di riferimento per il segno metrico: anteprima orientata e misure dell'originale.

    Il confronto con la foto disegnata si fa sull'anteprima JPEG (la stessa che vede il
    contributore); la scala si riferisce invece all'originale a piena risoluzione,
    orientato, di cui si danno larghezza e altezza.
    """
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import measure

    key = contributor_key(user_id)
    entry = next((s for s in load_submissions() if s["id"] == submission_id and s["contributorId"] == key), None)
    if entry is None:
        raise IntakeError("not_found", "Non trovo quella foto fra i tuoi invii.")
    original = INCOMING / entry["file"]
    preview = preview_jpeg(original)
    if preview is None:
        raise IntakeError("unreadable", "Non riesco a leggere la foto originale.")
    full = INCOMING / "previews" / f"{original.stem}.full.jpg"
    width, height = measure.image_size(full if full.exists() else original)
    pw, ph = measure.image_size(preview)
    # Stesso orientamento dell'anteprima: il lato lungo dell'originale, le proporzioni di quella.
    long_edge = max(width, height)
    if pw >= ph:
        width, height = long_edge, round(long_edge * ph / pw)
    else:
        width, height = round(long_edge * pw / ph), long_edge
    return entry, preview, width, height


def _set_photo_field(user_id: str, submission_id: str, field: str, value: Any) -> None:
    """Dato di una foto del contributore (None lo toglie); se la foto e' gia'
    nell'archivio, anche nel record, come la posizione."""
    key = contributor_key(user_id)
    with locked():
        submissions = load_submissions()
        entry = next((s for s in submissions if s["id"] == submission_id and s["contributorId"] == key), None)
        if entry is None:
            raise IntakeError("not_found", "Non trovo quella foto fra i tuoi invii.")
        if value is None:
            entry.pop(field, None)
        else:
            entry[field] = value
        _save(INCOMING / "submissions.json", submissions)
        record_id = entry.get("recordId") if entry.get("status") == "ingested" else None
    if record_id:
        records = _load(RECORDS, [])
        for record in records:
            if record["id"] == record_id:
                if value is None:
                    record.pop(field, None)
                else:
                    record[field] = value
        RECORDS.write_text(json.dumps(records, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def set_metric(user_id: str, submission_id: str, metric: dict[str, Any] | None) -> None:
    """Informazioni metriche confermate dal contributore (None le toglie)."""
    _set_photo_field(user_id, submission_id, "metric", None if metric is None else {**metric, "confirmedAt": now()})


# Viste di un pannello per l'MQI: le foto che servono a compilarne la scheda.
MQI_VIEWS = ("front", "thickness", "isometric", "unit")


def set_mqi(user_id: str, submission_id: str, panel: str, view: str) -> None:
    """Pannello MQI e vista di una foto (fronte, spessore, isometrica, elemento)."""
    if view not in MQI_VIEWS:
        raise IntakeError("bad_view", f"Vista sconosciuta: {view}")
    _set_photo_field(user_id, submission_id, "mqi", {"panel": panel, "view": view})


def new_mqi_panel() -> str:
    return f"MQI-{now()[:10]}-{secrets.token_hex(2)}"


def get_photo_flow(user_id: str) -> dict[str, Any] | None:
    """Domande in sospeso dopo un invio: provenienza e/o motivo, per quali foto."""
    return _preferences().get(contributor_key(user_id), {}).get("photoFlow")


def set_photo_flow(user_id: str, state: dict[str, Any] | None) -> None:
    _set_preference(user_id, photoFlow=state)


def add_comment(user_id: str, submission_id: str, comment: str) -> dict[str, Any]:
    """Aggiunge un commento del contributore a una sua foto non ancora entrata nell'archivio."""
    comment = " ".join((comment or "").split())[:1000]
    if not comment:
        raise IntakeError("empty_comment", "Il commento e' vuoto.")
    key = contributor_key(user_id)
    with locked():
        submissions = load_submissions()
        mine = [s for s in submissions if s["contributorId"] == key and s["status"] in ("pending", "accepted")]
        # Senza id, il commento va all'ultima foto inviata: e' il caso tipico.
        matches = [s for s in mine if s["id"].startswith(submission_id)] if submission_id else mine[-1:]
        if len(matches) != 1:
            raise IntakeError("not_found", "Non trovo quella foto fra i tuoi invii in attesa.")
        entry = matches[0]
        entry["notes"] = (f"{entry['notes']} — {comment}" if entry.get("notes") else comment)[:2000]
        _save(INCOMING / "submissions.json", submissions)
        return entry


def preview_jpeg(path: Path, size: int = 1280) -> Path | None:
    """Anteprima JPEG di una foto ricevuta, per mostrarla su Telegram.

    Telegram non visualizza gli HEIC degli iPhone (arrivano come documento), e la
    libheif dell'AppImage di ImageMagick non apre quelli recenti: si decodifica con
    heif-dec (pacchetto libheif-examples) e si riduce con ImageMagick. Le altre foto
    passano direttamente da ImageMagick. None se non si riesce: si mostra il percorso.
    """
    out_dir = INCOMING / "previews"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{path.stem}.jpg"
    if out.exists() and out.stat().st_mtime >= path.stat().st_mtime:
        return out
    source = path
    if path.suffix.lower() in (".heic", ".heif"):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from ingest_photos import heic_converters  # stessi convertitori dell'ingest

        source = out_dir / f"{path.stem}.full.jpg"
        if not any(subprocess.run(c, capture_output=True).returncode == 0 and source.exists()
                   for c in heic_converters(path, source)):
            return None
    resized = subprocess.run(
        ["magick", str(source), "-auto-orient", "-resize", f"{size}x{size}>", "-quality", "85", str(out)],
        capture_output=True,
    )
    if source != path:
        source.unlink(missing_ok=True)
    return out if resized.returncode == 0 and out.exists() else None


def submissions_for(user_id: str) -> list[dict[str, Any]]:
    key = contributor_key(user_id)
    return [s for s in load_submissions() if s["contributorId"] == key]


def delete_contributor(user_id: str) -> dict[str, Any]:
    """Diritto all'oblio: via il profilo e tutto cio' che non e' ancora pubblicato.

    I contributi gia' entrati nell'archivio restano come record (sono opere
    concesse in licenza CC BY), ma l'amministratore riceve l'elenco degli id per
    decidere se rimuoverli o anonimizzarne l'autore.
    """
    key = contributor_key(user_id)
    with locked():
        contributors = load_contributors()
        existed = contributors.pop(key, None) is not None
        invited = _load(INCOMING / "invited.json", {})
        if invited.pop(key, None):
            _save(INCOMING / "invited.json", invited)
        kept, removed, published = [], 0, []
        for entry in load_submissions():
            if entry["contributorId"] != key:
                kept.append(entry)
            elif entry["status"] == "ingested":
                published.append(entry["recordId"])
                kept.append({**entry, "contributorId": "deleted"})
            else:
                (INCOMING / entry["file"]).unlink(missing_ok=True)
                (INCOMING / "previews" / f"{Path(entry['file']).stem}.jpg").unlink(missing_ok=True)
                removed += 1
        _save(INCOMING / "contributors.json", contributors)
        _save(INCOMING / "submissions.json", kept)
        if published:
            # Resta traccia solo degli id dei record: e' quanto serve
            # all'amministratore per decidere, senza conservare dati personali.
            deletions = _load(INCOMING / "deletions.json", [])
            deletions.append({"at": now(), "publishedRecords": published, "handled": False})
            _save(INCOMING / "deletions.json", deletions)
    return {"profileDeleted": existed, "submissionsDeleted": removed, "publishedRecords": published}


# --------------------------------------------------------------------------
# Operazioni dell'amministratore


def _find(submissions: list[dict[str, Any]], submission_id: str) -> dict[str, Any]:
    matches = [s for s in submissions if s["id"].startswith(submission_id)]
    if len(matches) != 1:
        sys.exit(f"contributo non trovato o ambiguo: {submission_id}")
    return matches[0]


def review(submission_id: str, decision: str, note: str = "") -> dict[str, Any]:
    with locked():
        submissions = load_submissions()
        entry = _find(submissions, submission_id)
        if entry["status"] not in ("pending", "accepted"):
            sys.exit(f"{entry['id']} e' gia' {entry['status']}")
        entry.update({"status": decision, "reviewedAt": now(), "reviewNote": note.strip()})
        if decision == "rejected":
            # Come una cancellazione dal pannello: l'impronta entra in excluded.json
            # e nessun reimport la riporta dentro. Il file non si conserva.
            excluded = _load(EXCLUDED, [])
            if entry["sha1"] not in excluded:
                excluded.append(entry["sha1"])
                EXCLUDED.write_text(json.dumps(excluded, indent=2) + "\n", encoding="utf-8")
            (INCOMING / entry["file"]).unlink(missing_ok=True)
            (INCOMING / "previews" / f"{Path(entry['file']).stem}.jpg").unlink(missing_ok=True)
        _save(INCOMING / "submissions.json", submissions)
        return entry


def _nominatim(query: str, near: tuple[float, float] | None = None) -> dict | None:
    import urllib.parse
    import urllib.request

    options = {"q": query, "format": "json", "limit": 5}
    if near:
        # Preferenza (non vincolo) per i luoghi entro ~50 km da dove il contributore era gia'.
        lat, lng = near
        options.update(viewbox=f"{lng - 0.5},{lat + 0.5},{lng + 0.5},{lat - 0.5}", bounded=0)
    params = urllib.parse.urlencode(options)
    request = urllib.request.Request(
        f"https://nominatim.openstreetmap.org/search?{params}",
        headers={"User-Agent": "theMasonryArchive/0.1 (https://github.com/gcastellazzi/theMasonryArchive)"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            results = json.loads(response.read())
    except (OSError, ValueError):
        return None
    # Un ristorante o un negozio con un nome simile non e' il luogo di una foto di muratura.
    for result in results:
        if result.get("class") in ("shop", "office", "craft") or result.get("type") in _NOT_PLACES:
            continue
        return result
    return None


_NOT_PLACES = {"restaurant", "cafe", "bar", "pub", "fast_food", "hotel", "guest_house", "hostel",
               "bank", "pharmacy", "supermarket", "fuel", "parking", "bus_stop"}
# Pezzi di testo che non sono luoghi: epoche, date, numeri.
_NOT_A_PLACE = re.compile(r"(?i)^(?:[ivxlc]+\s*(?:sec(?:olo|\.)?|century)|(?:sec(?:olo|\.)?|century)\b.*|\d{1,4}(?:\s*(?:a\.?c\.?|d\.?c\.?|bc|ad))?|.*\b(?:secolo|century|epoca|period[oi]?)\b.*)$")
# Parole iniziali che descrivono la foto, non il luogo: "Resti della Chiesa di …".
_DESCRIPTIVE = re.compile(r"(?i)^(?:resti|rovine|ruderi|parte|particolare|dettaglio|muro|muratura|paramento|arco|volta|facciata|ingresso)\s+(?:dell[ao']?|del|dei|degli|di|of the|of)\s*")


def find_place(text: str, near: tuple[float, float] | None = None) -> dict | None:
    """Coordinate e nome di un luogo citato in un testo libero.

    Le persone scrivono "Via Serra Casalecchio, Verucchio" o "Resti della Chiesa di
    San Paterniano, IX secolo": si prova la frase intera, poi ogni pezzo fra virgole
    o trattini (prima i piu' lunghi), e ci si ferma al primo che OpenStreetMap trova.
    Restituisce {"lat", "lng", "name", "query"}: "name" serve a chiedere conferma,
    perche' un pezzo generico puo' finire nel posto sbagliato. Nominatim ammette una
    richiesta al secondo.
    """
    text = " ".join((text or "").split())
    if not text or parse_coordinates(text):
        return None
    pieces = [p.strip() for p in re.split(r"[,;–—]| - |\n", text) if len(p.strip()) >= 3]
    pieces = [_DESCRIPTIVE.sub("", p).strip() for p in pieces if not _NOT_A_PLACE.match(p.strip())]
    whole = ", ".join(pieces)
    candidates = [c for c in dict.fromkeys([text, whole] + sorted(pieces, key=len, reverse=True)) if len(c) >= 3]
    for index, query in enumerate(candidates[:6]):
        if index:
            time.sleep(1.1)
        found = _nominatim(query, near)
        if found:
            return {"lat": round(float(found["lat"]), 6), "lng": round(float(found["lon"]), 6),
                    "name": found.get("display_name", query), "query": query}
    return None


def last_position(user_id: str) -> tuple[float, float] | None:
    """Dove il contributore ha scattato l'ultima foto con posizione: aiuta a scegliere fra omonimi."""
    for entry in reversed(submissions_for(user_id)):
        if entry.get("lat") is not None:
            return entry["lat"], entry["lng"]
    return None


def geocode_place(place: str, near: tuple[float, float] | None = None) -> tuple[float, float] | None:
    """Solo le coordinate di find_place (usato da apply)."""
    found = find_place(place, near)
    return (found["lat"], found["lng"]) if found else None


def apply(dry_run: bool = False) -> list[dict[str, Any]]:
    """Fa entrare gli accettati nell'archivio con la pipeline di ingest esistente."""
    if not shutil.which("magick"):
        sys.exit("ingest_photos.py richiede ImageMagick 7 (comando `magick`), che qui non e' installato.")
    contributors = load_contributors()
    done: list[dict[str, Any]] = []
    for entry in [s for s in load_submissions() if s["status"] == "accepted"]:
        person = contributors.get(entry["contributorId"], {})
        author = f"{person.get('firstName', '')} {person.get('lastName', '')}".strip()
        with tempfile.TemporaryDirectory(prefix="masonry-intake-") as staging:
            # Una cartella per foto: l'ingest lavora su cartelle e attribuisce
            # autore e affiliazione a tutto cio' che trova dentro.
            photo = Path(staging) / Path(entry["file"]).name
            shutil.copyfile(INCOMING / entry["file"], photo)
            coords = parse_coordinates(entry.get("locationHint") or "") if entry.get("lat") is None else None
            if coords:
                # Coordinate scritte a mano o puntina di Telegram, salvate come testo.
                entry = {**entry, "lat": coords[0], "lng": coords[1],
                         "positionSource": "contributor", "locationHint": ""}
            if entry.get("lat") is None and entry.get("locationHint"):
                # Solo il nome del luogo: lo si cerca su OpenStreetMap, lo stesso servizio
                # che l'ingest usa per il percorso inverso.
                found = geocode_place(entry["locationHint"])
                if found:
                    entry = {**entry, "lat": found[0], "lng": found[1], "positionSource": "contributor"}
                    print(f"  luogo «{entry['locationHint']}» → {found[0]:.5f}, {found[1]:.5f}")
                else:
                    print(f"  luogo «{entry['locationHint']}» non trovato: posizione da inserire nel pannello")
            if entry.get("positionSource") == "contributor" and entry.get("lat") is not None:
                # La posizione data in chat entra come sidecar XMP, che photo_meta legge
                # prima dell'EXIF: cosi' l'ingest geocodifica il luogo e sceglie l'id come
                # per ogni altra foto, invece di creare un record "unlocated".
                photo.with_suffix(".xmp").write_text(
                    '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
                    f'<rdf:Description xmlns:exif="http://ns.adobe.com/exif/1.0/" exif:GPSLatitude="{entry["lat"]}" '
                    f'exif:GPSLongitude="{entry["lng"]}"/></rdf:RDF></x:xmpmeta>\n',
                    encoding="utf-8",
                )
            command = [sys.executable, str(INGEST), "--source", staging, "--author", author,
                       "--affiliation", person.get("affiliation", "")]
            if dry_run:
                command.append("--dry-run")
            print(f"→ {entry['id']} ({author or 'autore sconosciuto'})", flush=True)
            # Una foto che non si riesce a elaborare (es. un HEIC che la libheif di sistema non
            # apre) non deve bloccare le altre: si segnala, resta accettata e si va avanti.
            result = subprocess.run(command, capture_output=True, text=True)
            print(result.stdout.strip(), flush=True)
            if result.returncode:
                lines = [l for l in (result.stderr or "").strip().splitlines() if l.strip()]
                reason = next((l for l in reversed(lines) if "Could not read" in l or "Error" in l), lines[-1] if lines else "")
                print(f"  ⚠️ {entry['id']} non elaborata, resta accettata: {reason[:200]}", flush=True)
                continue
        if dry_run:
            continue
        with locked():
            records = _load(RECORDS, [])
            record = next((r for r in records if r.get("sourceHash") == entry["sha1"]), None)
            if record is None:
                print(f"  ATTENZIONE: nessun record con impronta {entry['sha1'][:10]}, contributo lasciato accettato")
                continue
            # La posizione indicata dal contributore vale solo se l'EXIF non ne aveva.
            if record.get("lat") is None and entry.get("lat") is not None:
                record["lat"], record["lng"] = entry["lat"], entry["lng"]
            hints = [entry.get("notes", ""), entry.get("locationHint", "")]
            if not record.get("notes") and any(hints):
                record["notes"] = " — ".join(h for h in hints if h)
            # I tag scelti sull'app sono un suggerimento, non una pubblicazione:
            # il record nasce comunque pending e si cataloga dal pannello.
            if not record.get("tags") and entry.get("tags"):
                record["tags"] = list(entry["tags"])
            # Misure e pannello MQI dichiarati dal contributore passano al record.
            for field in ("metric", "mqi"):
                if entry.get(field):
                    record[field] = entry[field]
            RECORDS.write_text(json.dumps(records, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

            submissions = load_submissions()
            current = _find(submissions, entry["id"])
            original = INCOMING / "originals" / f"{entry['sha1']}{Path(entry['file']).suffix}"
            original.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(INCOMING / entry["file"], original)
            current.update({"status": "ingested", "recordId": record["id"], "file": str(original.relative_to(INCOMING))})
            _save(INCOMING / "submissions.json", submissions)
            done.append(current)
            print(f"  record {record['id']} creato come pending")
    if done:
        # Posizioni arrivate dal contributore (luogo a parole, puntina): l'ingest non le
        # geocodifica, quindi localita' e paese si completano qui.
        subprocess.run([sys.executable, str(ROOT / "tools" / "fill_places.py")], check=False)
    return done


MESSAGES = {
    "it": {
        "accepted": "La tua foto «{name}» e' stata accettata: entrera' nell'archivio dopo la catalogazione.",
        "rejected": "La tua foto «{name}» non e' stata accettata.",
        "ingested": "La tua foto «{name}» e' entrata nell'archivio (scheda {record}). Grazie!",
        "published": "🎉 La tua foto «{name}» e' pubblicata: {url}\nSe vuoi correggere qualcosa (descrizione, posizione…), scrivimelo qui.",
        "published_many": "🎉 Le tue foto sono pubblicate:\n{items}\nSe vuoi correggere qualcosa (descrizione, posizione…), scrivimelo qui.",
        "note": "Nota",
    },
    "en": {
        "accepted": "Your photo “{name}” has been accepted: it will join the archive once it is catalogued.",
        "rejected": "Your photo “{name}” was not accepted.",
        "ingested": "Your photo “{name}” is now in the archive (record {record}). Thank you!",
        "published": "🎉 Your photo “{name}” is online: {url}\nIf you'd like anything corrected (description, location…), just tell me here.",
        "published_many": "🎉 Your photos are online:\n{items}\nIf you'd like anything corrected (description, location…), just tell me here.",
        "note": "Note",
    },
}
STATUS_MESSAGES = ("accepted", "rejected", "ingested")


def pending_notifications(submissions: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Contributi il cui autore non sa ancora del cambio di stato.

    Chi ha gia' ricevuto il link di pubblicazione sa anche che la foto e'
    entrata nell'archivio: non va riavvisato. E se la foto e' gia' online,
    "e' entrata nell'archivio" e' superato: riceve il link (notify_published).
    """
    rows = [s for s in (load_submissions() if submissions is None else submissions)
            if s["status"] in STATUS_MESSAGES and s["status"] != s.get("notifiedStatus")
            and not (s["status"] == "ingested" and s.get("notifiedStatus") == "published")]
    if any(s["status"] == "ingested" for s in rows):
        online = published_records()
        rows = [s for s in rows if not (s["status"] == "ingested" and s.get("recordId") in online)]
    return rows


def notify(dry_run: bool = False) -> list[str]:
    """Avvisa i contributori dei cambi di stato, dal bot in cui hanno caricato."""
    sent: list[str] = []
    with locked():
        submissions = load_submissions()
        contributors = load_contributors()
        for entry in pending_notifications(submissions):
            status = entry["status"]
            person = contributors.get(entry["contributorId"])
            if not person:
                continue
            if not person.get("telegramUserId"):
                # L'app mostra lo stato da sola. Segnare la voce evita che /avvisa
                # la riproponga per sempre come messaggio non inviato.
                if not dry_run:
                    entry["notifiedStatus"] = status
                sent.append(f"{entry['id']} → app (nessun Telegram): {status}")
                continue
            words = MESSAGES.get(person.get("language") or "it", MESSAGES["it"])
            text = words[status].format(name=entry["originalName"], record=entry.get("recordId"),
                                        url=record_url(entry.get("recordId") or ""))
            if entry.get("reviewNote"):
                text += f"\n{words['note']}: {entry['reviewNote']}"
            target = f"telegram:{person['telegramUserId']}"
            if not dry_run:
                if not send_to_contributor(person["telegramUserId"], text):
                    print(f"  invio fallito per {entry['id']}", file=sys.stderr)
                    continue
                entry["notifiedStatus"] = status
            sent.append(f"{entry['id']} → {target}: {status}")
        if not dry_run:
            _save(INCOMING / "submissions.json", submissions)
    return sent


def published_records() -> set[str]:
    """Record approvati nella versione su GitHub (quella che il sito mostra).

    origin/main si aggiorna sia con /pubblicaok sia con un push dal terminale.
    Se git non risponde si usa il file locale, come prima.
    """
    result = subprocess.run(["git", "show", "origin/main:src/data/records.json"], cwd=ROOT,
                            capture_output=True, text=True)
    try:
        records = json.loads(result.stdout) if result.returncode == 0 else _load(RECORDS, [])
    except ValueError:
        records = _load(RECORDS, [])
    return {r["id"] for r in records if r.get("status") == "approved"}


def unannounced(submissions: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Contributi gia' online il cui autore non ha ancora ricevuto il link."""
    online = published_records()
    return [s for s in (load_submissions() if submissions is None else submissions)
            if s.get("recordId") in online and s.get("notifiedStatus") != "published"]


def notify_published(dry_run: bool = False) -> list[str]:
    """Manda il link a chi ha foto pubblicate sul sito e non l'ha ancora ricevuto.

    Un solo messaggio per persona, anche con piu' foto. Vale solo per le foto
    gia' su GitHub: prima il link non porterebbe a nulla.
    """
    sent: list[str] = []
    with locked():
        submissions = load_submissions()
        contributors = load_contributors()
        by_person: dict[str, list[dict[str, Any]]] = {}
        for entry in unannounced(submissions):
            by_person.setdefault(entry["contributorId"], []).append(entry)
        for key, entries in by_person.items():
            person = contributors.get(key)
            if not person:
                continue
            who = f"{person.get('firstName', '')} {person.get('lastName', '')}".strip()
            if not person.get("telegramUserId"):
                if not dry_run:
                    for entry in entries:
                        entry["notifiedStatus"] = "published"
                sent.append(f"{who} (app, {len(entries)} foto, nessun Telegram)")
                continue
            words = MESSAGES.get(person.get("language") or "it", MESSAGES["it"])
            if len(entries) == 1:
                text = words["published"].format(name=entries[0]["originalName"], url=record_url(entries[0]["recordId"]))
            else:
                items = "\n".join(f"• «{e['originalName']}»: {record_url(e['recordId'])}" for e in entries)
                text = words["published_many"].format(items=items)
            if not dry_run:
                if not send_to_contributor(person["telegramUserId"], text):
                    print(f"  invio fallito per {key}", file=sys.stderr)
                    continue
                for entry in entries:
                    entry["notifiedStatus"] = "published"
            sent.append(f"{who} ({len(entries)} foto)")
        if not dry_run:
            _save(INCOMING / "submissions.json", submissions)
    return sent


# --------------------------------------------------------------------------
# Domande dell'admin e richieste di modifica dei contributori
#
# Due canali fra le due parti, sempre passando dai bot: l'admin chiede qualcosa
# su una foto (/chiedi) e la risposta del contributore gli torna inoltrata; il
# contributore chiede di correggere una foto sua e la richiesta arriva all'admin.


def send_to_admin(text: str) -> bool:
    result = subprocess.run(["hermes", "-p", ADMIN_PROFILE, "send", "-q", "--to", "telegram", text],
                            capture_output=True)
    return result.returncode == 0


def find_submission(ref: str) -> dict[str, Any] | None:
    """Un contributo dal suo id (anche abbreviato) o dall'id del record che ne e' nato."""
    ref = ref.strip()
    if not ref:
        return None
    rows = load_submissions()
    exact = [s for s in rows if s.get("recordId") == ref]
    if exact:
        return exact[-1]
    matches = [s for s in rows if s["id"].startswith(ref)]
    return matches[0] if len(matches) == 1 else None


def ask_contributor(ref: str, question: str) -> dict[str, Any]:
    """L'admin chiede qualcosa su una foto; "posizione" avvia la domanda guidata sul luogo."""
    entry = find_submission(ref)
    if not entry:
        raise IntakeError("not_found", f"Nessuna foto corrisponde a «{ref}».")
    person = load_contributors().get(entry["contributorId"])
    if not person:
        raise IntakeError("no_contributor", "Il contributore ha cancellato i suoi dati.")
    if not person.get("telegramUserId"):
        raise IntakeError(
            "no_telegram",
            "Questo contributore usa l'app e non ha una chat Telegram. Lo stato lo vede nell'app.",
        )
    language = person.get("language") or "it"
    wants_position = question.strip().lower() in ("posizione", "position", "gps", "luogo", "dove")
    if wants_position:
        question = {"it": "Da dove viene questa foto? Mandami la posizione (📎 → Posizione) se sei ancora li', "
                          "oppure scrivi l'indirizzo o il luogo.",
                    "en": "Where was this photo taken? Send the location (📎 → Location) if you're still there, "
                          "or type the address or place."}[language]
    intro = {"it": "📩 Una domanda dall'archivio sulla tua foto «{name}»:\n\n{q}",
             "en": "📩 A question from the archive about your photo “{name}”:\n\n{q}"}[language]
    text = intro.format(name=entry["originalName"], q=question)
    preview = preview_jpeg(INCOMING / entry["file"]) if (INCOMING / entry["file"]).exists() else None
    if not send_to_contributor(person["telegramUserId"], text + (f"\n\nMEDIA:{preview}" if preview else "")):
        raise IntakeError("send_failed", "Messaggio non inviato: il bot dei contributori non risponde.")
    # La prossima risposta del contributore viene raccolta (e inoltrata) dal bot.
    flow = get_photo_flow(person["telegramUserId"]) or {"needPosition": [], "needNote": []}
    if wants_position:
        flow["needPosition"] = sorted(set(flow.get("needPosition", [])) | {entry["id"]})
    else:
        flow["adminQuestion"] = {"submission": entry["id"], "question": question}
    flow["at"] = now()
    set_photo_flow(person["telegramUserId"], flow)
    return entry


def resolve_change(change_id: str, note: str = "") -> dict[str, Any]:
    with locked():
        changes = load_changes()
        matches = [c for c in changes if c["id"].startswith(change_id) and c["status"] == "open"]
        if len(matches) != 1:
            raise IntakeError("not_found", f"richiesta aperta non trovata o ambigua: {change_id}")
        change = matches[0]
        change.update({"status": "done", "doneAt": now(), "note": note.strip()})
        _save(INCOMING / "change_requests.json", changes)
    person = load_contributors().get(change["contributorId"]) or {}
    if person.get("telegramUserId"):
        language = person.get("language") or "it"
        text = {"it": "✅ La modifica che avevi chiesto e' stata fatta.", "en": "✅ The change you asked for has been made."}[language]
        if change.get("recordId"):
            text += f"\n{record_url(change['recordId'])}"
        if note.strip():
            text += f"\n\n{note.strip()}"
        send_to_contributor(person["telegramUserId"], text)
    return change


def load_changes() -> list[dict[str, Any]]:
    return _load(INCOMING / "change_requests.json", [])


def request_change(user_id: str, ref: str, request: str) -> dict[str, Any]:
    """Il contributore chiede di correggere una sua foto: si registra e si avvisa l'admin."""
    request = " ".join((request or "").split())[:1000]
    if not request:
        raise IntakeError("empty", "La richiesta e' vuota.")
    key = contributor_key(user_id)
    mine = [s for s in load_submissions() if s["contributorId"] == key]
    entry = next((s for s in mine if ref and (s["id"].startswith(ref) or s.get("recordId") == ref)), None)
    if entry is None and len(mine) == 1:
        entry = mine[0]
    if entry is None:
        raise IntakeError("which_photo", "Non capisco quale foto: indica il suo numero da masonry_my_submissions.")
    person = get_contributor(user_id) or {}
    with locked():
        changes = load_changes()
        change = {"id": uuid.uuid4().hex[:8], "submission": entry["id"], "recordId": entry.get("recordId"),
                  "contributorId": key, "request": request, "createdAt": now(), "status": "open"}
        changes.append(change)
        _save(INCOMING / "change_requests.json", changes)
    who = f"{person.get('firstName', '')} {person.get('lastName', '')}".strip() or "un contributore"
    link = f"\n{record_url(entry['recordId'])}" if entry.get("recordId") else ""
    send_to_admin(f"✏️ Richiesta di modifica da {who} per «{entry['originalName']}» "
                  f"({entry.get('recordId') or entry['id']}):\n{request}{link}\n\n/modifiche per l'elenco")
    return change


def stats() -> dict[str, Any]:
    submissions = load_submissions()
    counts = {status: sum(1 for s in submissions if s["status"] == status) for status in STATUSES}
    return {
        "contributors": len(load_contributors()),
        "submissions": len(submissions),
        **counts,
        "toNotify": len(pending_notifications(submissions)),
        "toLink": len(unannounced(submissions)),
        "inviteRequests": sum(1 for r in load_requests() if r["status"] == "pending"),
        "deletionRequests": [d for d in _load(INCOMING / "deletions.json", []) if not d["handled"]],
    }


# --------------------------------------------------------------------------
# Riga di comando


def _who(entry: dict[str, Any], contributors: dict[str, Any]) -> str:
    person = contributors.get(entry["contributorId"], {})
    return f"{person.get('firstName', '?')} {person.get('lastName', '')}".strip()


def _summary(entry: dict[str, Any], contributors: dict[str, Any]) -> str:
    who = _who(entry, contributors)
    where = f"{entry['lat']:.5f},{entry['lng']:.5f}" if entry.get("lat") is not None else (entry.get("locationHint") or "senza posizione")
    origin = "" if entry.get("channel", "telegram") == "telegram" else "  [app]"
    return f"{entry['id']}  {entry['status']:<9} {entry['createdAt'][:10]}  {who:<24} {where}  {entry['originalName']}{origin}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--json", action="store_true", help="output JSON")
    sub = parser.add_subparsers(dest="command", required=True)
    listing = sub.add_parser("list", help="elenca i contributi")
    listing.add_argument("--status", choices=STATUSES)
    sub.add_parser("show", help="dettaglio di un contributo").add_argument("id")
    accept = sub.add_parser("accept", help="ammette un contributo")
    accept.add_argument("id")
    accept.add_argument("--note", default="")
    reject = sub.add_parser("reject", help="rifiuta un contributo")
    reject.add_argument("id")
    reject.add_argument("--note", required=True)
    sub.add_parser("apply", help="ingest degli accettati").add_argument("--dry-run", action="store_true")
    sub.add_parser("notify", help="avvisa i contributori").add_argument("--dry-run", action="store_true")
    sub.add_parser("contributors", help="elenca i contributori")
    sub.add_parser("stats", help="riepilogo della coda")
    sub.add_parser("digest", help="riepilogo per il bot admin; nulla se non c'e' niente da fare")
    sub.add_parser("requests", help="richieste d'invito in attesa")
    sub.add_parser("changes", help="richieste di modifica dei contributori")
    resolve = sub.add_parser("resolve-change", help="chiude una richiesta di modifica e avvisa l'autore")
    resolve.add_argument("id")
    resolve.add_argument("--note", default="")
    sub.add_parser("notify-published", help="avvisa con il link chi ha foto pubblicate").add_argument("--dry-run", action="store_true")
    approve = sub.add_parser("approve-request", help="accetta una richiesta d'invito")
    approve.add_argument("id")
    approve.add_argument("--note", default="")
    deny = sub.add_parser("reject-request", help="rifiuta una richiesta d'invito")
    deny.add_argument("id")
    deny.add_argument("--note", default="")
    invite = sub.add_parser("invite", help="mostra o cambia il codice d'invito")
    invite.add_argument("code", nargs="?", help="nuovo codice; 'off' per aprire il bot a tutti")
    limit = sub.add_parser("limit", help="mostra o cambia il limite di foto al giorno")
    limit.add_argument("value", nargs="?", help="numero, off (senza limite), normale (toglie l'eccezione)")
    limit.add_argument("--who", default="", help="solo per questa persona (nome, username o id)")
    args = parser.parse_args()

    contributors = load_contributors()
    if args.command == "list":
        rows = [s for s in load_submissions() if not args.status or s["status"] == args.status]
        output: Any = rows if args.json else "\n".join(_summary(s, contributors) for s in rows) or "coda vuota"
    elif args.command == "show":
        entry = _find(load_submissions(), args.id)
        output = {**entry, "path": str(INCOMING / entry["file"]), "contributor": contributors.get(entry["contributorId"])}
    elif args.command in ("accept", "reject"):
        output = review(args.id, "accepted" if args.command == "accept" else "rejected", args.note)
    elif args.command == "apply":
        output = apply(args.dry_run)
    elif args.command == "notify":
        output = notify(args.dry_run)
    elif args.command == "contributors":
        output = list(contributors.values())
    elif args.command == "digest":
        # Stampa solo se c'e' qualcosa da fare: il cron senza agente non manda
        # nulla quando l'output e' vuoto.
        summary = stats()
        lines = []
        if summary["inviteRequests"]:
            lines.append(f"🙋 {summary['inviteRequests']} richieste d'invito: /richieste")
        if summary["pending"]:
            lines.append(f"📥 {summary['pending']} foto da moderare: /coda")
        if summary["accepted"]:
            lines.append(f"✅ {summary['accepted']} accettate da far entrare nell'archivio: /applica")
        if summary["toNotify"]:
            # Con nome e motivo: un numero da solo non dice chi aspetta cosa.
            lines.append(f"✉️ {summary['toNotify']} avvisi da mandare ai contributori: /avvisa")
            words = {"accepted": ("foto accettata", "foto accettate"),
                     "rejected": ("foto non accettata", "foto non accettate"),
                     "ingested": ("foto entrata in archivio", "foto entrate in archivio")}
            # Una riga per persona e motivo: con 17 foto della stessa persona l'elenco foto per foto non si legge.
            groups: dict[tuple[str, str], list[str]] = {}
            for entry in pending_notifications():
                groups.setdefault((_who(entry, contributors), entry["status"]), []).append(entry["originalName"])
            for (who, status), names in groups.items():
                what = f"{words[status][0]} («{names[0]}»)" if len(names) == 1 else f"{len(names)} {words[status][1]}"
                lines.append(f"   • {who}: {what}")
        if summary["toLink"]:
            lines.append(f"🔗 {summary['toLink']} foto online di cui l'autore non ha ancora il link: /avvisa")
        if summary["deletionRequests"]:
            lines.append(f"⚠️ {len(summary['deletionRequests'])} richieste di cancellazione con record pubblicati")
        output = ("The Masonry Archive\n" + "\n".join(lines)) if lines else ""
        if not output:
            return 0
    elif args.command == "changes":
        output = load_changes()
    elif args.command == "resolve-change":
        try:
            output = resolve_change(args.id, args.note)
        except IntakeError as error:
            sys.exit(error.message)
    elif args.command == "notify-published":
        output = notify_published(args.dry_run)
    elif args.command == "requests":
        rows = [r for r in load_requests() if r["status"] == "pending"]
        output = rows if args.json else "\n".join(
            f"{r['id']}  {r['createdAt'][:16].replace('T', ' ')}  @{r['telegramUsername'] or '—'}\n    {r['text']}" for r in rows
        ) or "nessuna richiesta in attesa"
    elif args.command in ("approve-request", "reject-request"):
        try:
            output = decide_request(args.id, args.command == "approve-request", args.note)
        except IntakeError as error:
            sys.exit(error.message)
    elif args.command == "limit":
        try:
            output = set_daily_limit(args.value, args.who) if args.value else limits()
        except IntakeError as error:
            sys.exit(error.message)
    elif args.command == "invite":
        if args.code:
            set_invite_code("" if args.code.lower() == "off" else args.code)
        code = invite_code()
        output = {"inviteCode": code or None, "open": not code}
    else:
        output = stats()

    if isinstance(output, str):
        print(output)
    else:
        print(json.dumps(output, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
