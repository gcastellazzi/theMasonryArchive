#!/usr/bin/env python3
"""Guida illustrata per i contributori, in italiano e in inglese.

Genera due pagine non collegate dal menu del sito (le linka il bot Telegram):

    public/guida/index.html   italiano
    public/guide/index.html   inglese

con le figure in SVG (public/guida/img/<lingua>-<figura>.svg), disegnate qui
come schemi di uno schermo Telegram, e le stesse figure in PNG per il bot
(hermes/plugins/masonry_contrib/guide/), perche' Telegram non mostra gli SVG.

Le figure sono schematiche apposta: valgono per iPhone e Android, e si possono
sostituire con screenshot veri tenendo lo stesso nome di file.

    python3 tools/make_guide.py
"""

from __future__ import annotations

import html
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGES = {"it": ROOT / "public" / "guida", "en": ROOT / "public" / "guide"}
IMG = ROOT / "public" / "guida" / "img"
BOT = ROOT / "hermes" / "plugins" / "masonry_contrib" / "guide"
BOT_FIGURES = ("file", "caption")  # quelle che il bot manda a registrazione completata
BOT_LINK = "https://t.me/the_masonry_archive_bot"

FONT = "DejaVu Sans, Helvetica, Arial, sans-serif"
INK = "#1f2933"
MUTED = "#6b7785"
ACCENT = "#8b1e1e"  # il rosso del sito
TG = "#3390ec"  # azzurro Telegram
CHAT = "#dfe8e1"
USER = "#e3fbd3"
YELLOW = "#ffd400"

# ---------------------------------------------------------------- testi --

