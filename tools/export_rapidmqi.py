#!/usr/bin/env python3
"""Pannelli MQI dell'archivio come rilievi rapidMQI, uno per pannello.

Le foto approvate che il contributore ha legato a un pannello MQI (record["mqi"],
dal bot) diventano un file public/rapidmqi/<pannello>.json nel formato di
rapidMQI (schema 2): fronte, spessore ed elemento sono le viste face, section e
block, l'isometrica la vista isometric. Il sito lo apre con
rapidMQI/app/?survey=<url> oppure lo offre da scaricare.

Le foto vengono dagli originali (incoming/originals), orientate, ridotte a
2000 px sul lato lungo come fa rapidMQI e senza metadati (niente GPS). Dove il
contributore ha dato una misura, la vista riceve la scala; un rettangolo
diventa anche due righelli (base e altezza) e, sulla vista elemento, le
dimensioni l e h del blocco.

Il risultato e' deterministico: rigenerare senza modifiche non cambia i file,
cosi' /pubblica non vede differenze inesistenti.

    python3 tools/export_rapidmqi.py           # scrive e riassume
    python3 tools/export_rapidmqi.py --check   # dice cosa cambierebbe
"""

from __future__ import annotations

import argparse
import base64
import json
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
RECORDS = ROOT / "src" / "data" / "records.json"
INCOMING = Path(os.environ.get("MASONRY_INCOMING", ROOT / "incoming"))
OUT = ROOT / "public" / "rapidmqi"
SITE = os.environ.get("MASONRY_SITE", "https://gcastellazzi.github.io/theMasonryArchive/")

LONG_SIDE = 2000  # come downscale() di rapidMQI
QUALITY = 85
SCHEMA = 2

# Vista dell'archivio -> vista di rapidMQI, nell'ordine in cui si scelgono le foto.
VIEWS = {"front": "face", "thickness": "section", "unit": "block", "isometric": "isometric"}
MEASURABLE = {"face", "section", "block"}


def _magick() -> str:
    for name in ("magick", "convert"):
        if subprocess.run(["which", name], capture_output=True).returncode == 0:
            return name
    raise SystemExit("Serve ImageMagick (magick) per preparare le foto.")


def source_image(record: dict[str, Any]) -> Path | None:
    """L'originale se c'e', altrimenti la versione da 1600 px del sito."""
    digest = record.get("sourceHash")
    if digest:
        found = sorted((INCOMING / "originals").glob(f"{digest}.*"))
        if found:
            return found[0]
    for candidate in (ROOT / "public" / record.get("image", ""),
                      ROOT / "public" / "images" / f"{record['id']}_1600.webp"):
        if candidate.is_file():
            return candidate
    return None


def photo(record: dict[str, Any], magick: str) -> dict[str, Any] | None:
    """Foto come data URL JPEG, orientata, ridotta e senza metadati."""
    source = source_image(record)
    if source is None:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        if source.suffix.lower() in (".heic", ".heif"):
            # La libheif di ImageMagick non apre gli HEIC recenti: stessi convertitori dell'ingest.
            sys.path.insert(0, str(ROOT / "tools"))
            from ingest_photos import heic_converters

            decoded = Path(tmp) / "full.jpg"
            if not any(subprocess.run(c, capture_output=True).returncode == 0 and decoded.exists()
                       for c in heic_converters(source, decoded)):
                return None
            source = decoded
        return _encode(record, source, magick)


def _encode(record: dict[str, Any], source: Path, magick: str) -> dict[str, Any]:
    jpeg = subprocess.run(
        [magick, str(source), "-auto-orient", "-resize", f"{LONG_SIDE}x{LONG_SIDE}>", "-strip",
         "-quality", str(QUALITY), "-sampling-factor", "4:2:0", "-define", "jpeg:optimize-coding=true",
         "jpg:-"],
        capture_output=True, check=True).stdout
    size = subprocess.run([magick, "identify", "-format", "%w %h", "jpg:-"], input=jpeg,
                          capture_output=True, check=True).stdout.decode().split()
    width, height = int(size[0]), int(size[1])
    return {
        "src": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii"),
        "width": width,
        "height": height,
        "name": f"{record['id']}.jpg",
    }


