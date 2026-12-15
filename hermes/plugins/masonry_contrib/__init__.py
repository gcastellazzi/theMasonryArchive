"""The Masonry Archive — strumenti del bot dei contributori.

Il bot dei contributori parla con persone esterne, quindi questi sono gli
**unici** strumenti che ha: niente terminale, niente file, niente web. Ogni
controllo che conta sta qui nel codice, non nelle istruzioni al modello:

- l'identita' del contributore viene dal contesto della sessione del gateway
  (l'ID Telegram del mittente), mai da un argomento che il modello possa
  scegliere;
- il file da inviare deve stare nella cache di Hermes in cui il gateway salva
  gli allegati ricevuti: un percorso qualsiasi viene rifiutato;
- tipo, dimensione, duplicati e posizione si verificano in
  `tools/intake_queue.py`, lo stesso modulo che usa l'amministratore.

Il plugin vive nel repository (`hermes/plugins/masonry_contrib/`) e viene
collegato al profilo con un link simbolico da `hermes/install.sh`: il percorso
reale serve a ritrovare la radice del repository.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(os.environ.get("MASONRY_REPO") or Path(__file__).resolve().parents[3])
sys.path.insert(0, str(REPO / "tools"))

import intake_queue as queue  # noqa: E402

ADMIN_PROFILE = os.environ.get("MASONRY_ADMIN_PROFILE", "masonry-admin")


def _reply(**payload) -> str:
    return json.dumps(payload, ensure_ascii=False)


def _fail(code: str, message: str) -> str:
    return _reply(success=False, error=code, message=message)


def _sender() -> tuple[str, str] | None:
    """(ID Telegram, username) del mittente del messaggio in corso."""
    from gateway.session_context import get_session_env

    if get_session_env("HERMES_SESSION_PLATFORM") != "telegram":
        return None
    user_id = get_session_env("HERMES_SESSION_USER_ID")
    if not user_id or not user_id.lstrip("-").isdigit():
        return None
    return user_id, get_session_env("HERMES_SESSION_USER_NAME")


def _private_chat() -> bool:
    # I dati personali si scambiano solo in chat privata con il bot.
    from gateway.session_context import get_session_env

    return get_session_env("HERMES_SESSION_CHAT_TYPE") not in ("group", "forum", "channel")


def _attachment(file_path: str) -> Path | None:
    """Il percorso, solo se e' un allegato ricevuto dal gateway di questo profilo."""
    from hermes_constants import get_hermes_home

    home = get_hermes_home().resolve()
    roots = [home / "cache", *(home / name for name in ("image_cache", "document_cache"))]
    try:
        path = Path(file_path).expanduser().resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    if not path.is_file():
        return None
    return path if any(path.is_relative_to(root.resolve()) for root in roots) else None


def _guarded(handler):
    """Ogni strumento richiede un mittente Telegram in chat privata."""

    def wrapper(args, **kwargs):
        del kwargs
        sender = _sender()
        if sender is None:
            return _fail("no_sender", "Questo strumento funziona solo dal bot Telegram dei contributori.")
        if not _private_chat():
            return _fail("not_private", "Per caricare foto o dati personali scrivimi in chat privata.")
        try:
            return handler(args or {}, *sender)
        except queue.IntakeError as error:
            return _fail(error.code, error.message)

    return wrapper


# --------------------------------------------------------------------------
# Strumenti


def register_contributor(args, user_id, username):
    contributor = queue.register_contributor(
        user_id,
        username,
        {
            "firstName": args.get("first_name"),
            "lastName": args.get("last_name"),
            "affiliation": args.get("affiliation"),
            "role": args.get("role"),
            "orcid": args.get("orcid"),
            "lab": args.get("lab"),
            "email": args.get("email"),
            "language": args.get("language"),
            "acceptTerms": args.get("accept_terms") is True,
        },
    )
    return _reply(success=True, profile=queue.public_profile(contributor))


def profile(args, user_id, username):
    del args, username
    contributor = queue.get_contributor(user_id)
    language = queue.get_language(user_id) or None
    if not contributor:
        return _reply(success=True, registered=False, language=language, roles=list(queue.ROLES))
    mine = queue.submissions_for(user_id)
    counts = {status: sum(1 for s in mine if s["status"] == status) for status in queue.STATUSES}
    return _reply(success=True, registered=True, language=language, profile=queue.public_profile(contributor), submissions=counts)


def submit_photo(args, user_id, username):
    del username
    source = _attachment(str(args.get("file_path") or ""))
    if source is None:
        return _fail(
            "no_attachment",
            "Non trovo la foto ricevuta. Chiedi di inviarla di nuovo, come file, in questa chat.",
        )
    lat, lng = args.get("latitude"), args.get("longitude")
    try:
        lat = float(lat) if lat not in (None, "") else None
        lng = float(lng) if lng not in (None, "") else None
    except (TypeError, ValueError):
        return _fail("bad_position", "Le coordinate devono essere numeri decimali.")
    entry = queue.submit(
        user_id,
        source,
        original_name=source.name.split("_", 2)[-1],
        notes=str(args.get("notes") or ""),
        lat=lat,
        lng=lng,
        location_hint=str(args.get("location_hint") or ""),
    )
    return _reply(
        success=True,
        submission={
            "id": entry["id"],
            "status": entry["status"],
            "position": entry["positionSource"] or "location hint only",
            "capturedAt": entry["capturedAt"],
            "camera": entry["camera"],
        },
        message="Foto ricevuta: e' in attesa di moderazione. Riceverai un messaggio quando verra' esaminata.",
    )


def set_language(args, user_id, username):
    del username
    return _reply(success=True, language=queue.set_language(user_id, str(args.get("language") or "")))


def add_comment(args, user_id, username):
    del username
    entry = queue.add_comment(user_id, str(args.get("submission_id") or ""), str(args.get("comment") or ""))
    return _reply(success=True, submission={"id": entry["id"], "file": entry["originalName"], "notes": entry["notes"]})


def request_change(args, user_id, username):
    del username
    change = queue.request_change(user_id, str(args.get("photo") or ""), str(args.get("request") or ""))
    return _reply(success=True, request=change["id"],
                  message="Richiesta inviata all'amministratore: ti risponderà qui.")


def my_submissions(args, user_id, username):
    del args, username
    rows = [
        {
            "id": s["id"],
            "file": s["originalName"],
            "sent": s["createdAt"][:10],
            "status": s["status"],
            "note": s.get("reviewNote") or None,
            "record": s.get("recordId"),
            "link": queue.record_url(s["recordId"]) if s.get("notifiedStatus") == "published" else None,
        }
        for s in queue.submissions_for(user_id)
    ]
    return _reply(success=True, submissions=rows[-30:], total=len(rows))


def delete_my_data(args, user_id, username):
    del username
    if args.get("confirm") is not True:
        return _fail("not_confirmed", "Chiedi una conferma esplicita prima di cancellare i dati.")
    return _reply(success=True, **queue.delete_contributor(user_id))


# --------------------------------------------------------------------------
# Schemi visti dal modello

_STRING = {"type": "string"}

