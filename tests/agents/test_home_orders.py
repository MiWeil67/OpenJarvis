"""Common French orders are understood without the model."""

import json
from datetime import datetime
from unittest.mock import MagicMock

import pytest

from openjarvis.agents.home_orders import answer, understand, wants_reminder
from openjarvis.agents.orchestrator import OrchestratorAgent
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

NOW = datetime(2026, 12, 23, 16, 45)  # a Wednesday


def first(text):
    order = understand(text, NOW)
    return order and (order.attempts[0] if order.attempts else order.reply)


@pytest.mark.parametrize(
    ("text", "title"),
    [
        ("Coche gérer Pôle emploi comme fait.", "gérer Pôle emploi"),
        ("Coche, Gérer Pôle emploi comme fait.", "Gérer Pôle emploi"),
        (
            "Je veux que tu coches, Gérer Pôle emploi comme fait, c'est un rappel.",
            "Gérer Pôle emploi",
        ),
        (
            "Et de Jarvis, tu peux cocher géré polo à l'emploi comme fait.",
            "géré polo à l'emploi",
        ),
        ("Coche gérer pol en ploie comme effectuée.", "gérer pol en ploie"),
        ("Coche le rappel géré Paul emploi comme fait.", "géré Paul emploi"),
        ("Jéré Pôle emploi que me fait.", "Jéré Pôle emploi"),
        ("Tu peux cocher appeler le garage ?", "appeler le garage"),
        ("Marque appeler maman comme fait.", "appeler maman"),
        ("Le rappel sortir les poubelles, c'est fait.", "sortir les poubelles"),
        ("Coche acheter du lait et des œufs", "acheter du lait et des œufs"),
        ("Coche l'éléphant", "l'éléphant"),
    ],
)
def test_ticking(text, title):
    assert first(text) == {"action": "complete", "title": title}


@pytest.mark.parametrize(
    ("text", "due"),
    [
        ("Rappelle-moi de sortir le chien dans une heure", 60),
        ("Rappelle-moi dans 20 minutes de sortir le chien", 20),
        ("Rappelle-moi de sortir le chien dans une heure et demie", 90),
        ("Rappelle-moi de sortir le chien dans une demi-heure", 30),
        ("Rappelle-moi de sortir le chien demain à 9h", "2026-12-24T09:00"),
        ("Rappelle-moi demain de sortir le chien", "2026-12-24T09:00"),
        ("Rappelle-moi de sortir le chien à 18h30", "2026-12-23T18:30"),
        ("Rappelle-moi de sortir le chien à huit heures", "2026-12-24T08:00"),
        ("Rappelle-moi de sortir le chien ce soir à 8 heures", "2026-12-23T20:00"),
        ("Rappelle-moi de sortir le chien mercredi à midi", "2026-12-30T12:00"),
        ("Rappelle-moi de sortir le chien", None),
    ],
)
def test_reminding(text, due):
    expected = {"action": "create", "title": "Sortir le chien"}
    if due:
        expected["in_minutes" if isinstance(due, int) else "due"] = due
    assert first(text) == expected


@pytest.mark.parametrize(
    ("text", "params"),
    [
        ("Quels sont mes rappels ?", {"action": "list"}),
        ("Éteins le bureau.", {"action": "off", "zone": "bureau"}),
        ("Est un le bureau", {"action": "off", "zone": "bureau"}),
        ("Éteins la lumière du salon", {"action": "off", "zone": "salon"}),
        (
            "Et de Jarvis, est-ce que tu peux allumer la salle à manger ?",
            {"action": "on", "zone": "salle à manger"},
        ),
        ("Tamise le salon à 50 %", {"action": "dim", "level": 50, "zone": "salon"}),
        ("Mets l'ambiance Lumineux.", {"action": "set_mood", "name": "Lumineux"}),
        ("Mets la musique en pause.", {"action": "pause"}),
        ("Coupe la musique", {"action": "pause"}),
        ("Chanson suivante", {"action": "next"}),
        ("Quelle musique passe en ce moment ?", {"action": "status"}),
        ("Mets le son à 30", {"action": "volume", "volume": 30}),
        ("Éteins la lumière", "Dans quelle pièce ?"),
        ("Coche le rappel", "Quel rappel veux-tu que je coche ?"),
    ],
)
def test_other_orders(text, params):
    assert first(text) == params