def _px(point: list[float], width: int, height: int) -> dict[str, float]:
    return {"x": round(point[0] * width, 1), "y": round(point[1] * height, 1)}


def _dist(a: dict[str, float], b: dict[str, float]) -> float:
    return math.hypot(a["x"] - b["x"], a["y"] - b["y"])


def _cm(mm: float) -> str:
    value = mm / 10
    return f"{value:.0f}" if value == int(value) else f"{value:.1f}"


def measured(metric: dict[str, Any] | None, view: str, width: int, height: int,
             mark_id: str) -> tuple[dict | None, list[dict], dict[str, str]]:
    """Scala, righelli e dimensioni di una vista, dalla misura del contributore.

    La scala dell'archivio e' in mm per pixel dell'originale orientato; i punti
    sono frazioni della foto, quindi valgono per qualsiasi riduzione.
    """
    if not metric or view not in MEASURABLE or not metric.get("mmPerPx") or not metric.get("shapes"):
        return None, [], {}
    shape = metric["shapes"][0]
    points = [_px(p, width, height) for p in shape["points"]]
    ratio = width / metric["imageWidth"] if metric.get("imageWidth") else 1.0
    pixels_per_metre = round(1000 / metric["mmPerPx"] * ratio, 3)
    values = {m["label"]: m["mm"] for m in shape.get("measures", [])}

    if shape["type"] == "line":
        a, b = points[0], points[1]
        scale = {"pixelsPerMetre": pixels_per_metre,
                 "reference": {"a": a, "b": b, "length": round(values.get("length", 0) / 1000, 4)}}
        return scale, [], {}

    # Rettangolo: la base e' la coppia di lati piu' orizzontale, come in measure.py.
    p = points
    horizontal_first = abs(p[1]["x"] - p[0]["x"]) >= abs(p[1]["y"] - p[0]["y"])
    base = (p[0], p[1]) if horizontal_first else (p[1], p[2])
    side = (p[1], p[2]) if horizontal_first else (p[0], p[1])
    scale = {"pixelsPerMetre": pixels_per_metre,
             "reference": {"a": base[0], "b": base[1], "length": round(values.get("base", 0) / 1000, 4)}}
    # Sulla sezione un righello e' una quota del muro (WC); altrove un blocco campionato (SD).
    parameter = "WC" if view == "section" else "SD"
    marks = [
        {"id": f"{mark_id}-b", "parameter": parameter, "kind": "ruler", "label": "",
         "name": "b", "points": [dict(base[0]), dict(base[1])]},
        {"id": f"{mark_id}-h", "parameter": parameter, "kind": "ruler", "label": "",
         "name": "h", "points": [dict(side[0]), dict(side[1])]},
    ]
    dimensions: dict[str, str] = {}
    if view == "block" and "base" in values and "height" in values:
        dimensions = {"l": _cm(values["base"]), "h": _cm(values["height"])}
    return scale, marks, dimensions


def family(records: list[dict[str, Any]]) -> str:
    text = " ".join(" ".join([r.get("technique", ""), r.get("material", ""), " ".join(r.get("tags", []))])
                    for r in records).lower()
    brick = any(w in text for w in ("brick", "mattone", "laterizi"))
    stone = any(w in text for w in ("stone", "pietra", "rubble", "ashlar", "pebble", "ciottol"))
    return "mixed" if brick and stone else "brick" if brick else "stone"


def _empty_image() -> dict[str, Any]:
    return {"photo": None, "scale": None, "marks": [], "sketch": None, "dimensions": {}}