TOOLS = [
    (
        "masonry_register",
        register_contributor,
        "Register or update the sender as a contributor to The Masonry Archive. Ask the user for every "
        "required field first; set accept_terms to true only after the user has explicitly agreed to "
        "license their photos under CC BY 4.0 and to the privacy notice.",
        {
            "first_name": _STRING,
            "last_name": _STRING,
            "affiliation": {"type": "string", "description": "University, company or institution"},
            "role": {"type": "string", "enum": list(queue.ROLES)},
            "accept_terms": {"type": "boolean"},
            "orcid": {"type": "string", "description": "Optional ORCID iD"},
            "lab": {"type": "string", "description": "Optional laboratory or research group"},
            "email": {"type": "string", "description": "Optional contact email"},
            "language": {"type": "string", "enum": list(queue.LANGUAGES), "description": "Language for messages"},
        },
        ["first_name", "last_name", "affiliation", "role", "accept_terms"],
    ),
    (
        "masonry_profile",
        profile,
        "Return whether the sender is registered, their profile, and how many of their photos are in "
        "each review status. Call this at the start of a conversation.",
        {},
        [],
    ),
    (
        "masonry_submit_photo",
        submit_photo,
        "Submit a photo the user just sent to the moderation queue. file_path is the path shown in the "
        "'[Image attached at: ...]' or 'saved at: ...' note of the user's message. If the result is "
        "missing_position, ask the user where the photo was taken and call again with location_hint "
        "or latitude/longitude.",
        {
            "file_path": _STRING,
            "notes": {"type": "string", "description": "What the photo shows, in the user's words"},
            "location_hint": {"type": "string", "description": "Place name given by the user"},
            "latitude": {"type": "number"},
            "longitude": {"type": "number"},
        },
        ["file_path"],
    ),
    (
        "masonry_set_language",
        set_language,
        "Set the language (it or en) used for the user's messages and review notifications.",
        {"language": {"type": "string", "enum": list(queue.LANGUAGES)}},
        ["language"],
    ),
    (
        "masonry_add_comment",
        add_comment,
        "Add the user's comment to a photo they already sent and that is still under review: why they "
        "sent it, what it shows (e.g. 'evident decay of the mortar joints'). Without submission_id the "
        "comment goes to their most recent photo.",
        {
            "submission_id": {"type": "string", "description": "Id returned by masonry_submit_photo; optional"},
            "comment": _STRING,
        },
        ["comment"],
    ),
    (
        "masonry_my_submissions",
        my_submissions,
        "List the sender's own submitted photos with their review status.",
        {},
        [],
    ),
    (
        "masonry_request_change",
        request_change,
        "Forward to the administrator the user's request to correct one of their photos (description, "
        "location, title, removal…). photo is the id or record from masonry_my_submissions; if the user "
        "has only one photo it can be omitted.",
        {"photo": _STRING, "request": {"type": "string", "description": "What the user wants changed, in their words"}},
        ["request"],
    ),
    (
        "masonry_delete_my_data",
        delete_my_data,
        "Delete the sender's profile and all their photos not yet published. Only call with "
        "confirm=true after the user has explicitly confirmed.",
        {"confirm": {"type": "boolean"}},
        ["confirm"],
    ),
]


# --------------------------------------------------------------------------
# Portiere: il codice d'invito
#
# Il bot e' aperto a tutti su Telegram (TELEGRAM_ALLOW_ALL_USERS nel profilo),
# quindi niente codici di abbinamento da girare all'amministratore. Chi non e'
# ancora registrato deve pero' scrivere il codice d'invito: fino ad allora
# riceve una risposta fissa e il modello non viene chiamato, cosi' uno
# sconosciuto non tiene occupata la CPU. L'hook gira solo per questo profilo.

# Guida illustrata (tools/make_guide.py): due pagine del sito non collegate dal menu,
# e le figure essenziali in PNG, che il bot manda a registrazione completata.
GUIDE = {"it": f"{queue.SITE}guida/", "en": f"{queue.SITE}guide/"}
GUIDE_IMAGES = Path(__file__).resolve().parent / "guide"


def _guide_media(language: str) -> str:
    """Righe MEDIA: con le figure della guida che esistono (file, didascalia)."""
    files = [GUIDE_IMAGES / f"{language}-{name}.png" for name in ("file", "caption")]
    return "".join(f"\nMEDIA:{path}" for path in files if path.exists())


WELCOME_LOCKED = (
    "🧱 The Masonry Archive\n\n"
    "🇮🇹 Benvenuto! Raccogliamo foto di murature storiche per un archivio di ricerca aperto.\n"
    "• Hai un codice d'invito? Scrivilo qui.\n"
    "• Non ce l'hai? Presentati in UN messaggio: nome e cognome, ruolo, università o azienda, "
    "e perche' vuoi contribuire. L'amministratore ti rispondera' qui.\n"
    f"📖 Guida illustrata: {GUIDE['it']}\n\n"
    "🇬🇧 Welcome! We collect photos of historic masonry for an open research archive.\n"
    "• Have an invitation code? Type it here.\n"
    "• No code? Introduce yourself in ONE message: full name, role, university or company, "
    "and why you'd like to contribute. The administrator will reply here.\n"
    f"📖 Illustrated guide: {GUIDE['en']}"
)
CHOOSE_LANGUAGE = (
    "🧱 Welcome to The Masonry Archive! · Benvenuto in The Masonry Archive!\n\n"
    "Which language would you like? Type EN or IT.\n"
    "In che lingua preferisci i messaggi? Scrivi EN o IT."
)
REQUEST_SENT = (
    "📨 Request sent to the administrator: you'll get the answer here.\n"
    "📨 Richiesta inviata all'amministratore: riceverai qui la risposta."
)
REQUEST_PENDING = (
    "⏳ Your request is already with the administrator: please wait for the answer.\n"
    "⏳ La tua richiesta e' gia' all'esame dell'amministratore: attendi la risposta."
)
# Un messaggio piu' corto non e' una presentazione ("ciao", "?"): si ripete il benvenuto.
MIN_REQUEST_LENGTH = 20


# --------------------------------------------------------------------------
# Registrazione guidata
#
# Una serie fissa di domande non ha bisogno del modello: il portiere le pone e
# raccoglie le risposte con testi fissi, all'istante. Il modello entra in gioco
# solo da registrati, per le foto e le domande libere. ORCID, laboratorio ed
# email restano facoltativi: si aggiungono dopo, chiedendolo al bot.

# Tre domande e il riepilogo da confermare, che porta anche licenza e privacy.
# "v" distingue le registrazioni a meta' del flusso precedente (5 domande), che ripartono.
STEPS = ("fullName", "role", "affiliation", "terms")
FLOW_VERSION = 2
ROLE_WORDS = {
    "Student": {"1", "student", "studente", "studentessa"},
    "PhD candidate": {"2", "phd", "phd candidate", "dottorando", "dottoranda", "dottorato"},
    "Researcher": {"3", "researcher", "ricercatore", "ricercatrice", "docente", "professore", "professoressa"},
    "Professional": {"4", "professional", "professionista", "ingegnere", "architetto", "tecnico"},
}
YES = {"si", "sì", "yes", "y", "s", "ok", "okay", "accetto", "accetta", "i agree", "agree", "va bene", "certo", "d'accordo"}
NO = {"no", "n", "non accetto", "rifiuto", "decline"}
EDIT = {"correggi", "modifica", "cambia", "rifai", "edit", "change", "correct", "fix", "redo"}
ROLE_NAMES = {
    "it": {"Student": "Studente", "PhD candidate": "Dottorando", "Researcher": "Ricercatore",
           "Professional": "Professionista"},
    "en": {role: role for role in ("Student", "PhD candidate", "Researcher", "Professional")},
}
# Particelle che aprono un cognome composto: "Giovanni De Maria", "Anna van der Berg".
SURNAME_PARTICLES = {"de", "di", "da", "del", "della", "dei", "degli", "delle", "dal", "dalla", "lo", "la",
                     "le", "van", "von", "der", "den", "du", "dos", "das", "do", "mac", "mc", "st", "st.",
                     "san", "santa", "d'", "y", "al", "el", "ben", "bin", "ter", "ten"}


def split_name(full: str) -> tuple[str, str]:
    """Nome e cognome da «Nome Cognome»; il cognome comincia alla prima particella, se c'e',
    altrimenti e' l'ultima parola («Maria Grazia Rossi» → Maria Grazia / Rossi)."""
    words = full.split()
    if len(words) < 2:
        return full.strip(), ""
    for i in range(1, len(words) - 1):
        if words[i].lower() in SURNAME_PARTICLES or words[i].lower().startswith(("d'", "o'")):
            return " ".join(words[:i]), " ".join(words[i:])
    return " ".join(words[:-1]), words[-1]

