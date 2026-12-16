"""Scripted examples mirrored from the Kotlin demo UI."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Scenario:
    id: str
    title: str
    description: str
    format: str
    message: str
    model_answers: tuple[str, ...]
    target_id: str

    def summary(self) -> dict[str, str]:
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "format": self.format.upper(),
            "message": self.message,
            "targetId": self.target_id,
        }


EVENT_MESSAGE = "hey! lunch thursday 12:30 at Moe's? sam and priya are in"
EVENT_CHATTY = "Sounds like lunch with Sam and Priya on Thursday at Moe's!"
EVENT_VALID = '''{
  "title": "Lunch",
  "date": "Thursday 12:30",
  "location": "Moe's",
  "attendees": ["Sam", "Priya"]
}'''
EVENT_NO_DATE = '''{
  "title": "Lunch",
  "location": "Moe's",
  "attendees": ["Sam", "Priya"]
}'''
EVENT_EXTRA_FIELD = '''{
  "title": "Lunch",
  "date": "Thursday 12:30",
  "attendees": ["Sam", "Priya"],
  "mood": "excited"
}'''
EVENT_VALID_YAML = '''title: Lunch
date: Thursday 12:30
location: Moe's
attendees:
  - Sam
  - Priya'''
EVENT_NO_DATE_YAML = '''title: Lunch
location: Moe's
attendees:
  - Sam
  - Priya'''

THREAD_MESSAGE = (
    "forum thread: dana posted 'thoughts on the redesign?', "
    "luis replied 'love the colors', dana said 'me too but the sidebar is cramped', "
    "sam jumped in on luis's reply saying 'agreed, the greens pop'"
)
THREAD_VALID = '''{
  "author": "dana",
  "body": "thoughts on the redesign?",
  "replies": [
    {
      "author": "luis",
      "body": "love the colors",
      "replies": [
        {"author": "sam", "body": "agreed, the greens pop", "replies": []}
      ]
    },
    {
      "author": "dana",
      "body": "me too but the sidebar is cramped",
      "replies": []
    }
  ]
}'''
THREAD_WRONG_SHAPE = '''{
  "author": "dana",
  "body": "thoughts on the redesign?",
  "replies": "luis said love the colors"
}'''

PAYMENT_MESSAGE = "order ORD-2041 for $84.20, customer paid with their Visa ending 4417, name on card Priya Shah"
PAYMENT_VALID_CARD = '''{
  "id": "ORD-2041",
  "total": 84.20,
  "payment": {
    "type": "card",
    "last4": "4417",
    "holder": "Priya Shah"
  }
}'''
PAYMENT_MISSING_TYPE = '''{
  "id": "ORD-2041",
  "total": 84.20,
  "payment": {
    "last4": "4417",
    "holder": "Priya Shah"
  }
}'''
PAYMENT_CASH_MESSAGE = "order ORD-3119 for $12.00, paid in cash at the counter"
PAYMENT_VALID_CASH = '''{
  "id": "ORD-3119",
  "total": 12.00,
  "payment": {"type": "cash"}
}'''


SCENARIOS: tuple[Scenario, ...] = (
    Scenario(
        "first-try",
        "Right the first time",
        "The first answer has every field, so it's used straight away.",
        "json",
        EVENT_MESSAGE,
        (EVENT_VALID,),
        "event",
    ),
    Scenario(
        "self-correction",
        "Fixes its own mistakes",
        "A chatty reply, then a missing date. Each problem goes back to the model.",
        "json",
        EVENT_MESSAGE,
        (EVENT_CHATTY, EVENT_NO_DATE, EVENT_VALID),
        "event",
    ),
    Scenario(
        "yaml",
        "Same fields, as YAML",
        "The same event, written in YAML instead of JSON.",
        "yaml",
        EVENT_MESSAGE,
        (EVENT_NO_DATE_YAML, EVENT_VALID_YAML),
        "event",
    ),
    Scenario(
        "never-partial",
        "Never half an answer",
        "Every answer is wrong, so the program gets an error, not a half-filled event.",
        "json",
        EVENT_MESSAGE,
        (EVENT_CHATTY, EVENT_NO_DATE, EVENT_EXTRA_FIELD),
        "event",
    ),
    Scenario(
        "thread-nested",
        "A nested reply thread",
        "The target type refers to itself: comments can contain replies that are themselves comments.",
        "json",
        THREAD_MESSAGE,
        (THREAD_VALID,),
        "thread",
    ),
    Scenario(
        "thread-wrong-shape",
        "Fixes a wrong-shape reply",
        "First the model returns a string where a list of comments was expected, then corrects to the right nested shape.",
        "json",
        THREAD_MESSAGE,
        (THREAD_WRONG_SHAPE, THREAD_VALID),
        "thread",
    ),
    Scenario(
        "pay-card",
        "Picks the card branch",
        "The schema is a oneOf — the model has to choose a payment type and fill in that type's fields.",
        "json",
        PAYMENT_MESSAGE,
        (PAYMENT_VALID_CARD,),
        "order",
    ),
    Scenario(
        "pay-missing-type",
        "Fills in a missing payment type",
        "First the model omits the discriminator so the schema can't pick a branch. The error goes back and the retry adds it.",
        "json",
        PAYMENT_MESSAGE,
        (PAYMENT_MISSING_TYPE, PAYMENT_VALID_CARD),
        "order",
    ),
    Scenario(
        "pay-cash",
        "Picks the cash branch",
        "A branch with no extra fields — the discriminator alone is enough.",
        "json",
        PAYMENT_CASH_MESSAGE,
        (PAYMENT_VALID_CASH,),
        "order",
    ),
)

__all__ = ["SCENARIOS", "Scenario"]