T = {
    "it": {
        "lang": "it",
        "other": ("English version", "../guide/"),
        "title": "Come contribuire a The Masonry Archive",
        "lead": ("Una guida in pochi passi per inviare le tue foto di murature storiche dal bot "
                 "Telegram. Ogni foto viene controllata a mano prima di essere pubblicata."),
        "bot": "The Masonry Archive",
        "online": "bot",
        "message": "Messaggio",
        "caption_ph": "Aggiungi una didascalia",
        # registrazione
        "q1": "1/3 · Nome e cognome?", "a1": "Mario Rossi",
        "q2": ["2/3 · Ruolo? Rispondi con il numero:", "1 Studente · 2 Dottorando", "3 Ricercatore · 4 Professionista"],
        "a2": "3",
        "q3": "3/3 · Università o azienda?", "a3": "Università di Bologna",
        "q4": ["Riepilogo: Mario Rossi", "Ricercatore · Università di Bologna", "Accetti licenza e privacy? (si/no)"],
        "a4": "si",
        # allegati
        "gallery": "Galleria", "file": "File", "location": "Posizione",
        "from_gallery": "Dalla galleria foto", "browse": "Sfoglia i file",
        "send_location": "Invia la mia posizione attuale",
        "doc_name": "IMG_4821.HEIC", "doc_size": "3,2 MB",
        "doc_caption": "Degrado dei giunti di malta",
        "received": ["Foto ricevuta, grazie!", "È in moderazione: riceverai", "qui un messaggio con l'esito."],
        "address": "Via Zamboni 33, Bologna",
        "measure_caption": "25 x 6 cm",
        "views": ["Fronte", "Spessore", "Isometrica", "Elemento"],
        "steps": {
            "file": ["Tocca la graffetta", "Scegli File, poi la foto"],
            "location": ["Graffetta → Posizione", "oppure scrivi l'indirizzo"],
            "measure": ["Matita: disegna sulla foto", "Scrivi la misura e invia"],
        },
        # pagina
        "sections": [
            ("start", "1. Entra", [
                "Apri il bot <a href=\"{bot}\">@the_masonry_archive_bot</a> e tocca <b>Avvia</b>.",
                "Se hai un <b>codice d'invito</b>, scrivilo nella chat.",
                "Se non ce l'hai, <b>presentati in un solo messaggio</b>: nome e cognome, ruolo, "
                "università o azienda, e perché vuoi contribuire. L'amministratore ti risponde nella chat.",
            ], None),
            ("register", "2. Registrati: tre domande", [
                "Scegli la lingua (IT o EN), poi rispondi a tre domande: <b>nome e cognome</b>, "
                "<b>ruolo</b> (con un numero) e <b>università o azienda</b>.",
                "Il bot ti mostra il riepilogo: rispondi <b>si</b> se è giusto e accetti licenza e privacy, "
                "oppure <b>correggi</b> per rifare le domande.",
            ], "register"),
            ("file", "3. Invia le foto come FILE", [
                "Tocca la <b>graffetta</b>, scegli <b>File</b> e poi la foto dalla galleria.",
                "Così la foto conserva <b>posizione GPS e data</b>. Inviata come foto normale, Telegram la "
                "comprime e cancella la posizione.",
                "Puoi inviarne più di una insieme.",
            ], "file"),
            ("caption", "4. Scrivi perché la invii", [
                "Nella <b>didascalia</b> scrivi cosa mostra o perché è interessante, per esempio "
                "«degrado dei giunti di malta» o «apparecchiatura a spina di pesce».",
                "Se dimentichi la didascalia, il bot te lo chiede dopo.",
            ], "caption"),
            ("location", "5. Se manca la posizione", [
                "Se la foto non ha il GPS il bot ti chiede da dove viene.",
                "Sei sul posto? <b>Graffetta → Posizione → Invia la mia posizione attuale</b>.",
                "È una foto vecchia? <b>Scrivi l'indirizzo</b> o il luogo, anche approssimativo.",
            ], "location"),
            ("mqi", "6. Foto per l'MQI (facoltativo)", [
                "Se il motivo dello scatto è l'<b>MQI</b> (indice di qualità muraria), il bot raggruppa le foto "
                "dello stesso muro in un <b>pannello</b> e ti chiede la <b>vista</b> di ciascuna: "
                "fronte, spessore, isometrica o elemento (un mattone o un concio).",
            ], "views"),
            ("measure", "7. Aggiungi una misura (facoltativo)", [
                "Per fronte, spessore ed elemento il bot ti propone di aggiungere una misura.",
                "Rimanda la <b>stessa foto</b> (va bene come foto normale), tocca la <b>matita</b> e disegna "
                "una <b>retta</b> o un <b>rettangolo</b> su qualcosa di cui conosci la misura, senza ritagliare.",
                "Scrivi la misura (es. «25 cm» o «25 x 6 cm»): il bot ti rimanda la foto quotata da confermare.",
                "La misura vale sul piano del muro: scatta il più frontale possibile.",
            ], "measure"),
            ("after", "8. Dopo l'invio", [
                "Ogni foto viene controllata a mano. Quando è pubblicata ricevi un messaggio con il link.",
                "Per correggere qualcosa (descrizione, posizione) scrivilo al bot. "
                "Il comando <b>/new</b> fa ripartire la conversazione.",
            ], None),
            ("licence", "Licenza e privacy", [
                "Inviando una foto confermi di averla scattata tu e la concedi con licenza "
                "<b>CC BY 4.0</b>: chiunque può riusarla citandoti.",
                "Conserviamo nome, ruolo, affiliazione e il tuo ID Telegram solo per attribuirti le foto e "
                "avvisarti dell'esito. Le foto non accettate vengono eliminate. Puoi chiedere in ogni momento "
                "di cancellare i tuoi dati.",
            ], None),
        ],
        "open_bot": "Apri il bot",
        "site": "Torna all'archivio",
    },
    "en": {
        "lang": "en",
        "other": ("Versione italiana", "../guida/"),
        "title": "How to contribute to The Masonry Archive",
        "lead": ("A short guide to sending your photos of historic masonry through the Telegram bot. "
                 "Every photo is checked by hand before it is published."),
        "bot": "The Masonry Archive",
        "online": "bot",
        "message": "Message",
        "caption_ph": "Add a caption",
        "q1": "1/3 · Full name?", "a1": "Jane Smith",
        "q2": ["2/3 · Role? Reply with the number:", "1 Student · 2 PhD candidate", "3 Researcher · 4 Professional"],
        "a2": "3",
        "q3": "3/3 · University or company?", "a3": "University of Bologna",
        "q4": ["Summary: Jane Smith", "Researcher · University of Bologna", "Licence and privacy OK? (yes/no)"],
        "a4": "yes",
        "gallery": "Gallery", "file": "File", "location": "Location",
        "from_gallery": "From the photo gallery", "browse": "Browse files",
        "send_location": "Send my current location",
        "doc_name": "IMG_4821.HEIC", "doc_size": "3.2 MB",
        "doc_caption": "Decay of the mortar joints",
        "received": ["Photo received, thank you!", "It is under review: you'll", "get the outcome here."],
        "address": "Via Zamboni 33, Bologna",
        "measure_caption": "25 x 6 cm",
        "views": ["Front", "Thickness", "Isometric", "Unit"],
        "steps": {
            "file": ["Tap the paperclip", "Choose File, then the photo"],
            "location": ["Paperclip → Location", "or type the address"],
            "measure": ["Pencil: draw on the photo", "Type the size and send"],
        },
        "sections": [
            ("start", "1. Get in", [
                "Open <a href=\"{bot}\">@the_masonry_archive_bot</a> and tap <b>Start</b>.",
                "If you have an <b>invitation code</b>, type it in the chat.",
                "If you don't, <b>introduce yourself in one message</b>: full name, role, university or "
                "company, and why you would like to contribute. The administrator replies in the chat.",
            ], None),
            ("register", "2. Register: three questions", [
                "Choose your language (EN or IT), then answer three questions: <b>full name</b>, "
                "<b>role</b> (a number) and <b>university or company</b>.",
                "The bot shows a summary: reply <b>yes</b> if it is right and you accept the licence and "
                "privacy terms, or <b>edit</b> to answer again.",
            ], "register"),
            ("file", "3. Send photos as FILES", [
                "Tap the <b>paperclip</b>, choose <b>File</b>, then the photo from your gallery.",
                "This keeps the photo's <b>GPS position and date</b>. Sent as an ordinary photo, Telegram "
                "compresses it and removes the position.",
                "You can send several at once.",
            ], "file"),
            ("caption", "4. Say why you are sending it", [
                "In the <b>caption</b>, write what it shows or why it matters, for example "
                "\"decay of the mortar joints\" or \"herringbone bond\".",
                "If you forget the caption, the bot asks afterwards.",
            ], "caption"),
            ("location", "5. If the position is missing", [
                "If the photo has no GPS, the bot asks where it was taken.",
                "On site? <b>Paperclip → Location → Send my current location</b>.",
                "An older photo? <b>Type the address</b> or the place, even roughly.",
            ], "location"),
            ("mqi", "6. Photos for the MQI (optional)", [
                "If the reason for the photo is the <b>MQI</b> (masonry quality index), the bot groups the "
                "photos of the same wall in a <b>panel</b> and asks the <b>view</b> of each: front, "
                "thickness, isometric or unit (a single brick or stone).",
            ], "views"),
            ("measure", "7. Add a measurement (optional)", [
                "For front, thickness and unit, the bot offers to add a measurement.",
                "Send the <b>same photo</b> again (an ordinary photo is fine), tap the <b>pencil</b> and draw a "
                "<b>line</b> or a <b>rectangle</b> on something whose size you know. Don't crop it.",
                "Type the size (e.g. \"25 cm\" or \"25 x 6 cm\"): the bot sends back the dimensioned photo "
                "to confirm.",
                "The measurement holds on the plane of the wall: take the photo as square-on as you can.",
            ], "measure"),
            ("after", "8. After sending", [
                "Every photo is checked by hand. When it is published you get a message with the link.",
                "To correct something (description, position), tell the bot. The <b>/new</b> command "
                "restarts the conversation.",
            ], None),
            ("licence", "Licence and privacy", [
                "By sending a photo you confirm that you took it and you license it under <b>CC BY 4.0</b>: "
                "anyone may reuse it, crediting you.",
                "We keep your name, role, affiliation and Telegram ID only to credit your photos and tell you "
                "the outcome. Photos that aren't accepted are deleted. You can ask to delete your data at any "
                "time.",
            ], None),
        ],
        "open_bot": "Open the bot",
        "site": "Back to the archive",
    },
}