REGISTRATION = {
    "it": {
        "intro": "Perfetto, ti scrivo in italiano. Tre domande e sei registrato.",
        "fullName": "1/3 · Nome e cognome? (es. Mario Rossi)",
        "role": "2/3 · Ruolo? Rispondi con il numero:\n1 Studente · 2 Dottorando · 3 Ricercatore · 4 Professionista",
        "affiliation": "3/3 · Università o azienda? (es. Università di Bologna)",
        "terms": (
            "Riepilogo\n"
            "👤 Nome: {first} · Cognome: {last}\n"
            "🎓 Ruolo: {role}\n"
            "🏛 Università o azienda: {affiliation}\n\n"
            "Inviando foto confermi di averle scattate tu e le concedi con licenza Creative Commons "
            "Attribution 4.0 (CC BY 4.0): chiunque puo' riusarle citandoti. Conserviamo nome, ruolo, "
            "affiliazione e il tuo ID Telegram solo per attribuirti le foto e avvisarti dell'esito; le foto non "
            "accettate vengono eliminate e puoi chiedere in ogni momento di cancellare i tuoi dati.\n\n"
            "Dati giusti e accetti? Rispondi si. Per correggerli scrivi correggi."
        ),
        "fullNameShort": "Scrivi nome e cognome insieme, in un solo messaggio. ",
        "invalid": "Non ho capito. ",
        "restart": "Ok, ricominciamo.",
        "declined": "Senza il consenso non posso registrarti. Se cambi idea scrivi si, per correggere i dati scrivi correggi.",
        "photoFirst": "Prima completiamo la registrazione, poi potrai inviare le foto. ",
        "done": (
            "✅ Registrazione completata, {name}! Ora puoi inviare le foto.\n\n"
            "📎 Inviale come FILE (graffetta → File → la foto): cosi' conservano posizione GPS e data.\n"
            "✍️ Nella didascalia scrivi perche' la invii (es. «degrado dei giunti di malta»).\n"
            "📖 Guida illustrata: {guide}\n\n"
            "ORCID, laboratorio o email si possono aggiungere quando vuoi: chiedimelo."
        ),
    },
    "en": {
        "intro": "Great, I'll write to you in English. Three questions and you're registered.",
        "fullName": "1/3 · Full name? (e.g. Jane Smith)",
        "role": "2/3 · Role? Reply with the number:\n1 Student · 2 PhD candidate · 3 Researcher · 4 Professional",
        "affiliation": "3/3 · University or company? (e.g. University of Bologna)",
        "terms": (
            "Summary\n"
            "👤 First name: {first} · Last name: {last}\n"
            "🎓 Role: {role}\n"
            "🏛 University or company: {affiliation}\n\n"
            "By sending photos you confirm that you took them and you license them under Creative Commons "
            "Attribution 4.0 (CC BY 4.0): anyone may reuse them, crediting you. We keep your name, role, "
            "affiliation and Telegram ID only to credit your photos and tell you the outcome; photos that aren't "
            "accepted are deleted, and you can ask to delete your data at any time.\n\n"
            "All correct and do you agree? Reply yes. To change something, type edit."
        ),
        "fullNameShort": "Please type your first and last name together, in one message. ",
        "invalid": "Sorry, I didn't get that. ",
        "restart": "OK, let's start again.",
        "declined": "I can't register you without your consent. If you change your mind type yes; to change your details type edit.",
        "photoFirst": "Let's finish the registration first, then you can send photos. ",
        "done": (
            "✅ You're registered, {name}! You can send photos now.\n\n"
            "📎 Send them as FILES (paperclip → File → the photo): this keeps their GPS position and date.\n"
            "✍️ Use the caption to say why you're sending it (e.g. \"decay of the mortar joints\").\n"
            "📖 Illustrated guide: {guide}\n\n"
            "You can add ORCID, lab or email whenever you like: just ask me."
        ),
    },
}


def _start_registration(user_id: str, language: str, prefix: str = "") -> dict:
    queue.set_registration(user_id, {"v": FLOW_VERSION, "step": 0, "data": {}})
    words = REGISTRATION[language]
    return {"action": "handled", "reply": (prefix or words["intro"]) + "\n\n" + _question(language, 0)}


def _question(language: str, step: int, data: dict | None = None) -> str:
    words = REGISTRATION[language]
    if STEPS[step] == "terms":
        data = data or {}
        return words["terms"].format(first=data.get("firstName", ""), last=data.get("lastName", ""),
                                     role=ROLE_NAMES[language].get(data.get("role", ""), ""),
                                     affiliation=data.get("affiliation", ""))
    return words[STEPS[step]]


def _registration_step(user_id: str, username: str, language: str, text: str):
    words = REGISTRATION[language]
    state = queue.get_registration(user_id)
    if state is None or state.get("v") != FLOW_VERSION:
        # Mai iniziata (ammesso prima di questo flusso) o lasciata a meta' con le vecchie
        # cinque domande: il messaggio non e' una risposta, si parte dalla prima domanda.
        return _start_registration(user_id, language)
    step, data = int(state.get("step", 0)), dict(state.get("data") or {})
    answer = " ".join(text.split())
    if not answer:  # una foto o un allegato senza testo
        return {"action": "handled", "reply": words["photoFirst"] + _question(language, step, data)}
    if answer.lower().strip(".!") in EDIT:
        return _start_registration(user_id, language, words["restart"])

    field = STEPS[step]
    if field == "fullName":
        first, last = split_name(answer)
        if not last or len(answer) > 120 or answer.startswith("/"):
            return {"action": "handled", "reply": words["fullNameShort"] + _question(language, step)}
        data.update(firstName=first, lastName=last)
    elif field == "affiliation":
        if len(answer) > 160 or answer.startswith("/"):
            return {"action": "handled", "reply": words["invalid"] + _question(language, step)}
        data["affiliation"] = answer
    elif field == "role":
        role = next((r for r, options in ROLE_WORDS.items() if answer.lower().strip(".") in options), "")
        if not role:
            return {"action": "handled", "reply": words["invalid"] + _question(language, step)}
        data["role"] = role
    else:  # terms: riepilogo e consenso
        reply = answer.lower().strip(".!")
        if reply in NO:
            return {"action": "handled", "reply": words["declined"]}
        if reply not in YES:
            return {"action": "handled", "reply": words["invalid"] + _question(language, step, data)}
        try:
            queue.register_contributor(user_id, username, {**data, "language": language, "acceptTerms": True})
        except queue.IntakeError as error:
            return {"action": "handled", "reply": error.message}
        queue.set_registration(user_id, None)
        done = words["done"].format(name=data.get("firstName", ""), guide=GUIDE[language])
        return {"action": "handled", "reply": done + "\n" + _guide_media(language)}

    queue.set_registration(user_id, {"v": FLOW_VERSION, "step": step + 1, "data": data})
    return {"action": "handled", "reply": _question(language, step + 1, data)}


# --------------------------------------------------------------------------
# Invio delle foto
#
# Il modello piccolo, senza ragionamento, tende a descrivere la foto invece di
# inviarla. Quindi la decisione non e' sua: `pre_llm_call` riceve il messaggio con
# il percorso dell'allegato ("[Image attached at: …]"), mette la foto in coda e
# prepara la risposta, che `transform_llm_output` sostituisce a quella del modello.
# Le domande successive (provenienza se manca il GPS, motivo dell'invio se manca
# la didascalia) le raccoglie il portiere, perche' le risposte sono solo testo.

