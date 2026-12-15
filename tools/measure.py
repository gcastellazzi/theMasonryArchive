#!/usr/bin/env python3
"""Informazioni metriche di una foto: il segno disegnato dal contributore.

Il contributore rimanda la foto con sopra una retta o un rettangolo (strumento
Disegna di Telegram) e ne dichiara la misura. Qui:

- `detect`: confronta la foto disegnata con l'originale, isola il tratto e lo
  riconosce come retta (due estremi) o rettangolo (quattro vertici), anche se
  tracciato a mano libera;
- `parse_measure`: legge la misura scritta ("25 cm", "25 x 6 cm", "0,25 m");
- `metric`: ricava la scala (mm per pixel dell'originale) e, per il rettangolo,
  controlla che la scala orizzontale e quella verticale coincidano, cioe' che la
  foto sia frontale;
- `render`: ridisegna il segno pulito con le quote, per la conferma.

Le coordinate dei segni sono relative (0-1) all'immagine orientata, quindi
valgono per l'originale e per tutte le derivate. Solo libreria standard e
ImageMagick 7 (`magick`).

    python3 tools/measure.py detect ORIGINALE DISEGNATA [--json]
    python3 tools/measure.py metric ORIGINALE DISEGNATA "25 x 6 cm" --long-edge 4032 [--render OUT.jpg]
"""

from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
from collections import deque
from pathlib import Path
from typing import Any

# Lato lungo dell'immagine di lavoro: abbastanza per un tratto di dito, e il
# confronto pixel per pixel in Python resta sotto il secondo.
WORK = 1024
# Differenza minima (0-255, sul canale che cambia di piu') perche' un pixel sia tratto
# e non rumore di compressione: Telegram ricomprime la foto disegnata.
DIFF = 60
# Rapporto d'aspetto: oltre questo scarto la foto e' stata ritagliata.
ASPECT_TOLERANCE = 0.02
# Scala orizzontale e verticale del rettangolo: oltre questo scarto, prospettiva.
PERSPECTIVE_TOLERANCE = 0.10
FONT = "DejaVu-Sans"  # nome ImageMagick; vedi _font()


class MeasureError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


# --- immagini ----------------------------------------------------------------

def _pixels(path: Path, width: int, height: int) -> bytes:
    """RGB grezzo, orientato e ridotto a width x height esatti."""
    result = subprocess.run(
        ["magick", str(path), "-auto-orient", "-resize", f"{width}x{height}!", "-depth", "8", "rgb:-"],
        capture_output=True,
    )
    if result.returncode != 0 or len(result.stdout) != width * height * 3:
        raise MeasureError("unreadable", f"impossibile leggere {path.name}")
    return result.stdout


def image_size(path: Path) -> tuple[int, int]:
    """Larghezza e altezza dopo l'orientamento EXIF."""
    result = subprocess.run(
        ["magick", str(path), "-auto-orient", "-format", "%w %h", "info:"],
        capture_output=True, text=True,
    )
    try:
        width, height = (int(v) for v in result.stdout.split()[:2])
    except ValueError:
        raise MeasureError("unreadable", f"impossibile leggere {path.name}") from None
    return width, height


def _work_size(width: int, height: int) -> tuple[int, int]:
    ratio = WORK / max(width, height)
    return max(1, round(width * ratio)), max(1, round(height * ratio))


# --- tratto ------------------------------------------------------------------