# -------------------------------------------------------------- disegno --


def esc(text: str) -> str:
    return html.escape(text, quote=True)


def text(x: float, y: float, value: str, size: int = 13, fill: str = INK, weight: str = "normal",
         anchor: str = "start") -> str:
    return (f'<text x="{x:.0f}" y="{y:.0f}" font-family="{FONT}" font-size="{size}" fill="{fill}" '
            f'font-weight="{weight}" text-anchor="{anchor}">{esc(value)}</text>')


def width_of(value: str, size: int = 13) -> float:
    return len(value) * size * 0.62


def phone(x: float, y: float, w: float, h: float, body: str, header: str = "", bot: str = "") -> str:
    """Cornice di un telefono con la barra della chat."""
    out = [f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="28" fill="#111" />',
           f'<rect x="{x + 8}" y="{y + 8}" width="{w - 16}" height="{h - 16}" rx="22" fill="{CHAT}" />']
    if bot:
        out += [f'<rect x="{x + 8}" y="{y + 8}" width="{w - 16}" height="54" rx="22" fill="#fff" />',
                f'<rect x="{x + 8}" y="{y + 40}" width="{w - 16}" height="22" fill="#fff" />',
                f'<circle cx="{x + 40}" cy="{y + 35}" r="15" fill="{ACCENT}" />',
                text(x + 40, y + 40, "MA", 11, "#fff", "bold", "middle"),
                text(x + 64, y + 33, bot, 13, INK, "bold"),
                text(x + 64, y + 49, header, 11, MUTED)]
    return "\n".join(out) + "\n" + body