PHOTO = {
    "it": {
        "received": "📥 Foto ricevuta, grazie!",
        "receivedMany": "📥 {n} foto ricevute, grazie!",
        "askPosition": (
            "La foto non contiene la posizione GPS: da dove viene?\n"
            "• Sei ancora sul posto? Manda la tua posizione: 📎 → Posizione.\n"
            "• E' una foto vecchia della galleria? Scrivi l'indirizzo o il luogo "
            "(es. «Spello, Porta Venere») oppure le coordinate (es. 44.4938, 11.3426)."
        ),
        "confirmPlace": "📍 Ho trovato: {name}\nE' giusto? Rispondi «si», oppure mandami la posizione o un indirizzo piu' preciso.",
        "placeNotFound": "Non trovo questo luogo sulla mappa: lo salvo cosi' e la posizione la sistemera' l'amministratore.",
        "answerThanks": "✅ Grazie, ho girato la tua risposta all'amministratore.",
        "askNote": (
            "Perche' l'hai scattata? Scrivi una breve nota, ad esempio «evidente stato di degrado» "
            "o «fessura sopra l'arco». (Se non vuoi aggiungerla, scrivi salta.)"
        ),
        "done": "✅ Grazie! La foto e' in moderazione: riceverai qui un messaggio con l'esito.",
        "tip": ("\n\n📎 Telegram l'ha ricevuta come foto compressa (1280 px, senza GPS ne' data). "
                "La prossima volta inviala come FILE: graffetta → File → scegli la foto. "
                f"Come fare: {GUIDE['it']}#file"),
        "metric": {
            "ask": ("📏 Vuoi aggiungere informazioni metriche alla foto? Servono per l'MQI: disegni una retta "
                    "o un rettangolo su un elemento di cui conosci la misura. (si/no)"),
            "draw": ("Bene. Questa e' la foto da misurare:\n"
                     "1. 📎 → Galleria e scegli la STESSA foto (questa volta va bene inviarla come foto);\n"
                     "2. prima di inviarla tocca ✏️ e traccia una retta, oppure un rettangolo, su un elemento "
                     "di cui conosci la misura (un mattone, un concio, un giunto). Non ritagliarla;\n"
                     "3. inviala. Se vuoi, scrivi la misura nella didascalia (es. «25 cm» o «25 x 6 cm»).\n\n"
                     "La misura vale per il piano del muro: scatta il piu' frontale possibile. "
                     f"Scrivi salta per lasciar perdere. Come fare: {GUIDE['it']}#measure"),
            "waiting": "Aspetto la foto con il segno disegnato sopra (oppure scrivi salta).",
            "line": "📏 Ho trovato una retta. Quanto e' lunga? (es. «25 cm»)",
            "rect": "📏 Ho trovato un rettangolo. Quanto misurano base e altezza? (es. «25 x 6 cm»)",
            "confirm": "Ecco le misure riportate sulla foto: sono corrette? (si/no)",
            "panel": "🧱 E' lo stesso pannello MQI di prima ({n} foto, l'ultima alle {time})? (si/no)",
            "view": ("🧱 Che vista e' questa foto?\n1 fronte · 2 spessore · 3 isometrica · 4 elemento "
                     "(un mattone o un concio singolo)"),
            "askMany": ("📏 Vuoi aggiungere informazioni metriche alle {n} foto? Servono per l'MQI: disegni una "
                        "retta o un rettangolo su un elemento di cui conosci la misura, una foto alla volta. (si/no)"),
            "more": "📏 Vuoi aggiungere informazioni metriche anche {what}? (si/no)",
            "moreOne": "all'altra foto inviata",
            "moreMany": "alle altre {n} foto inviate",
            "unsure": "📏 Mi sembra un rettangolo, ma non ne sono sicuro: e' questo? (si/no)",
            "redraw": ("Non l'ho capito, allora. Rimanda la foto disegnando:\n"
                       "• una retta: un solo tratto dritto, da un estremo all'altro dell'elemento;\n"
                       "• oppure un rettangolo: quattro lati chiusi attorno all'elemento.\n"
                       "Nessun altro segno sulla foto. Oppure scrivi salta."),
            "duplicate": "Questa foto me l'avevi gia' mandata: aggiungiamo le informazioni per l'MQI (scrivi salta se non ti servono).",
            "perspective": ("⚠️ Base e altezza danno scale diverse del {pct}%: forse la foto non e' frontale, "
                            "o le misure sono scambiate. "),
            "saved": "✅ Misure salvate con la foto (scala: {scale}).",
            "retry": "Va bene, rifacciamo: rimanda la foto con il segno, oppure scrivi salta.",
            "skipped": "Va bene, niente misure.",
            "errors": {
                "no_stroke": "Non vedo nessun segno sulla foto: disegna una retta o un rettangolo prima di inviarla.",
                "shape": "Non riesco a capire il segno: disegna una sola retta o un solo rettangolo.",
                "cropped": "La foto e' stata ritagliata: rimandala intera, senza ritagliarla.",
                "different": "Questa non sembra la stessa foto. Se e' una foto nuova, scrivi salta e rimandala.",
                "short": "Il segno e' troppo corto: disegnalo piu' lungo.",
                "unreadable": "Non riesco a leggere la foto: prova a rimandarla.",
                "no_number": "Non trovo la misura: scrivila in numeri, ad esempio «25 cm».",
                "count": "Mi servono {want}: ad esempio «{example}».",
                "range": "Questa misura non sembra plausibile: ricontrollala.",
            },
        },
        "errors": {
            "duplicate": "Questa foto e' gia' stata inviata o e' gia' nell'archivio.",
            "not_an_image": "Questo file non e' una foto (JPEG, HEIC, PNG, WebP o TIFF).",
            "too_large": "Il file e' troppo grande (massimo 25 MB).",
            "daily_limit": "Hai raggiunto il limite di foto per oggi: riprova domani.",
            "no_attachment": "Non riesco a leggere la foto: prova a inviarla di nuovo, come file.",
        },
    },
    "en": {
        "received": "📥 Photo received, thank you!",
        "receivedMany": "📥 {n} photos received, thank you!",
        "askPosition": (
            "The photo has no GPS position: where was it taken?\n"
            "• Still on site? Send your location: 📎 → Location.\n"
            "• An older photo from your library? Type the address or the place "
            "(e.g. \"Spello, Porta Venere\") or the coordinates (e.g. 44.4938, 11.3426)."
        ),
        "confirmPlace": "📍 I found: {name}\nIs that right? Reply \"yes\", or send the location or a more precise address.",
        "placeNotFound": "I can't find this place on the map: I'll keep it as written and the administrator will place it.",
        "answerThanks": "✅ Thank you, I've passed your answer on to the administrator.",
        "askNote": (
            "Why did you take it? Write a short note, for example \"evident decay\" or "
            "\"crack above the arch\". (Type skip if you'd rather not.)"
        ),
        "done": "✅ Thank you! The photo is under review: you'll get a message here with the outcome.",
        "tip": ("\n\n📎 Telegram received it as a compressed photo (1280 px, no GPS or date). "
                "Next time send it as a FILE: paperclip → File → pick the photo. "
                f"How to: {GUIDE['en']}#file"),
        "metric": {
            "ask": ("📏 Would you like to add metric information to the photo? It's for the MQI: you draw a "
                    "line or a rectangle on something whose size you know. (yes/no)"),
            "draw": ("Good. This is the photo to measure:\n"
                     "1. 📎 → Gallery and pick the SAME photo (this time it's fine to send it as a photo);\n"
                     "2. before sending, tap ✏️ and draw a line, or a rectangle, on something whose size you "
                     "know (a brick, a stone block, a joint). Don't crop it;\n"
                     "3. send it. You can write the size in the caption (e.g. \"25 cm\" or \"25 x 6 cm\").\n\n"
                     "The measure holds on the plane of the wall: shoot as square-on as you can. "
                     f"Type skip to leave it. How to: {GUIDE['en']}#measure"),
            "waiting": "I'm waiting for the photo with the drawing on it (or type skip).",
            "line": "📏 I found a line. How long is it? (e.g. \"25 cm\")",
            "rect": "📏 I found a rectangle. What are its width and height? (e.g. \"25 x 6 cm\")",
            "confirm": "Here are the sizes on the photo: are they right? (yes/no)",
            "panel": "🧱 Is it the same MQI panel as before ({n} photos, the last at {time})? (yes/no)",
            "view": ("🧱 Which view is this photo?\n1 front · 2 thickness · 3 isometric · 4 unit "
                     "(a single brick or stone)"),
            "askMany": ("📏 Would you like to add metric information to the {n} photos? It's for the MQI: you draw "
                        "a line or a rectangle on something whose size you know, one photo at a time. (yes/no)"),
            "more": "📏 Would you like to add metric information to {what} too? (yes/no)",
            "moreOne": "the other photo you sent",
            "moreMany": "the other {n} photos you sent",
            "unsure": "📏 It looks like a rectangle to me, but I'm not sure: is this it? (yes/no)",
            "redraw": ("I didn't get it, then. Send the photo again, drawing:\n"
                       "• a line: a single straight stroke, from one end of the element to the other;\n"
                       "• or a rectangle: four closed sides around the element.\n"
                       "No other marks on the photo. Or type skip."),
            "duplicate": "You had already sent me this photo: let's add the MQI information (type skip if you don't need it).",
            "perspective": ("⚠️ Width and height give scales {pct}% apart: the photo may not be square-on, "
                            "or the sizes may be swapped. "),
            "saved": "✅ Sizes saved with the photo (scale: {scale}).",
            "retry": "All right, let's redo it: send the photo with the drawing again, or type skip.",
            "skipped": "All right, no measurements.",
            "errors": {
                "no_stroke": "I can't see any drawing on the photo: draw a line or a rectangle before sending it.",
                "shape": "I can't make out the drawing: it must be a single line or a single rectangle.",
                "cropped": "The photo was cropped: send it whole, without cropping.",
                "different": "This doesn't look like the same photo. If it's a new photo, type skip and send it again.",
                "short": "The line is too short: draw it longer.",
                "unreadable": "I can't read the photo: please send it again.",
                "no_number": "I can't find the size: write it in figures, e.g. \"25 cm\".",
                "count": "I need {want}: for example \"{example}\".",
                "range": "That size doesn't look plausible: please check it.",
            },
        },
        "errors": {
            "duplicate": "This photo has already been sent or is already in the archive.",
            "not_an_image": "This file is not a photo (JPEG, HEIC, PNG, WebP or TIFF).",
            "too_large": "The file is too large (25 MB at most).",
            "daily_limit": "You've reached today's photo limit: please try again tomorrow.",
            "no_attachment": "I can't read the photo: please send it again, as a file.",
        },
    },
}
SKIP = {"salta", "skip", "no", "-", "niente", "nessuna", "nessuno", "none", "nothing", "pass"}
# Motivo dello scatto che apre la domanda sulle informazioni metriche.
# Vista della foto nel pannello MQI: numero o parola, in italiano o in inglese.
VIEW_WORDS = {
    "front": {"1", "fronte", "frontale", "front", "frontal", "face", "prospetto", "paramento"},
    "thickness": {"2", "spessore", "sezione", "thickness", "section", "cross-section", "side"},
    "isometric": {"3", "isometrica", "isometrico", "iso", "isometric", "prospettiva", "perspective", "angled"},
    "unit": {"4", "elemento", "mattone", "concio", "pietra", "unit", "element", "brick", "stone", "block"},
}
MEASURABLE_VIEWS = {"front", "thickness", "unit"}  # sull'isometrica una scala sola non vale
PANEL_WINDOW = 6 * 3600  # secondi: entro questo tempo si chiede se e' lo stesso pannello
MQI_RE = re.compile(r"\bmqi\b|qualit|quality|indice di qualit", re.IGNORECASE)
FLOW_TTL = 24 * 3600  # secondi: oltre, le domande in sospeso decadono
FLOW_BATCH = 10 * 60  # secondi: foto arrivate entro questo intervallo sono lo stesso invio
# Testo che Hermes mette al posto della didascalia quando una foto arriva senza.
_DEFAULT_CAPTION = "What do you see in this image?"
_ATTACHMENT_RE = re.compile(r"\[Image attached at: ([^\]]+)\]|saved at: ([^\s\]]+?)[.\]]?(?:\s|$)")
# Risposta pronta per il turno in corso, per sessione: la consegna transform_llm_output.
_REPLIES: dict[str, str] = {}