def stroke_mask(original: Path, drawn: Path) -> tuple[list[tuple[int, int]], int, int]:
    """Pixel del tratto (coordinate dell'immagine di lavoro) e sue dimensioni."""
    ow, oh = image_size(original)
    dw, dh = image_size(drawn)
    if abs(ow / oh - dw / dh) > ASPECT_TOLERANCE * (ow / oh):
        raise MeasureError("cropped", "la foto disegnata ha proporzioni diverse dall'originale (ritagliata?)")
    width, height = _work_size(ow, oh)
    before = _pixels(original, width, height)
    after = _pixels(drawn, width, height)

    mask = bytearray(width * height)
    for i in range(width * height):
        j = 3 * i
        if (abs(after[j] - before[j]) > DIFF or abs(after[j + 1] - before[j + 1]) > DIFF
                or abs(after[j + 2] - before[j + 2]) > DIFF):
            mask[i] = 1

    # Via i puntini isolati del rumore JPEG: un pixel di tratto ha vicini di tratto.
    clean = bytearray(width * height)
    for y in range(1, height - 1):
        row = y * width
        for x in range(1, width - 1):
            i = row + x
            if mask[i] and (mask[i - 1] + mask[i + 1] + mask[i - width] + mask[i + width]
                            + mask[i - width - 1] + mask[i - width + 1]
                            + mask[i + width - 1] + mask[i + width + 1]) >= 3:
                clean[i] = 1

    # Componenti connesse: si tengono le grandi (un rettangolo a mano puo' avere
    # una interruzione), si scartano i residui sparsi.
    seen = bytearray(width * height)
    parts: list[list[int]] = []
    for start in range(width * height):
        if not clean[start] or seen[start]:
            continue
        seen[start] = 1
        part, queue = [], deque([start])
        while queue:
            i = queue.popleft()
            part.append(i)
            x, y = i % width, i // width
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    nx, ny = x + dx, y + dy
                    if 0 <= nx < width and 0 <= ny < height:
                        k = ny * width + nx
                        if clean[k] and not seen[k]:
                            seen[k] = 1
                            queue.append(k)
        parts.append(part)
    if not parts:
        raise MeasureError("no_stroke", "nessun segno trovato: la foto disegnata e' uguale all'originale")
    biggest = max(len(p) for p in parts)
    keep = [i for p in parts if len(p) >= 0.2 * biggest for i in p]
    if len(keep) < 30:
        raise MeasureError("no_stroke", "il segno e' troppo piccolo")
    changed = sum(mask) / (width * height)
    if changed > 0.25:
        raise MeasureError("different", "la foto disegnata non sembra la stessa foto")
    return [(i % width, i // width) for i in keep], width, height


# --- geometria ---------------------------------------------------------------

def _hull(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    pts = sorted(set(points))
    if len(pts) < 3:
        return pts

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list[tuple[float, float]] = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    upper: list[tuple[float, float]] = []
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def _min_rect(points: list[tuple[float, float]]) -> tuple[float, float, float, float, float]:
    """Rettangolo di area minima: centro x, y, lati a >= b, angolo del lato a."""
    hull = _hull(points)
    best = None
    for k in range(len(hull)):
        (x1, y1), (x2, y2) = hull[k], hull[(k + 1) % len(hull)]
        angle = math.atan2(y2 - y1, x2 - x1)
        c, s = math.cos(angle), math.sin(angle)
        us = [x * c + y * s for x, y in hull]
        vs = [-x * s + y * c for x, y in hull]
        area = (max(us) - min(us)) * (max(vs) - min(vs))
        if best is None or area < best[0]:
            best = (area, angle, min(us), max(us), min(vs), max(vs))
    _, angle, u0, u1, v0, v1 = best
    c, s = math.cos(angle), math.sin(angle)
    uc, vc = (u0 + u1) / 2, (v0 + v1) / 2
    cx, cy = uc * c - vc * s, uc * s + vc * c
    a, b = u1 - u0, v1 - v0
    if b > a:
        a, b, angle = b, a, angle + math.pi / 2
    return cx, cy, a, b, angle


def _corners(cx, cy, a, b, angle) -> list[tuple[float, float]]:
    c, s = math.cos(angle), math.sin(angle)
    out = []
    for du, dv in ((-a / 2, -b / 2), (a / 2, -b / 2), (a / 2, b / 2), (-a / 2, b / 2)):
        out.append((cx + du * c - dv * s, cy + du * s + dv * c))
    return out


def classify(points: list[tuple[int, int]], width: int, height: int) -> dict[str, Any]:
    """Retta o rettangolo, in coordinate relative (0-1)."""
    cx, cy, a, b, angle = _min_rect([(float(x), float(y)) for x, y in points])
    # Spessore del tratto: area / lunghezza della linea centrale (stima).
    if b < 0.12 * a:
        thickness = len(points) / max(a, 1)
        # Retta: gli estremi sono gli estremi lungo l'asse, meno mezzo spessore.
        half = max(a / 2 - thickness / 2, 1)
        c, s = math.cos(angle), math.sin(angle)
        ends = [(cx - half * c, cy - half * s), (cx + half * c, cy + half * s)]
        ends.sort(key=lambda p: (p[0], p[1]))
        return {"type": "line", "points": [[round(x / width, 5), round(y / height, 5)] for x, y in ends],
                "thickness": round(thickness / max(width, height), 5)}

    # Non e' una retta, quindi e' un rettangolo. A mano i lati sporgono oltre gli
    # angoli: invece del rettangolo che contiene tutto il tratto, i lati si cercano
    # dove il tratto si addensa (i picchi della distribuzione lungo i due assi).
    c, s = math.cos(angle), math.sin(angle)
    uv = [((x - cx) * c + (y - cy) * s, -(x - cx) * s + (y - cy) * c) for x, y in points]
    thickness = len(points) / max(2 * (a + b), 1)
    u0, u1 = _side_peaks([u for u, _ in uv], a, thickness)
    v0, v1 = _side_peaks([v for _, v in uv], b, thickness)
    ra, rb = u1 - u0, v1 - v0
    rcx = cx + ((u0 + u1) / 2) * c - ((v0 + v1) / 2) * s
    rcy = cy + ((u0 + u1) / 2) * s + ((v0 + v1) / 2) * c

    # Quanto il rettangolo trovato spiega il tratto: pixel vicini al perimetro e
    # perimetro coperto dal tratto. Sotto soglia si chiede conferma, non si rifiuta.
    tol = max(thickness * 1.5, 0.04 * rb, 3)
    near = sum(1 for u, v in uv
               if min(abs(abs(u - (u0 + u1) / 2) - ra / 2), abs(abs(v - (v0 + v1) / 2) - rb / 2)) <= tol
               and abs(u - (u0 + u1) / 2) <= ra / 2 + tol and abs(v - (v0 + v1) / 2) <= rb / 2 + tol)
    occupied = {(int(x) // 4, int(y) // 4) for x, y in points}
    corners = _corners(rcx, rcy, ra, rb, angle)
    samples = covered = 0
    for (x1, y1), (x2, y2) in zip(corners, corners[1:] + corners[:1]):
        for t in [i / 20 for i in range(20)]:
            gx, gy = int(x1 + (x2 - x1) * t) // 4, int(y1 + (y2 - y1) * t) // 4
            samples += 1
            if any((gx + dx, gy + dy) in occupied for dx in (-2, -1, 0, 1, 2) for dy in (-2, -1, 0, 1, 2)):
                covered += 1
    confident = near / len(points) >= 0.85 and covered / samples >= 0.8
    return {"type": "rect", "points": [[round(x / width, 5), round(y / height, 5)] for x, y in _order(corners)],
            "thickness": round(thickness / max(width, height), 5), "confident": confident}


def _side_peaks(values: list[float], span: float, thickness: float) -> tuple[float, float]:
    """Le due posizioni (una per meta') dove il tratto si concentra: i due lati paralleli."""
    lo = min(values)
    bins: dict[int, int] = {}
    for value in values:
        k = int(value - lo)
        bins[k] = bins.get(k, 0) + 1
    size = int(max(values) - lo) + 1
    radius = max(1, int(thickness))
    smooth = [sum(bins.get(k + d, 0) for d in range(-radius, radius + 1)) for k in range(size)]
    half = size // 2
    first = max(range(0, max(half, 1)), key=lambda k: smooth[k])
    second = max(range(half, size), key=lambda k: smooth[k]) if size > 1 else first
    return lo + first, lo + second


def _order(corners: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Vertici in senso orario a partire da quello in alto a sinistra."""
    cx = sum(p[0] for p in corners) / 4
    cy = sum(p[1] for p in corners) / 4
    ring = sorted(corners, key=lambda p: math.atan2(p[1] - cy, p[0] - cx))
    start = min(range(4), key=lambda k: ring[k][0] + ring[k][1])
    return ring[start:] + ring[:start]


def detect(original: Path, drawn: Path) -> dict[str, Any]:
    points, width, height = stroke_mask(original, drawn)
    shape = classify(points, width, height)
    shape["aspect"] = round(width / height, 5)
    return shape


# --- misure ------------------------------------------------------------------

UNITS = {"mm": 1.0, "cm": 10.0, "dm": 100.0, "m": 1000.0}
_NUMBER = r"(\d+(?:[.,]\d+)?)"


def parse_measure(text: str, shape_type: str) -> list[float]:
    """Misure in millimetri: [lunghezza] per la retta, [base, altezza] per il rettangolo.

    Accetta "25", "25 cm", "250mm", "0,25 m", "25 x 6", "25×6 cm", "25 cm x 6 cm",
    "base 25 altezza 6". Senza unita': centimetri.
    """
    # "25x6" e "25cmx6cm": la x che separa le misure si stacca dai numeri.
    lowered = text.lower().replace("×", " x ").replace("*", " x ").replace("x", " x ")
    found = re.findall(_NUMBER + r"\s*(mm|cm|dm|m)?\b", lowered)
    if not found:
        raise MeasureError("no_number", "nessuna misura trovata")
    last_unit = next((u for _, u in reversed(found) if u), "cm")
    values = [float(n.replace(",", ".")) * UNITS[u or last_unit] for n, u in found]
    want = 1 if shape_type == "line" else 2
    if len(values) != want:
        raise MeasureError("count", f"servono {want} misure, ne ho lette {len(values)}")
    if any(v <= 0 or v > 100_000 for v in values):
        raise MeasureError("range", "misura fuori scala")
    return values


def _dist(p, q, width, height) -> float:
    return math.hypot((p[0] - q[0]) * width, (p[1] - q[1]) * height)


def metric(shape: dict[str, Any], values_mm: list[float], width: int, height: int) -> dict[str, Any]:
    """Scala in mm per pixel dell'originale (width x height, orientato)."""
    pts = shape["points"]
    warnings = []
    if shape["type"] == "line":
        pixels = _dist(pts[0], pts[1], width, height)
        if pixels < 0.03 * max(width, height):
            raise MeasureError("short", "il segno e' troppo corto per una misura affidabile")
        scale = values_mm[0] / pixels
        measures = [{"label": "length", "mm": values_mm[0], "px": round(pixels, 1)}]
    else:
        sides = [_dist(pts[k], pts[(k + 1) % 4], width, height) for k in range(4)]
        # La base e' la coppia di lati piu' orizzontale nell'immagine.
        dx = abs(pts[1][0] - pts[0][0]) * width
        dy = abs(pts[1][1] - pts[0][1]) * height
        horizontal_first = dx >= dy
        base_px = (sides[0] + sides[2]) / 2 if horizontal_first else (sides[1] + sides[3]) / 2
        height_px = (sides[1] + sides[3]) / 2 if horizontal_first else (sides[0] + sides[2]) / 2
        sx, sy = values_mm[0] / base_px, values_mm[1] / height_px
        scale = (sx + sy) / 2
        mismatch = abs(sx - sy) / scale
        if mismatch > PERSPECTIVE_TOLERANCE:
            warnings.append({"code": "perspective", "mismatch": round(mismatch, 3)})
        measures = [{"label": "base", "mm": values_mm[0], "px": round(base_px, 1)},
                    {"label": "height", "mm": values_mm[1], "px": round(height_px, 1)}]
    return {
        "unit": "mm",
        "mmPerPx": round(scale, 6),
        "imageWidth": width,
        "imageHeight": height,
        "shapes": [{"type": shape["type"], "points": pts, "measures": measures}],
        "warnings": warnings,
    }


def _font() -> str:
    """File del carattere: ImageMagick (AppImage) non trova i font di sistema per nome."""
    found = subprocess.run(["fc-match", "-f", "%{file}", "DejaVu Sans"], capture_output=True, text=True)
    return found.stdout.strip() or FONT


def _label(mm: float) -> str:
    if mm >= 1000:
        return f"{mm / 1000:.2f} m".replace(".", ",")
    if mm >= 10:
        value = mm / 10
        return (f"{value:.0f} cm" if value == int(value) else f"{value:.1f} cm").replace(".", ",")
    return f"{mm:.0f} mm"


def render(image: Path, data: dict[str, Any], out: Path, size: int = 1280) -> Path:
    """Foto con il segno ridisegnato e le quote, per la conferma su Telegram."""
    width, height = image_size(image)
    ratio = min(1.0, size / max(width, height))
    w, h = round(width * ratio), round(height * ratio)
    stroke = max(3, round(max(w, h) / 300))
    font = max(18, round(max(w, h) / 40))
    draw: list[str] = []
    shape = data["shapes"][0]
    pts = [(x * w, y * h) for x, y in shape["points"]]
    if shape["type"] == "line":
        (x1, y1), (x2, y2) = pts
        draw.append(f"line {x1:.1f},{y1:.1f} {x2:.1f},{y2:.1f}")
        # Tacche alle estremita', perpendicolari alla retta.
        ang = math.atan2(y2 - y1, x2 - x1) + math.pi / 2
        t = stroke * 4
        for x, y in pts:
            draw.append(f"line {x - t * math.cos(ang):.1f},{y - t * math.sin(ang):.1f} "
                        f"{x + t * math.cos(ang):.1f},{y + t * math.sin(ang):.1f}")
        # Quota accanto alla retta, dal lato in alto, per non coprire il segno.
        nx, ny = -(y2 - y1), x2 - x1
        norm = math.hypot(nx, ny) or 1
        if ny > 0:
            nx, ny = -nx, -ny
        push = font * 1.1
        labels = [((x1 + x2) / 2 + nx / norm * push, (y1 + y2) / 2 + ny / norm * push,
                   _label(shape["measures"][0]["mm"]))] if shape.get("measures") else []
    else:
        draw.append("polygon " + " ".join(f"{x:.1f},{y:.1f}" for x, y in pts))
        horizontal_first = abs(pts[1][0] - pts[0][0]) >= abs(pts[1][1] - pts[0][1])
        base_edge = (pts[0], pts[1]) if horizontal_first else (pts[1], pts[2])
        side_edge = (pts[1], pts[2]) if horizontal_first else (pts[0], pts[1])
        labels = []
        measures = shape.get("measures") or []
        for edge, measure in zip((base_edge, side_edge), measures):
            (ax, ay), (bx, by) = edge
            # Quota fuori dal rettangolo, dalla parte del lato quotato.
            mx, my = (ax + bx) / 2, (ay + by) / 2
            cx = sum(p[0] for p in pts) / 4
            cy = sum(p[1] for p in pts) / 4
            dist = math.hypot(mx - cx, my - cy) or 1
            text = _label(measure["mm"])
            vertical = abs(by - ay) > abs(bx - ax)
            push = font * (0.45 * len(text) + 0.6) if vertical else font * 1.1
            labels.append((mx + (mx - cx) / dist * push, my + (my - cy) / dist * push, text))
    command = ["magick", str(image), "-auto-orient", "-resize", f"{w}x{h}!",
               "-fill", "none", "-stroke", "#ffd400", "-strokewidth", str(stroke)]
    for item in draw:
        command += ["-draw", item]
    command += ["-font", _font(), "-pointsize", str(font), "-stroke", "none"]
    for x, y, text in labels:
        x = min(max(x, font * 2.5), w - font * 2.5)
        y = min(max(y, font), h - font)
        geometry = f"{x - w / 2:+.0f}{y - h / 2:+.0f}"
        command += ["-undercolor", "#000000b0", "-fill", "#ffd400", "-gravity", "center",
                    "-annotate", geometry, f" {text} "]
    if data.get("mmPerPx"):
        footer = (f" scala: 1 px = {data['mmPerPx']:.3f} mm "
                  f"({data['imageWidth']}×{data['imageHeight']} px) ").replace(".", ",")
        command += ["-gravity", "south", "-pointsize", str(round(font * 0.7)), "-annotate", "+0+8", footer]
    command += ["-quality", "85", str(out)]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        raise MeasureError("render", result.stderr.strip()[:200])
    return out


def render_shape(image: Path, shape: dict[str, Any], out: Path) -> Path:
    """Solo il segno riconosciuto, senza quote: per chiedere se e' quello giusto."""
    return render(image, {"shapes": [shape]}, out)


# --- CLI ---------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("detect", help="riconosce il segno")
    one.add_argument("original", type=Path)
    one.add_argument("drawn", type=Path)
    two = sub.add_parser("metric", help="segno + misura -> scala")
    two.add_argument("original", type=Path)
    two.add_argument("drawn", type=Path)
    two.add_argument("measure", help='es. "25 cm" o "25 x 6 cm"')
    two.add_argument("--long-edge", type=int, help="lato lungo dell'originale a piena risoluzione, in px")
    two.add_argument("--render", type=Path, help="immagine di conferma da scrivere")
    args = parser.parse_args()
    try:
        shape = detect(args.original, args.drawn)
        if args.command == "detect":
            print(json.dumps(shape, indent=2))
            return 0
        width, height = image_size(args.original)
        if args.long_edge:
            ratio = args.long_edge / max(width, height)
            width, height = round(width * ratio), round(height * ratio)
        data = metric(shape, parse_measure(args.measure, shape["type"]), width, height)
        if args.render:
            render(args.original, data, args.render)
        print(json.dumps(data, indent=2))
    except MeasureError as error:
        print(json.dumps({"error": error.code, "message": error.message}), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