def bubble(x: float, y: float, lines: list[str] | str, user: bool, right: float = 0) -> tuple[str, float]:
    """Fumetto; per l'utente x e' il bordo destro. Restituisce svg e y successivo."""
    lines = [lines] if isinstance(lines, str) else lines
    w = max(width_of(line) for line in lines) + 22
    h = 18 * len(lines) + 14
    left = (right or x) - w if user else x
    out = [f'<rect x="{left:.0f}" y="{y:.0f}" width="{w:.0f}" height="{h}" rx="12" '
           f'fill="{USER if user else "#fff"}" />']
    for i, line in enumerate(lines):
        out.append(text(left + 11, y + 22 + 18 * i, line))
    return "\n".join(out), y + h + 10


def badge(x: float, y: float, n: int) -> str:
    return (f'<circle cx="{x}" cy="{y}" r="13" fill="{ACCENT}" stroke="#fff" stroke-width="2" />'
            + text(x, y + 5, str(n), 14, "#fff", "bold", "middle"))


def ring(x: float, y: float, w: float, h: float) -> str:
    return (f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="none" stroke="{ACCENT}" '
            f'stroke-width="3" stroke-dasharray="6 4" />')


def paperclip(x: float, y: float, color: str = MUTED) -> str:
    return (f'<path d="M{x + 13} {y + 5} l-8 8 a4 4 0 0 0 6 6 l9 -9 a6 6 0 0 0 -9 -9 l-9 9 '
            f'a8 8 0 0 0 12 12 l7 -7" fill="none" stroke="{color}" stroke-width="2.2" '
            f'stroke-linecap="round" />')


def pencil(x: float, y: float, color: str = "#fff") -> str:
    return (f'<path d="M{x} {y + 20} l3 -9 l13 -13 l6 6 l-13 13 z M{x + 13} {y + 1} l6 6" fill="none" '
            f'stroke="{color}" stroke-width="2.2" stroke-linejoin="round" />')


def pin(x: float, y: float, color: str = ACCENT) -> str:
    return (f'<path d="M{x} {y} c-9 0 -14 7 -14 13 c0 9 14 23 14 23 c0 0 14 -14 14 -23 c0 -6 -5 -13 -14 -13 z" '
            f'fill="{color}" /><circle cx="{x}" cy="{y + 13}" r="5" fill="#fff" />')


def input_bar(x: float, y: float, w: float, placeholder: str, clip_ring: bool = False) -> str:
    out = [f'<rect x="{x}" y="{y}" width="{w}" height="44" fill="#fff" />',
           paperclip(x + 12, y + 10),
           f'<rect x="{x + 46}" y="{y + 8}" width="{w - 96}" height="28" rx="14" fill="#f1f3f4" />',
           text(x + 58, y + 27, placeholder, 12, MUTED),
           f'<circle cx="{x + w - 25}" cy="{y + 22}" r="14" fill="{TG}" />',
           f'<path d="M{x + w - 31} {y + 22} l12 -6 l-4 6 l4 6 z" fill="#fff" />']
    if clip_ring:
        out.append(f'<circle cx="{x + 24}" cy="{y + 22}" r="19" fill="none" stroke="{ACCENT}" stroke-width="3" />')
    return "\n".join(out)