def _message_text(user_message) -> str:
    if isinstance(user_message, list):
        return "\n".join(str(p.get("text", "")) for p in user_message if isinstance(p, dict) and p.get("type") == "text")
    return str(user_message or "")


def _next_question(flow: dict, words: dict) -> str:
    if flow.get("needPosition"):
        return words["askPosition"]
    if flow.get("needNote"):
        return words["askNote"]
    if flow.get("askPanel"):
        return words["metric"]["panel"].format(**flow["askPanel"]["last"])
    if flow.get("mqiViews"):
        # Con piu' foto la domanda mostra quella a cui si riferisce.
        media = _submission_preview(flow["mqiViews"][0]) if flow.get("mqiShow") else None
        return words["metric"]["view"] + (f"\n\nMEDIA:{media}" if media else "")
    if flow.get("askMetric"):
        # Senza foto: la foto da misurare arriva dopo il si', con le istruzioni.
        if flow.get("askMetricMore"):
            # Finita una foto, la domanda vale per tutte le altre dello stesso invio.
            n = len(flow["askMetric"])
            what = words["metric"]["moreOne"] if n == 1 else words["metric"]["moreMany"].format(n=n)
            return words["metric"]["more"].format(what=what)
        if len(flow["askMetric"]) > 1:
            return words["metric"]["askMany"].format(n=len(flow["askMetric"]))
        return words["metric"]["ask"]
    return ""


# --------------------------------------------------------------------------
# Informazioni metriche (MQI)
#
# Dopo un motivo che parla di MQI o qualita' il bot chiede se si vogliono dare
# misure. Il contributore rimanda la stessa foto con una retta o un rettangolo
# disegnati sopra (strumento ✏️ di Telegram) e ne scrive la misura; il segno lo
# riconosce tools/measure.py confrontando le due foto, e la conferma arriva su
# un'immagine con le quote. Una foto rimandata in questo passo non e' un nuovo
# contributo. Stati nel photoFlow: askMetric (si/no), awaitDrawing (la foto),
# awaitMeasure (la misura), confirmMetric (si/no sull'immagine quotata).

def _submission_preview(submission_id: str) -> Path | None:
    entry = next((s for s in queue.load_submissions() if s["id"] == submission_id), None)
    return queue.preview_jpeg(queue.INCOMING / entry["file"]) if entry else None


def _start_mqi(user_id: str, flow: dict, ids: list[str]) -> None:
    """Foto MQI: pannello (nuovo, o quello di poco fa se il contributore conferma) e vista."""
    ids = [i for i in ids if i not in flow.get("mqiViews", [])]
    if not ids:
        return
    flow["mqiViews"] = flow.get("mqiViews", []) + ids
    flow["mqiShow"] = flow.get("mqiShow") or len(flow["mqiViews"]) > 1
    if flow.get("mqiPanel") or flow.get("askPanel"):
        return
    last = (queue._preferences().get(queue.contributor_key(user_id), {}) or {}).get("lastPanel")
    if last and (datetime.now(timezone.utc) - datetime.fromisoformat(last["at"])).total_seconds() < PANEL_WINDOW:
        local = datetime.fromisoformat(last["at"]).astimezone()
        flow["askPanel"] = {"id": last["id"], "last": {"n": last.get("n", 1), "time": local.strftime("%H:%M")}}
    else:
        flow["mqiPanel"] = queue.new_mqi_panel()


def _parse_view(answer: str) -> str | None:
    word = answer.lower().strip(".!").split()[0] if answer.strip() else ""
    return next((view for view, words in VIEW_WORDS.items() if word in words), None)


def _metric_error(words: dict, code: str, shape_type: str = "line") -> str:
    errors = words["metric"]["errors"]
    if code == "count":
        rect = shape_type == "rect"
        italian = "base" in words["metric"]["rect"]
        want = ("base e altezza" if italian else "width and height") if rect else (
            "una sola misura" if italian else "a single size")
        return errors["count"].format(want=want, example="25 x 6 cm" if rect else "25 cm")
    return errors.get(code, errors["unreadable"])


def _metric_measured(user_id: str, flow: dict, words: dict, text: str) -> str:
    """Misura scritta per il segno trovato: immagine quotata e domanda di conferma."""
    import measure

    pending = flow["awaitMeasure"]
    try:
        values = measure.parse_measure(text, pending["shape"]["type"])
        _, preview, width, height = queue.metric_reference(user_id, pending["id"])
        data = measure.metric(pending["shape"], values, width, height)
        out = queue.INCOMING / "previews" / f"{pending['id']}.metric.jpg"
        measure.render(preview, data, out)
    except measure.MeasureError as error:
        flow["at"] = datetime.now(timezone.utc).isoformat()
        queue.set_photo_flow(user_id, flow)
        return _metric_error(words, error.code, pending["shape"]["type"])
    except queue.IntakeError:
        flow.pop("awaitMeasure", None)
        queue.set_photo_flow(user_id, _metric_next(flow))
        return words["metric"]["errors"]["unreadable"]
    flow.pop("awaitMeasure")
    flow["confirmMetric"] = {"id": pending["id"], "metric": data}
    flow["at"] = datetime.now(timezone.utc).isoformat()
    queue.set_photo_flow(user_id, flow)
    warning = next((w for w in data["warnings"] if w["code"] == "perspective"), None)
    prefix = words["metric"]["perspective"].format(pct=round(warning["mismatch"] * 100)) if warning else ""
    return f"{prefix}{words['metric']['confirm']}\n\nMEDIA:{out}"


