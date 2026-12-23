"""Common French home orders, understood by rule instead of by the model.

A small local model may answer "Coche le loyer comme fait" by creating a
reminder, after thinking for half a minute. Orders with an obvious meaning are
matched here and run at once. Anything else -- several orders in one sentence,
unusual wording, an unclear date -- returns ``None`` and goes to the model.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from openjarvis.core.types import ToolResult

HOMEY = "homey_control"
MUSIC = "apple_music_control"
REMINDERS = "apple_reminders"

_MAX_SPOKEN = 6


@dataclass(slots=True)
class Order:
    """Calls to try in turn (the next only if the name was not found)."""

    tool: str = ""
    attempts: List[Dict[str, Any]] = field(default_factory=list)
    reply: str = ""  # answer straight away, without calling a tool
    day: str = ""  # "today"/"tomorrow": which reminders to read out


def _fold(text: str) -> str:
    """Lower case without accents, same length as *text* (which is NFC)."""
    folded = (unicodedata.normalize("NFD", c)[0].lower() for c in text)
    return "".join(c if len(c) == 1 else c[0] for c in folded)


def _clean(text: str) -> str:
    text = unicodedata.normalize("NFC", text).replace("’", "'")
    return " ".join(text.split()).strip(' .,;:!?…"«»')


_POLITE_START = re.compile(
    r"(?:(?:(?:hey|he|et de|et|eh|ok|dis|bonjour|salut)[ ,]+)?jarvis\b"
    r"|s'il te plait|stp|alors|bon|ok"
    r"|(?:est-ce que )?tu (?:peux|pourrais)|(?:peux|pourrais)[- ]tu"
    r"|je (?:veux|voudrais|souhaite) que tu|il faut que tu)[ ,]+"
)
_POLITE_END = re.compile(
    r"[ ,]+(?:s'il te plait|stp|merci|jarvis|c'est un rappel|maintenant)$"
)

_ORDER_VERB = (
    r"(?:allum|etein|tamis|coch|mets?\b|mettre\b|remet|activ|lanc|jou(?:e|er)\b|arret"
    r"|coup(?:e|er)\b|rappelle|baiss|mont(?:e|er)\b|ferm|ouvr)"
)
_SEVERAL = re.compile(rf"(?:,| et| puis| ensuite)[ ,]+(?:puis |ensuite )?{_ORDER_VERB}")

_DONE = (
    r"(?:comme|que(?: me)?|en tant que) (?:etant )?"
    r"(?:fait|effectue|termine|fini|faite?|realise)e?s?"
)
_TICK = [
    re.compile(rf"(?:coche[rsz]?|valide[rsz]?)\b[ ,:]*(?P<t>.*?)(?:[ ,]*\b{_DONE})?$"),
    re.compile(
        rf"(?:marque[rsz]?|mets|mettes|mettre|note[rsz]?)[ ,]+(?P<t>.+?)[ ,]+{_DONE}$"
    ),
    re.compile(r"(?P<t>le rappel .+?)[ ,]+(?:c'est|est) (?:fait|termine|fini)$"),
    re.compile(rf"(?P<t>.+?)[ ,]+{_DONE}$"),
]
_REMINDER_WORDS = re.compile(
    r"(?:le |la |mon |ma |moi )*(?:rappel|tache)\b[ ,:]*(?:de )?"
)
_NO_TITLE = {"", "le", "la", "les", "ca", "tout", "un", "cela", "moi", "moi ca"}

_LIST = re.compile(
    r"(?:quels? (?:sont|est)|c'est quoi|lis|lire|liste[rz]?|montre|donne|dis)"
    r"(?:[- ]moi)? (?:mes|les|mon) rappels?(?: (?P<d>.+))?$"
    r"|(?:mes|j'ai quoi comme|est-ce que j'ai des|qu'est-ce que j'ai comme)"
    r" rappels?(?: (?P<d2>.+))?$"
    r"|qu'est-ce que j'ai (?:a faire|de prevu)(?: (?P<d3>.+))?$"
)
_DAYS_ASKED = {
    "": "",
    "ouverts": "",
    "en cours": "",
    "aujourd'hui": "today",
    "d'aujourd'hui": "today",
    "pour aujourd'hui": "today",
    "du jour": "today",
    "demain": "tomorrow",
    "de demain": "tomorrow",
    "pour demain": "tomorrow",
}

_ARTICLE = r"(?:dans |sur )?(?:du |de la |de l'|des |au |le |la |les |l')"
_LAMPS = r"(?:la |les |toutes les )?(?:lumieres?|lampes?)"
# Whisper hears "éteins le bureau" as "est un le bureau" or "étant le bureau".
_ON = r"(?:allume[rsz]?)"
_OFF = (
    r"(?:eteins|eteint|eteindre|eteigne[sz]?"
    r"|(?:est un|et un|etant)(?= (?:le |la |les |l')))"
)
_SWITCH = re.compile(
    rf"(?:(?P<on>{_ON})|(?P<off>{_OFF})) (?:{_LAMPS}\b ?)?(?:{_ARTICLE})?(?P<w>.*)$"
)
_DIM = re.compile(
    r"(?:tamise[rsz]?|mets|mettre|regle[rsz]?|baisse[rsz]?|monte[rsz]?|passe[rsz]?)"
    rf" (?:{_LAMPS} )?(?:{_ARTICLE})?(?P<w>.+?) (?:a|sur) (?P<n>\d{{1,3}})"
    r" ?(?P<pc>%|pour ?cents?)?$"
)
_VOLUME = {"son", "volume", "musique", "volume de la musique", "son de la musique"}
_MOOD = re.compile(
    r"(?:mets|met|mais|mettre|active[rsz]?|regle[rsz]?|lance[rsz]?|installe[rsz]?"
    r"|allume[rsz]?|passe[rsz]?(?: en| sur)?)"
    r" (?:l'|le |la |en )?(?:ambiance|mood)s? (?P<w>.+)$"
)
_FLOOR = re.compile(r" (?:en|dans|au|a) .+$")

_TUNE = r"(?:musique|chanson|morceau|titre|piste)"
_MUSIC = [
    ("pause", rf"(?:(?:mets|met|mais|mettre) )?(?:la )?{_TUNE} (?:en|sur) pause"),
    ("pause", rf"(?:mets |met |mais )?(?:en )?pause(?: (?:la |a la )?{_TUNE})?"),
    (
        "pause",
        rf"(?:coupe[rsz]?|arrete[rsz]?|stoppe[rsz]?|{_OFF})"
        rf" (?:la |le )?(?:{_TUNE}|son)",
    ),
    (
        "play",
        r"(?:remets?|remettre|relance[rsz]?|reprends|reprendre|mets|mettre|lance[rsz]?)"
        r" (?:la |de la )?musique",
    ),
    (
        "next",
        rf"(?:(?:passe[rsz]?|mets) )?(?:a )?(?:la |le |au )?(?:{_TUNE} )?suivante?",
    ),
    ("previous", rf"(?:(?:remets|mets) )?(?:la |le )?{_TUNE} precedente?"),
    (
        "status",
        rf"(?:quel(?:le)? (?:est )?(?:cette |la |ce )?|c'est quoi (?:cette |la |ce ))"
        rf"{_TUNE}(?: (?:passe|joue|est-ce|en cours|en ce moment))*",
    ),
]
_MUSIC = [(action, re.compile(pattern + "$")) for action, pattern in _MUSIC]

_NUMBERS = {
    word: number
    for number, word in enumerate(
        "zero un deux trois quatre cinq six sept huit neuf dix onze douze treize"
        " quatorze quinze seize dix-sept dix-huit dix-neuf vingt".split()
    )
} | {"une": 1, "trente": 30, "quarante": 40, "quarante-cinq": 45}
_N = r"(?:\d{1,3}|" + "|".join(sorted(_NUMBERS, key=len, reverse=True)) + ")"
_WEEKDAYS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
_REMIND = re.compile(r"(?:rappelles?|rappeler|rappel)[- ]moi[ ,]+(?P<r>.+)$")
_DELAY = re.compile(
    rf"\bdans (?:(?P<half>une demi[- ]heure)|(?P<n>{_N})"
    r" ?(?P<u>minutes?|mn|min|heures?|h)"
    r"(?P<plus> et demie?)?)(?![\w])"
)
_CLOCK = (
    rf"a (?:(?P<noon>midi)|(?P<h>{_N}) ?(?:h|heures?|:)"
    rf" ?(?:(?P<m>\d\d)|et (?P<part>demie?|quart))?)(?![\w%])"
)
_DAY = (
    r"(?P<day>aujourd'hui|demain|ce soir|cet apres-midi|ce matin|"
    + "|".join(_WEEKDAYS)
    + r")(?P<moment> matin| midi| soir| apres-midi)?"
)
_WHEN = re.compile(rf"\b(?:{_DAY})(?: {_CLOCK})?(?![\w])")
_AT = re.compile(rf"\b{_CLOCK}")
# Left in the title, these mean the date was not fully understood.
_DATE_LEFT = re.compile(
    r"\d|\b(?:dans (?:un|une|quelques|deux|trois)|demain|semaine|mois"
    r"|heures?|minutes?|midi"
    r"|minuit|soir|matin|apres-demain|tous les|chaque|avant|"
    + "|".join(_WEEKDAYS)
    + r")\b"
)

_ASKS_REMINDER = re.compile(
    r"\brappel|\bremind|oublie|\bnote[rsz]?\b|\bajoute|\bcree|\badd\b|\bcreate\b"
    r"|\bpense[rs]?\b"
)
_TICKING = re.compile(rf"\bcoche|{_DONE}$|\btick\b|\bcomplete\b")


def is_ticking(text: str) -> bool:
    """Whether *text* is about finishing a reminder, not adding one."""
    return bool(_TICKING.search(_fold(_clean(text))))


def wants_reminder(text: str) -> bool:
    """Whether *text* can justify the model creating a reminder."""
    return bool(_ASKS_REMINDER.search(_fold(_clean(text)))) and not is_ticking(text)


def _number(word: str) -> int:
    return int(word) if word.isdigit() else _NUMBERS[word]


def understand(text: str, now: Optional[datetime] = None) -> Optional[Order]:
    """Return what to do for *text*, or ``None`` to ask the model."""
    said = _clean(text)
    if not said or len(said) > 160:
        return None
    while match := _POLITE_START.match(_fold(said)):
        said = _clean(said[match.end() :])
    while match := _POLITE_END.search(_fold(said)):
        said = _clean(said[: match.start()])
    folded = _fold(said)
    if _SEVERAL.search(folded):
        return None
    if match := _REMIND.match(folded):
        return _remind(said[match.start("r") :], now or datetime.now())
    for pattern in _TICK:
        if match := pattern.match(folded):
            return _tick(said[match.start("t") : match.end("t")])
    if match := _LIST.match(folded):
        asked = match["d"] or match["d2"] or match["d3"] or ""
        if asked in _DAYS_ASKED:
            return Order(REMINDERS, [{"action": "list"}], day=_DAYS_ASKED[asked])
        return None
    for action, pattern in _MUSIC:
        if pattern.match(folded):
            return Order(MUSIC, [{"action": action}])
    return _light(said, folded)


def _tick(title: str) -> Order:
    title = _clean(title)
    if match := _REMINDER_WORDS.match(_fold(title)):
        title = _clean(title[match.end() :])
    if _fold(title) in _NO_TITLE:
        return Order(reply="Quel rappel veux-tu que je coche ?")
    return Order(REMINDERS, [{"action": "complete", "title": title}])


def _light(said: str, folded: str) -> Optional[Order]:
    if match := _MOOD.match(folded):
        name = _clean(said[match.start("w") :])
        attempts = [{"action": "set_mood", "name": name}]
        if floor := _FLOOR.search(_fold(name)):
            attempts.append({"action": "set_mood", "name": name[: floor.start()]})
        return Order(HOMEY, attempts)
    if match := _DIM.match(folded):
        level = min(int(match["n"]), 100)
        if match["w"] in _VOLUME:
            return Order(MUSIC, [{"action": "volume", "volume": level}])
        if not match["pc"]:
            return None
        return _in_place(said, match, {"action": "dim", "level": level})
    if match := _SWITCH.match(folded):
        if not match["w"]:
            return Order(reply="Dans quelle pièce ?")
        return _in_place(said, match, {"action": "on" if match["on"] else "off"})
    return None


def _in_place(
    said: str, match: "re.Match[str]", params: Dict[str, Any]
) -> Optional[Order]:
    if re.search(r",| et | sauf |\btout(?:es?)?\b", match["w"]):
        return None
    place = _clean(said[match.start("w") : match.end("w")])
    return Order(HOMEY, [{**params, "zone": place}, {**params, "device": place}])


def _remind(rest: str, now: datetime) -> Optional[Order]:
    folded = _fold(rest)
    params: Dict[str, Any] = {"action": "create"}
    if match := _DELAY.search(folded):
        if match["half"]:
            minutes = 30
        else:
            amount = _number(match["n"])
            hours = match["u"].startswith("h")
            minutes = amount * 60 if hours else amount
            if match["plus"]:
                if not hours:
                    return None
                minutes += 30
        params["in_minutes"] = minutes
    elif match := _WHEN.search(folded) or _AT.search(folded):
        due = _due(match.groupdict(), now)
        if due is None:
            return None
        params["due"] = due.isoformat(timespec="minutes")
    title = rest
    if match:
        title = f"{rest[: match.start()].rstrip(' ,')} {rest[match.end() :]}"
    title = _clean(title)
    title = title[len(re.match(r"(?:de |d'|que |qu')?", _fold(title))[0]) :].strip()
    if not title or _DATE_LEFT.search(_fold(title)):
        return None
    params["title"] = title[0].upper() + title[1:]
    return Order(REMINDERS, [params])


def _due(found: Dict[str, Optional[str]], now: datetime) -> Optional[datetime]:
    day, moment = found.get("day") or "", (found.get("moment") or "").strip()
    evening = "soir" in (moment, day[3:]) or "apres-midi" in f"{day}{moment}"
    minute = 0
    if found["noon"] or (moment == "midi" and not found["h"]):
        hour = 12
    elif found["h"]:
        hour = _number(found["h"])
        if found["m"]:
            minute = int(found["m"])
        elif found["part"]:
            minute = 15 if found["part"] == "quart" else 30
        if evening and hour < 12:
            hour += 12
    elif evening or day in ("aujourd'hui", "ce matin"):
        return None  # no time given: leave it to the model to ask
    else:
        hour = 9
    if hour > 23 or minute > 59:
        return None
    due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if day == "demain":
        return due + timedelta(days=1)
    if day in _WEEKDAYS:
        ahead = (_WEEKDAYS.index(day) - now.weekday()) % 7 or 7
        return due + timedelta(days=ahead)
    if not day and due <= now:
        return due + timedelta(days=1)
    return due


# -- what Jarvis says --------------------------------------------------------


def not_found(result: ToolResult) -> bool:
    """Whether the call failed only because nothing bears that name."""
    return not result.success and result.content.startswith(
        ("No room matches", "No light matches", "No mood matches")
    )


def _spoken_date(iso: str, now: datetime) -> str:
    due = datetime.fromisoformat(iso)
    days = (due.date() - now.date()).days
    if days in (0, 1, -1):
        day = {0: "aujourd'hui", 1: "demain", -1: "hier"}[days]
    elif 1 < days < 7:
        day = _WEEKDAYS[due.weekday()]
    else:
        day = f"le {due.day}/{due.month:02d}"
    minutes = f" {due.minute:02d}" if due.minute else ""
    return f"{day} à {due.hour} h{minutes}"


def _titles(result: ToolResult, day: str, now: datetime) -> Tuple[List[str], int]:
    items = result.metadata.get("reminders", [])
    if day:
        limit = now.date() + timedelta(days=day == "tomorrow")
        dated = [
            (i, datetime.fromisoformat(i["due"]).date()) for i in items if i["due"]
        ]
        # What is overdue still has to be done today.
        items = [i for i, d in dated if d == limit or (day == "today" and d < limit)]
    spoken = [
        f"« {i['title']} »" + (f", {_spoken_date(i['due'], now)}" if i["due"] else "")
        for i in items[:_MAX_SPOKEN]
    ]
    return spoken, len(items)


def answer(
    order: Order,
    params: Dict[str, Any],
    result: ToolResult,
    now: Optional[datetime] = None,
) -> str:
    """Say in French what the tool really did."""
    now = now or datetime.now()
    data = result.metadata
    action = params["action"]
    place = params.get("zone") or params.get("device") or params.get("name")
    if not result.success:
        if action == "complete" and result.content.startswith("No open reminder"):
            known = result.content.split("Open reminders: ", 1)[-1].split(". (now:")[0]
            if known == "none":
                return "Tu n'as aucun rappel en cours."
            return (
                f"Je n'ai pas trouvé le rappel « {params['title']} ». "
                f"En cours : {known}."
            )
        if action == "complete" and result.content.startswith("Several open"):
            return (
                f"Plusieurs rappels s'appellent « {params['title']} » : "
                "je n'en ai coché aucun."
            )
        if not_found(result):
            return f"Je n'ai pas trouvé « {place} »."
        if "matches several" in result.content:
            return f"Plusieurs choses correspondent à « {place} » : sois plus précis."
        return f"Ça n'a pas marché : {result.content.split(' (now:')[0]}"
    if order.tool == REMINDERS:
        if action == "complete":
            return f"C'est coché : « {data['title']} »."
        if action == "create":
            when = f", {_spoken_date(data['due'], now)}" if data["due"] else ""
            return f"C'est noté : « {data['title']} »{when or ', sans alarme'}."
        spoken, count = _titles(result, order.day, now)
        label = {"": "", "today": " aujourd'hui", "tomorrow": " demain"}[order.day]
        if not count:
            return f"Tu n'as aucun rappel{label or ' en cours'}."
        more = f" Et {count - len(spoken)} de plus." if count > len(spoken) else ""
        plural = "s" if count > 1 else ""
        return f"Tu as {count} rappel{plural}{label} : {' ; '.join(spoken)}.{more}"
    if order.tool == MUSIC:
        if action == "volume":
            return f"Volume à {data['volume']} %."
        if action == "status":
            if not data.get("track"):
                return "Aucune musique en cours."
            by = f" de {data['artist']}" if data.get("artist") else ""
            paused = " (en pause)" if data.get("state") == "paused" else ""
            return f"C'est « {data['track']} »{by}{paused}."
        return {
            "pause": "Musique en pause.",
            "play": "C'est reparti.",
            "next": "Morceau suivant.",
            "previous": "Morceau précédent.",
        }[action]
    if action == "set_mood":
        return f"Ambiance « {data['mood']} » activée."
    if action == "dim":
        return f"{place} : lumière à {data['level']} %."
    return f"{place} : {'allumé' if action == 'on' else 'éteint'}."