def attach_sheet(x: float, y: float, w: float, h: float, words: dict, active: str) -> str:
    """Il pannello della graffetta: anteprime in alto, schede in basso."""
    out = [f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="18" fill="#fff" />',
           f'<rect x="{x + w / 2 - 20}" y="{y + 8}" width="40" height="4" rx="2" fill="#ccd" />']
    tabs = [("gallery", "#3390ec"), ("file", "#4fae4e"), ("location", "#e5a03a")]
    tab_w = w / 3
    for i, (key, color) in enumerate(tabs):
        cx = x + tab_w * i + tab_w / 2
        cy = y + h - 46
        out.append(f'<circle cx="{cx}" cy="{cy}" r="18" fill="{color}" />')
        out.append(text(cx, cy + 36, words[key], 12, INK if key == active else MUTED,
                        "bold" if key == active else "normal", "middle"))
        if key == active:
            out.append(f'<circle cx="{cx}" cy="{cy}" r="25" fill="none" stroke="{ACCENT}" stroke-width="3" />')
    return "\n".join(out)


def wall(x: float, y: float, w: float, h: float, rows: int = 6, cols: int = 4, stroke: str = "#7a3b2e") -> str:
    """Un paramento di mattoni, a corsi sfalsati."""
    out = [f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="#c96f4a" />']
    rh = h / rows
    bw = w / cols
    for r in range(rows + 1):
        out.append(f'<line x1="{x}" y1="{y + r * rh:.1f}" x2="{x + w}" y2="{y + r * rh:.1f}" stroke="{stroke}" stroke-width="2" />')
    for r in range(rows):
        shift = bw / 2 if r % 2 else 0
        k = 0
        while (vx := x + shift + k * bw) <= x + w:
            if vx > x:
                out.append(f'<line x1="{vx:.1f}" y1="{y + r * rh:.1f}" x2="{vx:.1f}" y2="{y + (r + 1) * rh:.1f}" '
                           f'stroke="{stroke}" stroke-width="2" />')
            k += 1
    return "\n".join(out)


def svg(w: int, h: int, body: str) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">\n'
            f'<rect width="{w}" height="{h}" fill="#fff" />\n{body}\n</svg>\n')


# ------------------------------------------------------------- figure --


def fig_register(t: dict) -> str:
    x, y, w, h = 20, 20, 340, 600
    body, yy = [], y + 80
    for lines, user in ((t["q1"], False), (t["a1"], True), (t["q2"], False), (t["a2"], True),
                        (t["q3"], False), (t["a3"], True), (t["q4"], False), (t["a4"], True)):
        part, yy = bubble(x + 20, yy, lines, user, right=x + w - 20)
        body.append(part)
    body.append(input_bar(x + 8, y + h - 60, w - 16, t["message"]))
    return svg(380, 640, phone(x, y, w, h, "\n".join(body), t["online"], t["bot"]))


def fig_file(t: dict) -> str:
    w, h = 300, 560
    left = phone(20, 20, w, h, input_bar(28, 20 + h - 60, w - 16, t["message"], clip_ring=True)
                 + badge(70, 20 + h - 66, 1), t["online"], t["bot"])
    x2 = 360
    sheet = attach_sheet(x2 + 8, 200, w - 16, 372, t, "file")
    rows = [(t["from_gallery"], True), (t["browse"], False)]
    items = []
    for i, (label, hot) in enumerate(rows):
        yy = 240 + i * 56
        items.append(f'<rect x="{x2 + 24}" y="{yy}" width="{w - 48}" height="44" rx="8" fill="{"#eef6ee" if hot else "#f5f6f7"}" />')
        items.append(f'<rect x="{x2 + 34}" y="{yy + 10}" width="24" height="24" rx="4" fill="{"#4fae4e" if hot else "#aab"}" />')
        items.append(text(x2 + 68, yy + 27, label, 13, INK, "bold" if hot else "normal"))
        if hot:
            items.append(ring(x2 + 20, yy - 4, w - 40, 52))
            items.append(badge(x2 + w - 26, yy - 2, 3))
    right = phone(x2, 20, w, h, sheet + "\n".join(items) + badge(x2 + w / 2 + 28, 20 + h - 100, 2),
                  t["online"], t["bot"])
    steps = t["steps"]["file"]
    return svg(680, 650, left + right + text(170, 625, steps[0], 15, INK, "bold", "middle")
               + text(510, 625, steps[1], 15, INK, "bold", "middle"))


