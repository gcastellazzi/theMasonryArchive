#!/usr/bin/env python3
"""Revisione delle proposte di catalogazione senza il pannello admin (dal telefono).

`doc` scrive una pagina HTML con una scheda numerata per ogni foto da catalogare
che ha proposte aperte: miniatura, valori attuali e proposti, motivazione,
campi che mancherebbero ancora per approvarla. I numeri restano validi finche'
non si genera una pagina nuova (sono salvati in incoming/reports/), quindi
approvare la n. 3 non sposta la n. 4.

Poi, con quei numeri:

    python3 tools/review_proposals.py doc
    python3 tools/review_proposals.py approve 1 3 5-8     # proposte accettate e foto approvata
    python3 tools/review_proposals.py approve all
    python3 tools/review_proposals.py accept 2            # proposte accettate, foto ancora da approvare
    python3 tools/review_proposals.py reject 4            # proposte scartate
    python3 tools/review_proposals.py set 2 title Muro in laterizio

Stesse regole del pannello: le proposte si fondono nel record in un colpo solo
(i tag si aggiungono, gli altri campi si sostituiscono) e si approva solo una
scheda completa (titolo, elemento, tecnica, almeno un tag, posizione).
Il pannello aperto nel browser si accorge che i file sono cambiati e non li
sovrascrive (stale-save in tools/vite-admin-save.ts): va ricaricato.
"""

from __future__ import annotations

import argparse
import base64
import html
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
RECORDS = ROOT / "src" / "data" / "records.json"
SUGGESTIONS = ROOT / "src" / "data" / "suggestions.json"
OUT = ROOT / "incoming" / "reports"
SNAPSHOT = OUT / "proposte-numeri.json"
SITE = os.environ.get("MASONRY_SITE", "https://gcastellazzi.github.io/theMasonryArchive/")

FIELDS = ("title", "element", "technique", "material", "period")
EDITABLE = FIELDS + ("notes", "tags")
FIELD_IT = {"title": "titolo", "element": "elemento", "technique": "tecnica", "material": "materiale",
            "period": "epoca", "tags": "tag", "position": "posizione", "notes": "note"}