def _metric_drawing(user_id: str, flow: dict, words: dict, drawn: Path, caption: str) -> str:
    """Foto con il segno: si riconosce la retta o il rettangolo."""
    import measure

    submission_id = flow["awaitDrawing"]
    try:
        _, preview, _, _ = queue.metric_reference(user_id, submission_id)
        shape = measure.detect(preview, drawn)
    except measure.MeasureError as error:
        flow["at"] = datetime.now(timezone.utc).isoformat()
        queue.set_photo_flow(user_id, flow)
        return _metric_error(words, error.code)
    except queue.IntakeError:
        flow.pop("awaitDrawing", None)
        queue.set_photo_flow(user_id, _metric_next(flow))
        return words["metric"]["errors"]["unreadable"]
    flow.pop("awaitDrawing")
    if shape.get("confident") is False:
        # Non e' una retta e il rettangolo trovato non convince: si mostra e si chiede.
        out = queue.INCOMING / "previews" / f"{submission_id}.shape.jpg"
        try:
            measure.render_shape(preview, shape, out)
        except measure.MeasureError:
            out = None
        flow["confirmShape"] = {"id": submission_id, "shape": shape, "caption": caption}
        flow["at"] = datetime.now(timezone.utc).isoformat()
        queue.set_photo_flow(user_id, flow)
        return words["metric"]["unsure"] + (f"\n\nMEDIA:{out}" if out else "")
    return _metric_shape_ok(user_id, flow, words, submission_id, shape, caption)


def _metric_shape_ok(user_id: str, flow: dict, words: dict, submission_id: str, shape: dict, caption: str) -> str:
    """Segno accettato: si chiede la misura, o la si prende dalla didascalia."""
    flow["awaitMeasure"] = {"id": submission_id, "shape": shape}
    flow["at"] = datetime.now(timezone.utc).isoformat()
    queue.set_photo_flow(user_id, flow)
    if caption and re.search(r"\d", caption):
        return _metric_measured(user_id, flow, words, caption)
    return words["metric"][shape["type"]]


def _metric_next(flow: dict) -> dict | None:
    """Stato dopo aver chiuso le misure di una foto: la prossima, se ce n'e'."""
    pending = [k for k in ("needPosition", "needNote", "askPanel", "mqiViews", "askMetric", "adminQuestion")
               if flow.get(k)]
    return flow if pending else None


def _metric_draw_prompt(user_id: str, submission_id: str, words: dict) -> str:
    try:
        _, preview, _, _ = queue.metric_reference(user_id, submission_id)
        return f"{words['metric']['draw']}\n\nMEDIA:{preview}"
    except queue.IntakeError:
        return words["metric"]["draw"]


def intake_photos(session_id="", user_message=None, sender_id="", platform="", **kwargs):
    del kwargs
    user_id = str(sender_id or "")
    if not user_id:
        from gateway.session_context import get_session_env

        user_id = get_session_env("HERMES_SESSION_USER_ID")
    if platform != "telegram" or not user_id or not queue.get_contributor(user_id):
        return None
    text = _message_text(user_message)
    paths = [a or b for a, b in _ATTACHMENT_RE.findall(text)]
    if not paths:
        flow = queue.get_photo_flow(user_id) or {}
        if flow.get("awaitDrawing") and _flow_alive(user_id, flow):
            words = PHOTO[queue.get_language(user_id) or "it"]
            _REPLIES[str(session_id)] = words["metric"]["waiting"]
            return {"context": "The message has already been handled by the system. Reply with just: OK"}
        return None
    # Didascalia = il testo dell'utente, senza le note che Hermes aggiunge sugli allegati.
    caption = re.sub(r"\[(?:The user sent|Image attached)[^\]]*\]", "", text).replace(_DEFAULT_CAPTION, "")
    caption = " ".join(caption.split())

    words = PHOTO[queue.get_language(user_id) or "it"]
    flow = queue.get_photo_flow(user_id) or {}
    if flow.get("awaitDrawing") and _flow_alive(user_id, flow):
        # Si aspetta la foto con il segno: non e' un nuovo contributo.
        drawn = _attachment(paths[0])
        reply = (_metric_drawing(user_id, flow, words, drawn, caption) if drawn
                 else words["errors"]["no_attachment"])
        _REPLIES[str(session_id)] = reply
        return {"context": "The attached photo has already been handled by the system. Reply with just: OK"}
    accepted, errors, no_gps, previews, resent = [], [], [], [], []
    for raw in paths:
        source = _attachment(raw)
        if source is None:
            errors.append(words["errors"]["no_attachment"])
            continue
        try:
            entry = queue.submit(user_id, source, original_name=source.name.split("_", 2)[-1],
                                 notes=caption, require_position=False)
        except queue.IntakeError as error:
            again = _own_previous(user_id, source) if error.code == "duplicate" else None
            if again:
                # Foto gia' mandata da questa persona: le si offrono le misure su quella.
                resent.append(again)
                continue
            errors.append(words["errors"].get(error.code, error.message))
            continue
        accepted.append(entry["id"])
        # Un HEIC inviato come file in chat appare come documento senza miniatura:
        # si risponde con l'anteprima, cosi' chi lo manda vede che e' la foto giusta.
        if Path(entry["file"]).suffix.lower() in (".heic", ".heif"):
            preview = queue.preview_jpeg(queue.INCOMING / entry["file"])
            if preview:
                previews.append(f"MEDIA:{preview}")
        if entry["positionSource"] is None:
            no_gps.append(entry["id"])

    parts = []
    if resent and not accepted:
        flow = queue.get_photo_flow(user_id) or {}
        flow.setdefault("needPosition", [])
        flow.setdefault("needNote", [])
        # Prima la vista (e il pannello), poi le misure se la vista e' misurabile.
        known = {s["id"]: s for s in queue.load_submissions() if s["id"] in resent}
        panel = next((known[i]["mqi"]["panel"] for i in resent if (known.get(i) or {}).get("mqi")), None)
        if panel and not flow.get("mqiPanel"):
            flow["mqiPanel"] = panel  # foto gia' in un pannello: resta li'
        _start_mqi(user_id, flow, resent)
        flow["at"] = datetime.now(timezone.utc).isoformat()
        queue.set_photo_flow(user_id, flow)
        parts.append(words["metric"]["duplicate"] + "\n\n" + _next_question(flow, words))
    if accepted:
        flow = queue.get_photo_flow(user_id) or {}
        # Le domande su foto di un invio precedente (oltre FLOW_BATCH) si chiudono: la
        # foto nuova non deve restare in coda dietro a risposte che non arriveranno.
        # Le foto di uno stesso invio arrivano a pochi secondi l'una dall'altra.
        asked = flow.get("at")
        if asked and (datetime.now(timezone.utc) - datetime.fromisoformat(asked)).total_seconds() > FLOW_BATCH:
            flow = {"adminQuestion": flow["adminQuestion"]} if flow.get("adminQuestion") else {}
        flow.setdefault("needPosition", [])
        flow.setdefault("needNote", [])
        flow["needPosition"] = sorted(set(flow.get("needPosition", [])) | set(no_gps))
        if not caption:
            flow["needNote"] = sorted(set(flow.get("needNote", [])) | set(accepted))
        elif MQI_RE.search(caption):
            _start_mqi(user_id, flow, accepted)
        flow["at"] = datetime.now(timezone.utc).isoformat()
        queue.set_photo_flow(user_id, flow if (flow["needPosition"] or flow["needNote"] or flow.get("askPanel")
                                               or flow.get("mqiViews") or flow.get("askMetric")
                                               or flow.get("adminQuestion")) else None)
        parts.append(words["received"] if len(accepted) == 1 else words["receivedMany"].format(n=len(accepted)))
        question = _next_question(flow, words)
        parts.append(question or words["done"])
        if no_gps:
            parts[-1] += words["tip"]
    parts += sorted(set(errors))
    parts += previews
    _REPLIES[str(session_id)] = "\n\n".join(parts)
    # Il modello gira comunque: gli si chiede una risposta minima, che verra' sostituita.
    return {"context": "The attached photo has already been handled by the system. Reply with just: OK"}


def replace_reply(response_text="", session_id="", **kwargs):
    del response_text, kwargs
    return _REPLIES.pop(str(session_id), None)


YES_WORDS = {"si", "sì", "yes", "y", "ok", "okay", "esatto", "giusto", "corretto", "right", "correct", "certo"}
NO_WORDS = {"no", "n", "non e' giusto", "non è giusto", "sbagliato", "errato", "wrong", "nope", "not right"}


def _flow_alive(user_id: str, flow: dict) -> bool:
    """Una domanda di giorni fa non aspetta piu' risposta: il messaggio di oggi e' un'altra cosa."""
    asked = flow.get("at")
    if not asked or (datetime.now(timezone.utc) - datetime.fromisoformat(asked)).total_seconds() > FLOW_TTL:
        queue.set_photo_flow(user_id, None)
        return False
    return True