def fig_caption(t: dict) -> str:
    x, y, w, h = 20, 20, 340, 420
    right = x + w - 20
    bw = 250
    left = right - bw
    doc = [f'<rect x="{left}" y="{y + 90}" width="{bw}" height="92" rx="12" fill="{USER}" />',
           f'<circle cx="{left + 30}" cy="{y + 120}" r="18" fill="{TG}" />',
           f'<path d="M{left + 30} {y + 111} v14 m-6 -6 l6 6 l6 -6" stroke="#fff" stroke-width="2.4" fill="none" />',
           text(left + 58, y + 116, t["doc_name"], 13, INK, "bold"),
           text(left + 58, y + 134, t["doc_size"], 12, MUTED),
           text(left + 14, y + 168, t["doc_caption"], 13),
           ring(left + 4, y + 150, bw - 8, 28)]
    reply, _ = bubble(x + 20, y + 200, t["received"], False)
    body = "\n".join(doc) + reply + input_bar(x + 8, y + h - 60, w - 16, t["message"])
    return svg(380, 460, phone(x, y, w, h, body, t["online"], t["bot"]))


def fig_location(t: dict) -> str:
    w, h = 300, 560
    x = 20
    sheet = attach_sheet(x + 8, 160, w - 16, 412, t, "location")
    grid = "".join(f'<line x1="{x + 24}" y1="{190 + k * 30}" x2="{x + w - 24}" y2="{190 + k * 30}" stroke="#d7dccf" />'
                   for k in range(7))
    grid += "".join(f'<line x1="{x + 24 + k * 42}" y1="184" x2="{x + 24 + k * 42}" y2="380" stroke="#d7dccf" />'
                    for k in range(7))
    body = (sheet + f'<rect x="{x + 24}" y="184" width="{w - 48}" height="196" rx="8" fill="#eef2e6" />' + grid
            + pin(x + w / 2, 250)
            + f'<rect x="{x + 24}" y="392" width="{w - 48}" height="44" rx="8" fill="#fdf3e3" />'
            + text(x + w / 2, 419, t["send_location"], 13, INK, "bold", "middle")
            + ring(x + 20, 388, w - 40, 52))
    left = phone(x, 20, w, h, body, t["online"], t["bot"])
    x2 = 360
    typed, _ = bubble(0, 120, t["address"], True, right=x2 + w - 20)
    right = phone(x2, 20, w, h, typed + input_bar(x2 + 8, 20 + h - 60, w - 16, t["message"]),
                  t["online"], t["bot"])
    steps = t["steps"]["location"]
    return svg(680, 650, left + right + text(170, 625, steps[0], 15, INK, "bold", "middle")
               + text(510, 625, steps[1], 15, INK, "bold", "middle"))


def fig_measure(t: dict) -> str:
    x, y, w, h = 20, 20, 340, 600
    photo = wall(x + 8, y + 70, w - 16, 380, rows=9, cols=4)
    # Il segno giallo sul secondo mattone del quinto corso (corso pari: non sfalsato).
    brick_w, brick_h = (w - 16) / 4, 380 / 9
    rect = (f'<rect x="{x + 8 + brick_w + 3:.0f}" y="{y + 70 + brick_h * 4 + 3:.0f}" width="{brick_w - 6:.0f}" '
            f'height="{brick_h - 6:.0f}" fill="none" stroke="{YELLOW}" stroke-width="4" />')
    tools = (f'<rect x="{x + 8}" y="{y + 450}" width="{w - 16}" height="56" fill="#222" />'
             + f'<circle cx="{x + w / 2}" cy="{y + 478}" r="22" fill="#444" />'
             + pencil(x + w / 2 - 11, y + 466)
             + f'<circle cx="{x + w / 2}" cy="{y + 478}" r="27" fill="none" stroke="{YELLOW}" stroke-width="3" />'
             + badge(x + w / 2 + 34, y + 456, 1))
    caption = (f'<rect x="{x + 8}" y="{y + 506}" width="{w - 16}" height="86" fill="#222" />'
               + f'<rect x="{x + 20}" y="{y + 522}" width="{w - 90}" height="34" rx="17" fill="#3a3a3a" />'
               + text(x + 36, y + 545, t["measure_caption"], 14, "#fff", "bold")
               + f'<circle cx="{x + w - 40}" cy="{y + 539}" r="17" fill="{TG}" />'
               + f'<path d="M{x + w - 47} {y + 539} l14 -7 l-5 7 l5 7 z" fill="#fff" />'
               + badge(x + w - 90, y + 518, 2))
    frame = (f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="28" fill="#111" />'
             f'<rect x="{x + 8}" y="{y + 8}" width="{w - 16}" height="{h - 16}" rx="22" fill="#222" />')
    steps = t["steps"]["measure"]
    return svg(380, 690, frame + photo + rect + tools + caption
               + text(190, 650, f"1 · {steps[0]}", 14, INK, "bold", "middle")
               + text(190, 674, f"2 · {steps[1]}", 14, INK, "bold", "middle"))