MAX_CARDS = 60


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def save(path: Path, payload: Any) -> None:
    """Scrittura atomica, stesso formato del pannello (JSON.stringify con 2 spazi)."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def missing_fields(record: dict[str, Any]) -> list[str]:
    """Come missingFields in src/types.ts."""
    missing = [f for f in ("title", "element", "technique") if not str(record.get(f) or "").strip()]
    if not record.get("tags"):
        missing.append("tags")
    lat, lng = record.get("lat"), record.get("lng")
    if not (isinstance(lat, (int, float)) and isinstance(lng, (int, float)) and -90 <= lat <= 90 and -180 <= lng <= 180):
        missing.append("position")
    return missing


def open_proposals(records: list[dict], suggestions: list[dict]) -> list[tuple[dict, list[dict]]]:
    """Foto non ancora approvate con proposte aperte (stesso criterio del pannello e di /proposte)."""
    by_record: dict[str, list[dict]] = {}
    for item in suggestions:
        if item.get("status") == "pending":
            by_record.setdefault(item["recordId"], []).append(item)
    return [(r, by_record[r["id"]]) for r in records if r.get("status") != "approved" and r["id"] in by_record]


def merge(record: dict[str, Any], items: list[dict]) -> dict[str, Any]:
    """Come mergeSuggestions nel pannello: i tag si sommano, gli altri campi si sostituiscono."""
    patch: dict[str, Any] = {}
    tags = list(record.get("tags") or [])
    for item in items:
        if item.get("kind") == "tag":
            if item["value"] not in tags:
                tags.append(item["value"])
        elif item.get("field"):
            patch[item["field"]] = item["value"]
    if tags != list(record.get("tags") or []):
        patch["tags"] = tags
    return patch


# --------------------------------------------------------------------------
# Numeri della pagina


def snapshot() -> list[str]:
    try:
        return load(SNAPSHOT)["records"]
    except (OSError, ValueError, KeyError):
        return []


def parse_refs(refs: list[str], numbered: list[str]) -> tuple[list[str], list[str]]:
    """'1 3 5-8', '1,3' o 'all'/'tutte' → id dei record; e gli errori leggibili."""
    if not numbered:
        return [], ["Nessuna pagina delle proposte: prima /revisione."]
    chosen: list[int] = []
    errors: list[str] = []
    for ref in " ".join(refs).replace(",", " ").split():
        if ref.lower() in ("all", "tutte", "tutto", "tutti"):
            chosen.extend(range(1, len(numbered) + 1))
            continue
        low, _, high = ref.partition("-")
        if low.isdigit() and (not high or high.isdigit()):
            start, end = int(low), int(high or low)
            chosen.extend(range(min(start, end), max(start, end) + 1))
        else:
            errors.append(f"«{ref}» non e' un numero")
    ids = []
    for n in dict.fromkeys(chosen):
        if 1 <= n <= len(numbered):
            ids.append(numbered[n - 1])
        else:
            errors.append(f"n. {n} non c'e' (la pagina va da 1 a {len(numbered)})")
    return ids, errors


def label(numbered: list[str], record_id: str) -> str:
    return f"n. {numbered.index(record_id) + 1}" if record_id in numbered else record_id


# --------------------------------------------------------------------------
# Azioni


def decide(refs: list[str], action: str) -> list[str]:
    """approve | accept | reject sulle foto indicate; righe di esito."""
    numbered = snapshot()
    ids, lines = parse_refs(refs, numbered)
    if not ids:
        return lines or ["Indica i numeri della pagina, ad esempio 1 3 5-8, oppure tutte."]
    records = load(RECORDS)
    suggestions = load(SUGGESTIONS)
    by_id = {r["id"]: r for r in records}
    pending = {rid: items for rid, items in ((r["id"], i) for r, i in open_proposals(records, suggestions))}
    stamp = now()
    for record_id in ids:
        record = by_id.get(record_id)
        where = f"{label(numbered, record_id)} ({(record or {}).get('location') or record_id})"
        if record is None:
            lines.append(f"• {where}: la foto non c'e' piu' nell'archivio")
            continue
        if record.get("status") == "approved" and action != "reject":
            lines.append(f"• {where}: gia' approvata")
            continue
        items = pending.get(record_id, [])
        if action == "reject":
            if not items:
                lines.append(f"• {where}: nessuna proposta aperta")
                continue
            for item in items:
                item.update(status="rejected", reviewedAt=stamp)
            lines.append(f"• {where}: {len(items)} proposte scartate")
            continue
        patch = merge(record, items)
        record.update(patch)
        for item in items:
            item.update(status="approved", reviewedAt=stamp)
        if action == "approve":
            missing = missing_fields(record)
            if missing:
                lines.append(f"• {where}: {'proposte accettate, ma ' if items else ''}non approvata: manca "
                             + ", ".join(FIELD_IT.get(m, m) for m in missing))
                continue
            record["status"] = "approved"
            lines.append(f"• {where}: approvata — «{record.get('title', '')}»")
        else:
            lines.append(f"• {where}: {len(items)} proposte accettate, foto ancora da approvare")
    save(RECORDS, records)
    save(SUGGESTIONS, suggestions)
    return lines


def set_field(ref: str, field: str, value: str) -> list[str]:
    numbered = snapshot()
    ids, errors = parse_refs([ref], numbered)
    if errors or len(ids) != 1:
        return errors or ["Indica una sola foto."]
    aliases = {v: k for k, v in FIELD_IT.items()}
    field = aliases.get(field.lower(), field.lower())
    if field not in EDITABLE:
        return [f"Campo sconosciuto: {field}. Campi: " + ", ".join(FIELD_IT[f] for f in EDITABLE)]
    records = load(RECORDS)
    record = next((r for r in records if r["id"] == ids[0]), None)
    if record is None:
        return ["La foto non c'e' piu' nell'archivio."]
    value = " ".join(value.split())
    if field == "tags":
        record["tags"] = [t.strip() for t in value.split(",") if t.strip()]
    else:
        record[field] = value
    # Un campo scritto a mano chiude le proposte per lo stesso campo: approvando
    # dopo, non devono tornare i valori del modello.
    suggestions = load(SUGGESTIONS)
    stamp = now()
    for item in suggestions:
        same = item.get("kind") == "tag" if field == "tags" else item.get("field") == field
        if item.get("recordId") == record["id"] and same and item.get("status") == "pending":
            item.update(status="rejected", reviewedAt=stamp)
    save(SUGGESTIONS, suggestions)
    save(RECORDS, records)
    shown = ", ".join(record["tags"]) if field == "tags" else record[field]
    return [f"✏️ {label(numbered, record['id'])}: {FIELD_IT.get(field, field)} = {shown}"]


# --------------------------------------------------------------------------
# Pagina HTML

CSS = """
:root{--ink:#1c1917;--muted:#78716c;--line:#e7e5e4;--bg:#fafaf9;--card:#fff;--accent:#c2410c;--new:#15803d;--warn:#b45309}
@media (prefers-color-scheme:dark){:root{--ink:#f5f5f4;--muted:#a8a29e;--line:#3f3a36;--bg:#1c1917;--card:#292524;--accent:#fb923c;--new:#4ade80;--warn:#fbbf24}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:760px;margin:0 auto;padding:20px 16px 48px}h1{font-size:22px;margin:0}.sub{color:var(--muted);margin:4px 0 16px}
.help{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px;margin-bottom:18px;font-size:14px}
.help code{white-space:nowrap}code{color:var(--accent);font-size:13px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;margin:0 0 16px;overflow:hidden}
.card img{width:100%;max-height:300px;object-fit:cover;display:block;background:var(--line)}
.body{padding:12px 14px}.head{display:flex;justify-content:space-between;gap:8px;align-items:baseline}
.num{font-size:22px;font-weight:700;color:var(--accent)}.place{color:var(--muted);font-size:13px;text-align:right}
table{width:100%;border-collapse:collapse;margin:8px 0;font-size:14px}td{padding:5px 4px;border-bottom:1px solid var(--line);vertical-align:top}
td:first-child{color:var(--muted);width:84px}.new{color:var(--new);font-weight:600}.old{color:var(--muted);text-decoration:line-through;display:block;font-size:13px}
.tag{display:inline-block;border:1px solid var(--line);border-radius:999px;padding:0 8px;margin:2px 3px 2px 0;font-size:13px}
.tag.new{border-color:var(--new)}.why{color:var(--muted);font-size:13px;margin:6px 0}.warn{color:var(--warn);font-size:13px}
.cmds{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}.cmds code{border:1px solid var(--line);border-radius:6px;padding:2px 6px}
a{color:var(--accent)}
"""


def thumbnail_uri(record: dict[str, Any]) -> str:
    """Miniatura incorporata: la pagina si apre da Telegram anche senza rete."""
    for key in ("thumbnail", "strip"):
        path = ROOT / "public" / (record.get(key) or "")
        if record.get(key) and path.is_file():
            kind = "webp" if path.suffix == ".webp" else "jpeg"
            return f"data:image/{kind};base64," + base64.b64encode(path.read_bytes()).decode()
    return ""


def card(n: int, record: dict[str, Any], items: list[dict]) -> str:
    e = html.escape
    patch = merge(record, items)
    after = {**record, **patch}
    rows = []
    for field in FIELDS:
        new = patch.get(field)
        old = str(record.get(field) or "")
        if new is not None and new != old:
            cell = (f'<span class="old">{e(old)}</span>' if old else "") + f'<span class="new">{e(new)}</span>'
        elif old:
            cell = e(old)
        else:
            continue
        rows.append(f"<tr><td>{FIELD_IT[field]}</td><td>{cell}</td></tr>")
    old_tags = list(record.get("tags") or [])
    tags = "".join(f'<span class="tag">{e(t)}</span>' for t in old_tags)
    tags += "".join(f'<span class="tag new">+ {e(t)}</span>' for t in after.get("tags", []) if t not in old_tags)
    if tags:
        rows.append(f"<tr><td>tag</td><td>{tags}</td></tr>")
    why = next((i.get("rationale") for i in items if i.get("rationale")), "")
    missing = missing_fields(after)
    warn = (f'<p class="warn">Anche accettando, mancherebbe: {", ".join(FIELD_IT.get(m, m) for m in missing)}. '
            f'Completa con <code>/correggi {n} campo valore</code>.</p>') if missing else ""
    image = thumbnail_uri(record)
    place = ", ".join(x for x in (record.get("location"), record.get("country")) if x) or "luogo sconosciuto"
    who = record.get("author") or ""
    return f"""<section class="card" id="n{n}">{f'<img src="{image}" alt="" loading="lazy">' if image else ''}
<div class="body"><div class="head"><span class="num">{n}</span><span class="place">{e(place)}<br>{e(who)} · {e(record['id'])}</span></div>
<table>{''.join(rows)}</table>
{f'<p class="why">{e(why[:400])}</p>' if why else ''}{warn}
<div class="cmds"><code>/approva {n}</code><code>/accetta_proposte {n}</code><code>/scarta {n}</code></div></div></section>"""


def write_doc() -> tuple[Path | None, list[str]]:
    records = load(RECORDS)
    rows = open_proposals(records, load(SUGGESTIONS))
    if not rows:
        return None, ["Nessuna proposta da esaminare."]
    shown = rows[:MAX_CARDS]
    numbered = [r["id"] for r, _ in shown]
    OUT.mkdir(parents=True, exist_ok=True)
    save(SNAPSHOT, {"createdAt": now(), "records": numbered})
    ready = sum(1 for r, items in shown if not missing_fields({**r, **merge(r, items)}))
    stamp = datetime.now().strftime("%d/%m/%Y %H:%M")
    more = f"<p class=\"sub\">Mostrate le prime {MAX_CARDS} di {len(rows)}: approvate queste, poi /revisione di nuovo.</p>" \
        if len(rows) > MAX_CARDS else ""
    page = f"""<!doctype html><html lang="it"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Proposte da rivedere</title><style>{CSS}</style></head>
<body><main><h1>Proposte da rivedere</h1>
<p class="sub">{len(shown)} foto · {ready} approvabili cosi' come sono · {stamp}</p>{more}
<div class="help">In <span class="new">verde</span> i valori proposti, barrati quelli che sostituirebbero.
Rispondi al bot con i numeri di questa pagina:<br>
<code>/approva 1 3 5-8</code> accetta le proposte e approva la foto (va online al prossimo /pubblica)<br>
<code>/approva tutte</code> tutte quelle complete<br>
<code>/accetta_proposte 2</code> accetta le proposte ma lascia la foto da approvare<br>
<code>/scarta 4</code> scarta le proposte<br>
<code>/correggi 2 titolo Nuovo titolo</code> cambia un campo prima di approvare (titolo, elemento, tecnica, materiale, epoca, note, tag separati da virgole)<br>
I numeri valgono finche' non chiedi una pagina nuova.</div>
{''.join(card(n, r, items) for n, (r, items) in enumerate(shown, 1))}
</main></body></html>"""
    path = OUT / f"proposte-{datetime.now():%Y-%m-%d-%H%M}.html"
    path.write_text(page, encoding="utf-8")
    summary = [f"🔎 Proposte da rivedere: {len(shown)} foto, {ready} approvabili cosi' come sono"]
    if len(rows) > MAX_CARDS:
        summary.append(f"(prime {MAX_CARDS} di {len(rows)})")
    summary.append("Apri la pagina allegata, poi rispondi con /approva 1 3 5-8, /approva tutte, "
                   "/accetta_proposte n, /scarta n, /correggi n campo valore.")
    return path, summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("doc", help="pagina HTML con le proposte numerate")
    for name in ("approve", "accept", "reject"):
        sub.add_parser(name).add_argument("refs", nargs="+")
    edit = sub.add_parser("set", help="cambia un campo")
    edit.add_argument("ref")
    edit.add_argument("field")
    edit.add_argument("value", nargs="+")
    parser.add_argument("--telegram", action="store_true", help="allegati come MEDIA: per il bot")
    args = parser.parse_args()

    if args.command == "doc":
        path, lines = write_doc()
        print("\n".join(lines))
        if path:
            print(f"MEDIA:{path}" if args.telegram else str(path))
    elif args.command == "set":
        print("\n".join(set_field(args.ref, args.field, " ".join(args.value))))
    else:
        lines = decide(args.refs, args.command)
        print("\n".join(lines))
        if args.command == "approve" and any("approvata —" in line for line in lines):
            print("\nVanno online con /pubblica → /pubblicaok.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