@pytest.mark.parametrize(
    "text",
    [
        "Mets chillax dans la cuisine, tamise le salon à 30 % et rappelle-moi "
        "d'éteindre dans une heure",
        "Éteins le salon et la cuisine",
        "Éteins tout sauf le bureau",
        "Mets Jazz dans le salon",
        "Rappelle-moi la semaine prochaine d'appeler le garage",
        "Rappelle-moi de payer le 3 janvier",
        "Rappelle-moi de payer ce soir",
        "Je suis en retard",
        "Bonjour, qui es-tu ?",
        "Bonjour",
        "",
    ],
)
def test_the_rest_goes_to_the_model(text):
    assert understand(text, NOW) is None


def test_a_mood_with_a_floor_is_retried_without_it():
    order = understand("Tu peux régler le mood lumineux en bas.", NOW)
    assert [a["name"] for a in order.attempts] == ["lumineux en bas", "lumineux"]


def test_answers_tell_what_really_happened():
    order = understand("Quels sont mes rappels pour aujourd'hui ?", NOW)
    reminders = [
        {"title": "Loyer", "due": "2026-12-22T09:00"},
        {"title": "Chien", "due": "2026-12-23T18:45"},
        {"title": "Pain", "due": None},
        {"title": "Garage", "due": "2026-12-24T09:00"},
    ]
    result = ToolResult("t", "…", True, metadata={"reminders": reminders})
    assert answer(order, order.attempts[0], result, NOW) == (
        "Tu as 2 rappels aujourd'hui : « Loyer », hier à 9 h ; "
        "« Chien », aujourd'hui à 18 h 45."
    )
    order = understand("Coche le loyer", NOW)
    result = ToolResult(
        "t",
        "No open reminder is titled 'le loyer'. Open reminders: Pain; Chien. (now: x)",
        False,
    )
    assert answer(order, order.attempts[0], result, NOW) == (
        "Je n'ai pas trouvé le rappel « le loyer ». En cours : Pain; Chien."
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Rappelle-moi le loyer la semaine prochaine", True),
        ("Ajoute du pain à ma liste", True),
        ("Je suis en retard", False),
        ("Je veux que le rappel loyer soit coché", False),
    ],
)
def test_when_the_model_may_create_a_reminder(text, expected):
    assert wants_reminder(text) is expected


class _Tool(BaseTool):
    def __init__(self, name, failing=()):
        self.tool_id, self.failing, self.calls = name, failing, []

    @property
    def spec(self):
        return ToolSpec(name=self.tool_id, description="x")

    def execute(self, **params):
        self.calls.append(params)
        if set(params) & set(self.failing):
            return ToolResult(self.tool_id, "No room matches 'x'.", False)
        return ToolResult(self.tool_id, "ok", True, metadata={"title": "Loyer"})


def test_an_order_runs_without_the_model():
    engine = MagicMock()
    homey = _Tool("homey_control", failing=["zone"])
    reminders = _Tool("apple_reminders")
    agent = OrchestratorAgent(engine, "m", tools=[homey, reminders])
    assert agent.run("Coche loyer comme fait").content == "C'est coché : « Loyer »."
    assert agent.run("Allume la guirlande").content == "guirlande : allumé."
    assert homey.calls[-1] == {"action": "on", "device": "guirlande"}
    engine.generate.assert_not_called()


def test_the_model_cannot_invent_a_reminder():
    call = {"action": "create", "title": "Retard"}
    engine = MagicMock()
    engine.generate.side_effect = [
        {
            "content": "",
            "tool_calls": [
                {"id": "1", "name": "apple_reminders", "arguments": json.dumps(call)}
            ],
        },
        {"content": "D'accord."},
    ]
    reminders = _Tool("apple_reminders")
    OrchestratorAgent(engine, "m", tools=[reminders]).run("Je suis en retard")
    assert reminders.calls == []


def test_without_the_tool_the_model_answers():
    engine = MagicMock()
    engine.generate.return_value = {"content": "Bonjour"}
    assert OrchestratorAgent(engine, "m").run("Éteins le bureau").content == "Bonjour"