def fig_views(t: dict) -> str:
    out = []
    for i, label in enumerate(t["views"]):
        x = 20 + i * 170
        out.append(f'<rect x="{x}" y="20" width="150" height="150" rx="10" fill="#f5f1ec" />')
        if i == 0:  # fronte
            out.append(wall(x + 25, 45, 100, 100, rows=6, cols=3))
        elif i == 1:  # spessore: sezione con due paramenti e nucleo
            out.append(f'<rect x="{x + 40}" y="40" width="70" height="110" fill="#b9a58c" />')
            out.append(wall(x + 40, 40, 22, 110, rows=7, cols=1))
            out.append(wall(x + 88, 40, 22, 110, rows=7, cols=1))
            out.append(f'<path d="M{x + 30} 158 h90 M{x + 30} 153 v10 M{x + 120} 153 v10" stroke="{INK}" stroke-width="2" />')
        elif i == 2:  # isometrica
            out.append(f'<path d="M{x + 30} 70 l60 -25 l40 20 l-60 25 z" fill="#b9a58c" />')
            out.append(f'<path d="M{x + 30} 70 l40 20 v65 l-40 -20 z" fill="#a85a3c" />')
            out.append(f'<path d="M{x + 70} 90 l60 -25 v65 l-60 25 z" fill="#c96f4a" />')
            for k in range(1, 5):
                out.append(f'<path d="M{x + 30} {70 + k * 13} l40 20 l60 -25" fill="none" stroke="#7a3b2e" stroke-width="1.5" />')
        else:  # elemento
            out.append(f'<path d="M{x + 25} 90 l70 -20 l30 15 l-70 20 z" fill="#e08b63" />')
            out.append(f'<path d="M{x + 25} 90 l30 15 v30 l-30 -15 z" fill="#a85a3c" />')
            out.append(f'<path d="M{x + 55} 105 l70 -20 v30 l-70 20 z" fill="#c96f4a" />')
        out.append(text(x + 75, 196, label, 15, INK, "bold", "middle"))
    return svg(700, 215, "\n".join(out))


FIGURES = {"register": fig_register, "file": fig_file, "caption": fig_caption,
           "location": fig_location, "measure": fig_measure, "views": fig_views}

# --------------------------------------------------------------- pagina --

STYLE = """
:root { color-scheme: light; }
* { box-sizing: border-box; }
body { margin: 0; font: 17px/1.55 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; color: #1f2933; background: #faf8f5; }
header { background: #8b1e1e; color: #fff; padding: 22px 20px 26px; }
header .wrap { display: flex; flex-direction: column; gap: 6px; }
header a { color: #fff; }
.top { display: flex; justify-content: space-between; gap: 12px; font-size: 14px; }
h1 { margin: 6px 0 0; font-size: 1.7rem; line-height: 1.2; }
.lead { margin: 0; opacity: .92; }
.wrap { max-width: 760px; margin: 0 auto; }
main { padding: 8px 20px 40px; }
nav.toc { margin: 18px 0 8px; display: flex; flex-wrap: wrap; gap: 6px; }
nav.toc a { font-size: 14px; padding: 4px 10px; border: 1px solid #d9d2c8; border-radius: 999px; color: #8b1e1e; text-decoration: none; background: #fff; }
section { margin: 26px 0; padding: 18px; background: #fff; border: 1px solid #e6e0d8; border-radius: 10px; scroll-margin-top: 12px; }
h2 { margin: 0 0 10px; font-size: 1.25rem; }
p { margin: 0 0 10px; }
figure { margin: 14px 0 0; text-align: center; }
figure img { max-width: 100%; height: auto; }
.cta { display: inline-block; margin-top: 10px; padding: 10px 18px; border-radius: 8px; background: #3390ec; color: #fff; font-weight: 600; text-decoration: none; }
footer { text-align: center; font-size: 14px; color: #6b7785; padding-bottom: 30px; }
footer a { color: #8b1e1e; }
"""