def _after_metric(user_id: str, flow: dict, words: dict, message: str) -> dict:
    """Chiuse le misure di una foto: la prossima domanda, o la conferma finale."""
    if flow.get("askMetric"):
        flow["askMetricMore"] = True
    else:
        flow.pop("askMetricMore", None)
    question = _next_question(flow, words)
    if question:
        flow["at"] = datetime.now(timezone.utc).isoformat()
    queue.set_photo_flow(user_id, flow if (question or flow.get("adminQuestion")) else None)
    return {"action": "handled", "reply": f"{message}\n\n{question or words['done']}"}


def _own_previous(user_id: str, source: Path) -> str | None:
    """Id dell'invio precedente della stessa foto, se e' di questa persona e non rifiutato."""
    digest = queue.sha1_of(source)
    key = queue.contributor_key(user_id)
    match = next((s for s in queue.load_submissions()
                  if s["sha1"] == digest and s["contributorId"] == key and s["status"] != "rejected"), None)
    return match["id"] if match else None


def _photo_flow_step(user_id: str, text: str):
    flow = queue.get_photo_flow(user_id)
    answer = " ".join((text or "").split())
    if not flow or not answer:
        return None  # nessuna domanda in sospeso, o un'altra foto: al modello
    if not _flow_alive(user_id, flow):
        return None
    words = PHOTO[queue.get_language(user_id) or "it"]
    lowered = answer.lower().strip(".!")
    if flow.get("awaitDrawing"):
        # La foto disegnata la raccoglie intake_photos (il portiere non vede gli allegati):
        # qui solo la rinuncia; il resto (didascalia, domande) passa oltre.
        if lowered not in SKIP:
            return None
        flow.pop("awaitDrawing")
        return _after_metric(user_id, flow, words, words["metric"]["skipped"])
    reply_prefix = ""
    answered_admin = False

    confirmed = False
    if flow.get("confirm"):
        # Luogo trovato a partire da un testo: "si" lo conferma (e la risposta finisce qui),
        # qualunque altra cosa e' una nuova posizione da cercare.
        found = flow.pop("confirm")
        if answer.lower().strip(".!") in YES_WORDS:
            queue.set_position(user_id, found["ids"], lat=found["lat"], lng=found["lng"], hint=found["name"])
            flow["needPosition"] = []
            confirmed = True
        else:
            flow["needPosition"] = found["ids"]
            if answer.lower().strip(".!") in NO_WORDS:
                # "No" non e' un luogo: si richiede la posizione.
                flow["at"] = datetime.now(timezone.utc).isoformat()
                queue.set_photo_flow(user_id, flow)
                return {"action": "handled", "reply": words["askPosition"]}
    if confirmed:
        pass
    elif flow.get("needPosition"):
        # Puntina di Telegram ("latitude: … longitude: …"), coordinate scritte o luogo a parole.
        coords = queue.parse_coordinates(answer)
        if coords:
            queue.set_position(user_id, flow["needPosition"], lat=coords[0], lng=coords[1])
            flow["needPosition"] = []
        else:
            found = queue.find_place(answer, near=queue.last_position(user_id))
            if found:
                flow["confirm"] = {"ids": flow["needPosition"], "lat": found["lat"], "lng": found["lng"],
                                   "name": found["name"]}
                flow["needPosition"] = []
                flow["at"] = datetime.now(timezone.utc).isoformat()
                queue.set_photo_flow(user_id, flow)
                return {"action": "handled", "reply": words["confirmPlace"].format(name=found["name"])}
            queue.set_position(user_id, flow["needPosition"], hint=answer)
            flow["needPosition"] = []
            reply_prefix = words["placeNotFound"] + "\n\n"
    elif flow.get("needNote"):
        if answer.lower().strip(".!") not in SKIP:
            if MQI_RE.search(answer):
                _start_mqi(user_id, flow, flow["needNote"])
            for submission_id in flow["needNote"]:
                try:
                    queue.add_comment(user_id, submission_id, answer)
                except queue.IntakeError:
                    pass  # foto gia' esaminata nel frattempo: la nota non serve piu'
        flow["needNote"] = []
    elif flow.get("confirmShape"):
        pending = flow.pop("confirmShape")
        if lowered in YES_WORDS:
            return {"action": "handled", "reply": _metric_shape_ok(
                user_id, flow, words, pending["id"], pending["shape"], pending.get("caption", ""))}
        if lowered in SKIP and lowered not in NO_WORDS:
            return _after_metric(user_id, flow, words, words["metric"]["skipped"])
        flow["awaitDrawing"] = pending["id"]
        flow["at"] = datetime.now(timezone.utc).isoformat()
        queue.set_photo_flow(user_id, flow)
        return {"action": "handled", "reply": words["metric"]["redraw"]}
    elif flow.get("awaitMeasure"):
        if lowered in SKIP:
            flow.pop("awaitMeasure")
            return _after_metric(user_id, flow, words, words["metric"]["skipped"])
        return {"action": "handled", "reply": _metric_measured(user_id, flow, words, answer)}
    elif flow.get("confirmMetric"):
        pending = flow.pop("confirmMetric")
        if lowered in YES_WORDS:
            try:
                queue.set_metric(user_id, pending["id"], pending["metric"])
            except queue.IntakeError:
                pass  # foto tolta nel frattempo
            mm = pending["metric"]["mmPerPx"]
            scale = f"1 mm = {1 / mm:.1f} px" if mm < 1 else f"1 px = {mm:.1f} mm"
            saved = words["metric"]["saved"].format(scale=scale.replace(".", ","))
            return _after_metric(user_id, flow, words, saved)
        if lowered in SKIP and lowered not in NO_WORDS:
            return _after_metric(user_id, flow, words, words["metric"]["skipped"])
        flow["awaitDrawing"] = pending["id"]
        flow["at"] = datetime.now(timezone.utc).isoformat()
        queue.set_photo_flow(user_id, flow)
        return {"action": "handled", "reply": words["metric"]["retry"]}
    elif flow.get("askPanel"):
        asked = flow["askPanel"]
        if lowered in YES_WORDS:
            flow["mqiPanel"] = asked["id"]
        elif lowered in NO_WORDS:
            flow["mqiPanel"] = queue.new_mqi_panel()
        elif lowered in SKIP:
            for key in ("mqiViews", "mqiPanel", "mqiShow"):
                flow.pop(key, None)
        else:
            flow["at"] = datetime.now(timezone.utc).isoformat()
            queue.set_photo_flow(user_id, flow)
            return {"action": "handled", "reply": _next_question(flow, words)}
        flow.pop("askPanel")
    elif flow.get("mqiViews") and lowered in SKIP and lowered not in NO_WORDS:
        for key in ("mqiViews", "mqiPanel", "mqiShow", "askPanel"):
            flow.pop(key, None)
    elif flow.get("mqiViews"):
        view = _parse_view(answer)
        if view is None:
            flow["at"] = datetime.now(timezone.utc).isoformat()
            queue.set_photo_flow(user_id, flow)
            return {"action": "handled", "reply": _next_question(flow, words)}
        submission_id = flow["mqiViews"].pop(0)
        panel = flow.get("mqiPanel") or queue.new_mqi_panel()
        flow["mqiPanel"] = panel
        try:
            queue.set_mqi(user_id, submission_id, panel, view)
        except queue.IntakeError:
            pass  # foto tolta nel frattempo
        else:
            last = (queue._preferences().get(queue.contributor_key(user_id), {}) or {}).get("lastPanel") or {}
            count = last.get("n", 0) + 1 if last.get("id") == panel else 1
            queue._set_preference(user_id, lastPanel={"id": panel, "n": count,
                                                      "at": datetime.now(timezone.utc).isoformat()})
            if view in MEASURABLE_VIEWS:
                flow["askMetric"] = flow.get("askMetric", []) + [submission_id]
        if not flow["mqiViews"]:
            for key in ("mqiViews", "mqiPanel", "mqiShow"):
                flow.pop(key, None)
    elif flow.get("askMetric"):
        submission_id = flow["askMetric"].pop(0)
        if lowered in YES_WORDS:
            flow["awaitDrawing"] = submission_id
            flow["at"] = datetime.now(timezone.utc).isoformat()
            queue.set_photo_flow(user_id, flow)
            return {"action": "handled", "reply": _metric_draw_prompt(user_id, submission_id, words)}
        if lowered in SKIP or lowered in NO_WORDS:
            # «No» vale per tutto l'invio: non si ripete la domanda foto per foto.
            flow["askMetric"] = []
            flow.pop("askMetricMore", None)
        else:
            flow["askMetric"].insert(0, submission_id)
            flow["at"] = datetime.now(timezone.utc).isoformat()
            queue.set_photo_flow(user_id, flow)
            return {"action": "handled", "reply": _next_question(flow, words)}
    elif flow.get("adminQuestion"):
        # Risposta a una domanda dell'admin (/chiedi): resta sulla foto e gli viene inoltrata.
        question = flow.pop("adminQuestion")
        entry = queue.add_answer(user_id, question["submission"], question["question"], answer)
        person = queue.get_contributor(user_id) or {}
        who = f"{person.get('firstName', '')} {person.get('lastName', '')}".strip()
        if entry:
            queue.send_to_admin(f"💬 Risposta di {who} su «{entry['originalName']}» "
                                f"({entry.get('recordId') or entry['id']}):\n{answer}")
        reply_prefix = words["answerThanks"] + "\n\n"
        answered_admin = True

    question = _next_question(flow, words)
    keep = question or flow.get("adminQuestion")
    if keep:
        flow["at"] = datetime.now(timezone.utc).isoformat()
    queue.set_photo_flow(user_id, flow if keep else None)
    if question:
        return {"action": "handled", "reply": reply_prefix + question}
    # Dopo una risposta all'admin basta il grazie; dopo le domande su una foto, la conferma.
    return {"action": "handled", "reply": reply_prefix.strip() if answered_admin else reply_prefix + words["done"]}


