#!/usr/bin/env python3
"""API dell'app iPhone: registrazione, login e invio foto nella coda gia' usata da Telegram.

Ascolta solo in locale. Il telefono ci arriva da fuori tramite un HTTPS
(tunnel o reverse proxy) che punta a questa porta. Non scrive i JSON da sola:
chiama `intake_queue`, cosi' il lucchetto e le regole restano unici.

    python3 tools/intake_api.py

Variabili: `MASONRY_API_HOST` (predefinito 127.0.0.1), `MASONRY_API_PORT`
(predefinito 8787), `MASONRY_INCOMING` come per la coda.

    POST /v1/register       codice d'invito, anagrafica, email, password
    POST /v1/login          email e password, risponde col token
    GET  /v1/me             profilo di chi presenta il token
    GET  /v1/tags           vocabolario TAGS
    GET  /v1/submissions    le foto di chi e' loggato
    POST /v1/submissions    multipart: file, lat, lng, tags (JSON), notes
    GET  /v1/health         senza autenticazione, per provare il tunnel
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import intake_queue as queue  # noqa: E402

HOST = os.environ.get("MASONRY_API_HOST", "127.0.0.1")
PORT = int(os.environ.get("MASONRY_API_PORT", "8787"))
# Il file ha gia' il suo tetto. Qui c'e' solo il margine per i campi di testo.
MAX_BODY = queue.MAX_BYTES + 256 * 1024

STATUS_FOR = {
    "bad_invite": 403,
    "email_taken": 409,
    "bad_login": 401,
    "blocked": 403,
    "not_registered": 401,
    "unauthorized": 401,
    "daily_limit": 429,
    "too_large": 413,
    "duplicate": 409,
}


def _disposition(header: str, key: str) -> str:
    quoted = re.search(rf'{key}="([^"]*)"', header)
    if quoted:
        return quoted.group(1)
    plain = re.search(rf"{key}=([^;]+)", header)
    return plain.group(1).strip() if plain else ""


def parse_multipart(body: bytes, content_type: str) -> list[dict[str, Any]]:
    """Parti di un multipart/form-data. Abbastanza per i campi dell'app, niente dipendenze."""
    found = re.search(r'boundary="?([^";]+)"?', content_type)
    if not found:
        raise ValueError("boundary mancante")
    marker = b"--" + found.group(1).encode("utf-8", "surrogateescape")
    parts: list[dict[str, Any]] = []
    for chunk in body.split(marker)[1:]:
        if chunk.startswith(b"--"):
            break
        if chunk.startswith(b"\r\n"):
            chunk = chunk[2:]
        if chunk.endswith(b"\r\n"):
            chunk = chunk[:-2]
        header_blob, separator, data = chunk.partition(b"\r\n\r\n")
        if not separator:
            continue
        headers: dict[str, str] = {}
        for line in header_blob.decode("utf-8", "replace").split("\r\n"):
            if ":" in line:
                name, value = line.split(":", 1)
                headers[name.strip().lower()] = value.strip()
        disposition = headers.get("content-disposition", "")
        parts.append({
            "name": _disposition(disposition, "name"),
            "filename": _disposition(disposition, "filename"),
            "data": data,
        })
    return parts


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "MasonryIntake/1.0"

    def do_GET(self) -> None:  # noqa: N802
        self._route()

    def do_POST(self) -> None:  # noqa: N802
        self._route()

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))

    def _route(self) -> None:
        path = urlsplit(self.path).path.rstrip("/") or "/"
        try:
            if self.command == "GET" and path == "/v1/health":
                self._json(200, {"ok": True})
            elif self.command == "POST" and path == "/v1/register":
                self._register()
            elif self.command == "POST" and path == "/v1/login":
                self._login()
            elif self.command == "GET" and path == "/v1/me":
                self._me()
            elif self.command == "GET" and path == "/v1/tags":
                self._tags()
            elif self.command == "GET" and path == "/v1/submissions":
                self._list()
            elif self.command == "POST" and path == "/v1/submissions":
                self._upload()
            else:
                self._json(404, {"error": "not_found", "message": "Indirizzo sconosciuto."})
        except queue.IntakeError as error:
            self._json(STATUS_FOR.get(error.code, 400), {"error": error.code, "message": error.message})
        except Exception as error:  # noqa: BLE001 — l'ultima rete: niente traceback al telefono
            sys.stderr.write(f"errore su {path}: {error}\n")
            self._json(500, {"error": "server", "message": "Errore del server. Riprova fra poco."})

    def _json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length < 0 or length > MAX_BODY:
            raise queue.IntakeError("too_large", f"Il file supera {queue.MAX_BYTES // (1024 * 1024)} MB o e' vuoto.")
        return self.rfile.read(length) if length else b""

    def _read_json(self) -> dict[str, Any]:
        raw = self._read_body()
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except (UnicodeDecodeError, ValueError):
            raise queue.IntakeError("bad_json", "Il corpo della richiesta non e' JSON.") from None
        if not isinstance(payload, dict):
            raise queue.IntakeError("bad_json", "Il corpo della richiesta non e' un oggetto JSON.")
        return payload

    def _user(self) -> dict[str, Any]:
        header = self.headers.get("Authorization", "")
        token = header[7:].strip() if header.startswith("Bearer ") else ""
        person = queue.contributor_from_app_token(token)
        if not person:
            raise queue.IntakeError("unauthorized", "Sessione scaduta o assente. Accedi di nuovo.")
        return person

    def _session(self, result: dict[str, Any]) -> None:
        self._json(200, {"token": result["token"], "profile": queue.public_profile(result["contributor"])})

    def _register(self) -> None:
        self._session(queue.register_app_account(self._read_json()))

    def _login(self) -> None:
        payload = self._read_json()
        self._session(queue.login_app_account(str(payload.get("email") or ""), str(payload.get("password") or "")))

    def _me(self) -> None:
        self._json(200, {"profile": queue.public_profile(self._user())})

    def _tags(self) -> None:
        self._user()
        self._json(200, {"tags": queue.vocabulary_tags()})

    def _list(self) -> None:
        person = self._user()
        rows = [queue.public_submission(entry) for entry in queue.submissions_of(person["id"])]
        rows.reverse()
        self._json(200, {"submissions": rows})

    def _upload(self) -> None:
        person = self._user()
        content_type = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in content_type:
            raise queue.IntakeError("bad_body", "La foto va inviata come multipart.")
        try:
            parts = parse_multipart(self._read_body(), content_type)
        except ValueError:
            raise queue.IntakeError("bad_body", "Multipart non leggibile.") from None
        fields = {part["name"]: part for part in parts if part.get("name")}
        photo = fields.get("file")
        if not photo or not photo.get("data"):
            raise queue.IntakeError("missing_file", "Manca la foto.")
        lat, lng = _coordinate(fields.get("lat")), _coordinate(fields.get("lng"))
        notes = _text(fields.get("notes"))
        tags = _tags(fields.get("tags"))
        original = Path(str(photo.get("filename") or "photo.jpg")).name or "photo.jpg"
        temporary = tempfile.NamedTemporaryFile(prefix="masonry-api-", delete=False)
        try:
            temporary.write(photo["data"])
            temporary.close()
            entry = queue.submit(
                person["id"],
                Path(temporary.name),
                original_name=original[:200],
                notes=notes,
                lat=lat,
                lng=lng,
                channel="app",
                tags=tags,
            )
        finally:
            Path(temporary.name).unlink(missing_ok=True)
        self._json(201, {"submission": queue.public_submission(entry)})


def _text(part: dict[str, Any] | None) -> str:
    if not part:
        return ""
    return part["data"].decode("utf-8", "replace")


def _coordinate(part: dict[str, Any] | None) -> float | None:
    text = _text(part).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        raise queue.IntakeError("bad_position", "Le coordinate devono essere numeri decimali.") from None


def _tags(part: dict[str, Any] | None) -> list[str]:
    text = _text(part).strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
    except ValueError:
        raise queue.IntakeError("bad_tag", "I tag vanno inviati come elenco JSON.") from None
    if not isinstance(parsed, list) or not all(isinstance(item, str) for item in parsed):
        raise queue.IntakeError("bad_tag", "I tag vanno inviati come elenco di testi.")
    return parsed


def main() -> None:
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Intake API su http://{HOST}:{PORT}  (incoming: {queue.INCOMING})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nchiusa", flush=True)


if __name__ == "__main__":
    main()