def page(lang: str) -> str:
    t = T[lang]
    other_label, other_href = t["other"]
    toc = "".join(f'<a href="#{sid}">{esc(title.split(". ", 1)[-1])}</a>' for sid, title, _, _ in t["sections"])
    sections = []
    for sid, title, paragraphs, figure in t["sections"]:
        body = "".join(f"<p>{p.format(bot=BOT_LINK)}</p>" for p in paragraphs)
        if sid == "start":
            body += f'<a class="cta" href="{BOT_LINK}">{esc(t["open_bot"])}</a>'
        if figure:
            body += (f'<figure><img src="../guida/img/{lang}-{figure}.svg" alt="{esc(title)}" '
                     f'loading="lazy"></figure>')
        sections.append(f'<section id="{sid}"><h2>{esc(title)}</h2>{body}</section>')
    return f"""<!doctype html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>{esc(t["title"])}</title>
<link rel="icon" href="../favicon.svg">
<style>{STYLE}</style>
</head>
<body>
<!-- Generata da tools/make_guide.py: modificare lo script, non questo file. -->
<header><div class="wrap">
  <div class="top"><span>The Masonry Archive</span><a href="{other_href}">{esc(other_label)}</a></div>
  <h1>{esc(t["title"])}</h1>
  <p class="lead">{esc(t["lead"])}</p>
</div></header>
<main class="wrap">
<nav class="toc">{toc}</nav>
{"".join(sections)}
</main>
<footer><a href="../">{esc(t["site"])}</a></footer>
</body>
</html>
"""


def to_png(source: Path, target: Path) -> None:
    """PNG a risoluzione doppia per Telegram.

    Firefox (headless, con un profilo suo) disegna l'SVG come il sito; il
    renderer interno di ImageMagick sbaglia i caratteri e salta i tratti, ed e'
    solo il ripiego. Il profilo sta sotto ~/snap perche' il Firefox snap non
    vede le cartelle nascoste della home.
    """
    w, h = (int(v) for v in re.search(r'width="(\d+)" height="(\d+)"', source.read_text()).groups())
    firefox = shutil.which("firefox")
    if firefox:
        profile = Path.home() / "snap" / "firefox" / "common" / "masonry-guide"
        profile.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=profile) as tmp:
            # Il doppio della misura: l'SVG si ridisegna nitido, non si ingrandisce un PNG.
            frame = Path(tmp) / "frame.html"
            shutil.copy(source, Path(tmp) / "figure.svg")
            frame.write_text(f'<body style="margin:0"><img src="figure.svg" width="{2 * w}" height="{2 * h}"></body>')
            shot = Path(tmp) / "shot.png"
            subprocess.run([firefox, "--headless", "--no-remote", "--profile", str(profile), "--screenshot",
                            str(shot), f"--window-size={2 * w},{2 * h}", frame.as_uri()],
                           capture_output=True, timeout=120)
            if shot.exists():
                subprocess.run(["magick", str(shot), "-strip", str(target)], check=True)
                return
    subprocess.run(["magick", "-density", "144", str(source), "-strip", str(target)], check=True)


def main() -> int:
    IMG.mkdir(parents=True, exist_ok=True)
    BOT.mkdir(parents=True, exist_ok=True)
    for lang in T:
        PAGES[lang].mkdir(parents=True, exist_ok=True)
        (PAGES[lang] / "index.html").write_text(page(lang), encoding="utf-8")
        for name, draw in FIGURES.items():
            target = IMG / f"{lang}-{name}.svg"
            target.write_text(draw(T[lang]), encoding="utf-8")
            if name in BOT_FIGURES:
                to_png(target, BOT / f"{lang}-{name}.png")
    print(f"guida: {PAGES['it'].relative_to(ROOT)}/, {PAGES['en'].relative_to(ROOT)}/, "
          f"{len(FIGURES) * len(T)} figure, {len(BOT_FIGURES) * len(T)} PNG per il bot")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