def _notify_admin(entry) -> None:
    """Avvisa l'amministratore dal suo bot, senza aspettare: l'hook deve restare rapido."""
    # Posizione nella lista di /richieste: /ammettiN e' cliccabile, "/ammetti <id>" no.
    pending = sorted((r for r in queue.load_requests() if r["status"] == "pending"), key=lambda r: r["createdAt"])
    n = next((i for i, r in enumerate(pending, 1) if r["id"] == entry["id"]), 0)
    admit = f"/ammetti{n}" if 0 < n <= 10 else f"/ammetti {entry['id']}"
    text = (f"🙋 Richiesta d'invito da @{entry['telegramUsername'] or '—'}:\n"
            f"{entry['text']}\n\n{admit}  ·  /respingi {entry['id']} [motivo]")
    subprocess.Popen(["hermes", "-p", ADMIN_PROFILE, "send", "-q", "--to", "telegram", text],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


# Menu dei comandi: Hermes pubblica i suoi ~60 comandi (/model, /yolo…) per tutte le chat,
# e li riscrive a ogni avvio. Un menu impostato per la singola chat ha la precedenza e
# Hermes non lo tocca: ai contributori resta solo /new.
CONTRIB_MENU = [
    {"command": "guida", "description": "Guida illustrata in italiano"},
    {"command": "guide", "description": "Illustrated guide in English"},
    {"command": "new", "description": "Start over / Ricomincia la conversazione"},
]
# Cambia quando cambia il menu: chi l'ha ricevuto in una versione precedente lo riceve di nuovo.
MENU_VERSION = 2

GUIDE_REPLY = {
    "it": (
        "📖 Come contribuire, in breve\n"
        "1. Codice d'invito, oppure presentati in un messaggio (nome e cognome, ruolo, università o azienda).\n"
        "2. Registrazione: nome e cognome, ruolo, università o azienda, poi confermi il riepilogo.\n"
        "3. Invia le foto come FILE: graffetta → File → la foto (conservano GPS e data).\n"
        "4. Nella didascalia scrivi perche' la invii.\n"
        "5. Senza GPS: graffetta → Posizione, oppure scrivi l'indirizzo.\n\n"
        "Guida illustrata completa: {url}"
    ),
    "en": (
        "📖 How to contribute, in short\n"
        "1. Invitation code, or introduce yourself in one message (full name, role, university or company).\n"
        "2. Registration: full name, role, university or company, then confirm the summary.\n"
        "3. Send photos as FILES: paperclip → File → the photo (they keep GPS and date).\n"
        "4. Use the caption to say why you're sending it.\n"
        "5. No GPS? Paperclip → Location, or type the address.\n\n"
        "Full illustrated guide: {url}"
    ),
}
GUIDE_COMMANDS = {"/guida": "it", "/guide": "en"}


def guide_reply(language: str) -> str:
    return GUIDE_REPLY[language].format(url=GUIDE[language]) + "\n" + _guide_media(language)


def _set_chat_menu(user_id: str) -> None:
    import threading
    import urllib.parse
    import urllib.request

    def push() -> None:
        try:
            from hermes_constants import get_hermes_home

            env = (get_hermes_home() / ".env").read_text()
            token = next(l.split("=", 1)[1].strip() for l in env.splitlines() if l.startswith("TELEGRAM_BOT_TOKEN="))
            data = urllib.parse.urlencode({"commands": json.dumps(CONTRIB_MENU),
                                           "scope": json.dumps({"type": "chat", "chat_id": int(user_id)})}).encode()
            urllib.request.urlopen(f"https://api.telegram.org/bot{token}/setMyCommands", data=data, timeout=30)
            queue._set_preference(user_id, menuSet=MENU_VERSION)
        except Exception:
            pass  # riprova al prossimo messaggio

    threading.Thread(target=push, daemon=True).start()


def gate(platform, source, text, **kwargs):
    del kwargs
    source = source or {}
    user_id = str(source.get("user_id") or "")
    if platform != "telegram" or not user_id or source.get("chat_type") in ("group", "forum", "channel"):
        return None
    text = text or ""
    if queue._preferences().get(queue.contributor_key(user_id), {}).get("menuSet") != MENU_VERSION:
        _set_chat_menu(user_id)

    # /guida e /guide valgono per tutti, anche prima del codice d'invito e a meta'
    # registrazione: non cambiano lo stato, rispondono e basta.
    command = text.strip().split("@")[0].split(" ")[0].lower()
    if command in GUIDE_COMMANDS:
        return {"action": "handled", "reply": guide_reply(GUIDE_COMMANDS[command])}

    if queue.is_admitted(user_id):
        if queue.get_contributor(user_id):
            # Registrato: se dopo un invio ci sono domande in sospeso (provenienza,
            # motivo) la risposta la raccoglie il portiere; il resto va al modello.
            return _photo_flow_step(user_id, text)
        language = queue.get_language(user_id)
        if not language:
            choice = queue.language_choice(text)
            if not choice:
                return {"action": "handled", "reply": CHOOSE_LANGUAGE}
            queue.set_language(user_id, choice)
            return _start_registration(user_id, choice)
        return _registration_step(user_id, str(source.get("user_name") or ""), language, text)

    code = queue.invite_code()
    if not code or code in "".join(text.split()).upper():
        queue.admit(user_id)
        return {"action": "handled", "reply": CHOOSE_LANGUAGE}

    if not queue.was_welcomed(user_id) or len(text.strip()) < MIN_REQUEST_LENGTH:
        queue.mark_welcomed(user_id)
        return {"action": "handled", "reply": WELCOME_LOCKED}
    try:
        entry = queue.request_invite(user_id, str(source.get("user_name") or ""), text)
    except queue.IntakeError:
        return {"action": "handled", "reply": REQUEST_PENDING}
    _notify_admin(entry)
    return {"action": "handled", "reply": REQUEST_SENT}


def register(ctx) -> None:
    ctx.register_hook("post_gateway_admission", gate)
    # Anche come comandi, nel caso il gateway li smisti prima del portiere.
    ctx.register_command("guida", lambda raw: guide_reply("it"), description="Guida illustrata in italiano")
    ctx.register_command("guide", lambda raw: guide_reply("en"), description="Illustrated guide in English")
    ctx.register_hook("pre_llm_call", intake_photos)
    ctx.register_hook("transform_llm_output", replace_reply)
    for name, handler, description, properties, required in TOOLS:
        ctx.register_tool(
            name=name,
            toolset="masonry_contrib",
            schema={
                "name": name,
                "description": description,
                "parameters": {"type": "object", "properties": properties, "required": required},
            },
            handler=_guarded(handler),
        )