def survey(panel_id: str, records: list[dict[str, Any]], magick: str) -> dict[str, Any] | None:
    # Per ogni vista vale una foto: quella con la misura, se c'e', poi la prima scattata.
    records = sorted(records, key=lambda r: (not r.get("metric"), r.get("capturedAt") or "", r["id"]))
    images = {view: _empty_image() for view in VIEWS.values()}
    used: dict[str, dict[str, Any]] = {}
    extra: list[dict[str, Any]] = []
    notes: list[str] = []
    for record in records:
        view = VIEWS.get(record["mqi"].get("view"), "")
        if not view or view in used:
            extra.append(record)
            continue
        picture = photo(record, magick)
        if picture is None:
            extra.append(record)
            continue
        scale, marks, dimensions = measured(record.get("metric"), view, picture["width"],
                                            picture["height"], f"archive-{record['id']}")
        images[view] = {"photo": picture, "scale": scale, "marks": marks, "sketch": None,
                        "dimensions": dimensions}
        used[view] = record
        for warning in (record.get("metric") or {}).get("warnings", []) if scale else []:
            if warning.get("code") == "perspective":
                notes.append(f"The {view} photograph is in perspective: its two measured sides disagree "
                             f"by {round(warning['mismatch'] * 100)}%, so its scale is approximate.")
    if not used:
        return None

    first = records[0]
    place = ", ".join(x for x in (first.get("location"), first.get("country")) if x)
    authors = sorted({r.get("author", "") for r in records if r.get("author")})
    lines = [f"From The Masonry Archive, panel {panel_id}."]
    for view in (v for v in VIEWS.values() if v in used):
        record = used[view]
        lines.append(f"{view.capitalize()}: {record.get('title') or record['id']} — {SITE}#/record/{record['id']}")
        if record.get("notes"):
            lines.append(f"  {record['notes']}")
    lines += notes
    if extra:
        lines.append("Other photographs of this panel in the archive: "
                     + ", ".join(f"{SITE}#/record/{r['id']}" for r in extra))
    licences = sorted({r.get("license", "") for r in records if r.get("license")})
    if licences:
        lines.append(f"Photographs: {', '.join(authors) or 'archive contributors'}, {', '.join(licences)}.")

    panel = {
        "id": panel_id,
        "name": f"{first.get('location') or 'Panel'} · {panel_id}",
        "location": place,
        "description": "\n".join(lines),
        "family": family(records),
        "leaves": "double",
        "images": images,
        "view": next(iter(used)) if "face" not in used else "face",
        "assessment": {},
        "notes": {},
        "typology": None,
        "factors": [],
        "createdAt": (first.get("capturedAt") or "")[:19] or None,
    }
    return {
        "schema": SCHEMA,
        "app": "rapidMQI",
        "name": f"The Masonry Archive — {panel_id}",
        "site": place,
        "surveyor": ", ".join(authors),
        "date": (first.get("capturedAt") or "")[:10],
        "panels": [panel],
        "activePanelId": panel_id,
        "source": {"archive": SITE, "records": [r["id"] for r in records]},
    }


def panels(records: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Solo foto approvate, raggruppate per pannello."""
    out: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        mqi = record.get("mqi")
        if record.get("status") == "approved" and isinstance(mqi, dict) and mqi.get("panel"):
            out.setdefault(str(mqi["panel"]), []).append(record)
    return out


def export(check: bool = False) -> dict[str, list[str]]:
    records = json.loads(RECORDS.read_text(encoding="utf-8"))
    groups = panels(records)
    changes: dict[str, list[str]] = {"written": [], "unchanged": [], "removed": [], "skipped": []}
    wanted: set[str] = set()
    magick = _magick() if groups else ""
    for panel_id, group in sorted(groups.items()):
        data = survey(panel_id, group, magick)
        if data is None:
            changes["skipped"].append(panel_id)
            continue
        target = OUT / f"{panel_id}.json"
        wanted.add(target.name)
        text = json.dumps(data, ensure_ascii=False, indent=1) + "\n"
        if target.is_file() and target.read_text(encoding="utf-8") == text:
            changes["unchanged"].append(panel_id)
            continue
        changes["written"].append(panel_id)
        if not check:
            OUT.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
    if OUT.is_dir():
        for stale in sorted(OUT.glob("*.json")):
            if stale.name not in wanted:
                changes["removed"].append(stale.stem)
                if not check:
                    stale.unlink()
    return changes


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="non scrive, dice solo cosa cambierebbe")
    parser.add_argument("--json", action="store_true", help="riepilogo in JSON")
    args = parser.parse_args()
    changes = export(check=args.check)
    if args.json:
        print(json.dumps(changes))
    else:
        for key, label in (("written", "scritti"), ("unchanged", "invariati"),
                           ("removed", "rimossi"), ("skipped", "senza foto")):
            if changes[key]:
                print(f"{label}: {', '.join(changes[key])}")
        if not any(changes.values()):
            print("nessun pannello MQI fra le foto approvate")
    return 0


if __name__ == "__main__":
    sys.exit(main())
