"""Demo target models and the source text shown in the browser.

These mirror the target types in the Kotlin demo UI, but use the Python/Pydantic
API introduced by the Python wrapper library.
"""
from __future__ import annotations

from enum import Enum
from typing import Annotated, Literal

from pydantic import Field

from typedllm import TypedModel


class Event(TypedModel):
    """An event pulled out of a casual message."""

    title: str = Field(description='Short name for the event, e.g. "lunch" or "design review"')
    date: str = Field(description="The day it happens")
    location: str | None = None
    attendees: list[str] = Field(description="Names of the people going")


class ClauseType(str, Enum):
    PAYMENT = "PAYMENT"
    TERMINATION = "TERMINATION"
    CONFIDENTIALITY = "CONFIDENTIALITY"
    LIABILITY = "LIABILITY"
    OTHER = "OTHER"


class Clause(TypedModel):
    title: str
    type: ClauseType
    summary: str


class Contract(TypedModel):
    parties: list[str]
    effectiveDate: str
    totalValue: float
    currency: str
    clauses: list[Clause]
    governingLaw: str | None = None


class CommentNode(TypedModel):
    """One node in a nested comment thread. Reply trees can be arbitrarily deep."""

    author: str = Field(description="Display name of whoever wrote this comment")
    body: str = Field(description="The body of this specific comment, in plain text")
    replies: list["CommentNode"] = Field(
        default_factory=list,
        description="Direct replies to this comment, each itself a CommentNode",
    )


class CardPayment(TypedModel):
    type: Literal["card"]
    last4: str = Field(description="Last four digits of the card number, no spaces")
    holder: str = Field(description="Cardholder's name as printed on the card")


class BankPayment(TypedModel):
    type: Literal["bank"]
    routing: str = Field(description="Nine-digit US ABA routing number")
    account: str = Field(description="Account number — digits only")


class CashPayment(TypedModel):
    type: Literal["cash"]


PaymentMethod = Annotated[
    CardPayment | BankPayment | CashPayment,
    Field(discriminator="type", description="A payment method a customer attached to an order."),
]


class Order(TypedModel):
    """A single checkout — one payment method per order."""

    id: str = Field(description="Order identifier shown on receipts, e.g. 'ORD-2041'")
    total: float
    payment: PaymentMethod


EVENT_SOURCE = '''class Event(TypedModel):
    title: str = Field(
        description='Short name for the event, e.g. "lunch" or "design review"'
    )
    date: str = Field(description="The day it happens")
    location: str | None = None   # optional
    attendees: list[str] = Field(description="Names of the people going")'''

CONTRACT_SOURCE = '''class ClauseType(str, Enum):
    PAYMENT = "PAYMENT"
    TERMINATION = "TERMINATION"
    CONFIDENTIALITY = "CONFIDENTIALITY"
    LIABILITY = "LIABILITY"
    OTHER = "OTHER"

class Clause(TypedModel):
    title: str
    type: ClauseType
    summary: str

class Contract(TypedModel):
    parties: list[str]
    effectiveDate: str
    totalValue: float
    currency: str
    clauses: list[Clause]
    governingLaw: str | None = None'''

THREAD_SOURCE = '''class CommentNode(TypedModel):
    author: str
    body: str
    replies: list["CommentNode"] = Field(default_factory=list)   # recursive!'''

ORDER_SOURCE = '''class CardPayment(TypedModel):
    type: Literal["card"]
    last4: str
    holder: str

class BankPayment(TypedModel):
    type: Literal["bank"]
    routing: str
    account: str

class CashPayment(TypedModel):
    type: Literal["cash"]

PaymentMethod = Annotated[
    CardPayment | BankPayment | CashPayment,
    Field(discriminator="type"),
]

class Order(TypedModel):
    id: str
    total: float
    payment: PaymentMethod'''


class LivePrompts:
    EVENT = """Extract the event from this message.

hey all, moving the capstone sync to friday oct 30 at 2pm in moench hall F-217. dana, luis and priya can make it, sam is out"""

    CONTRACT = """Extract the contract from this excerpt.

This Services Agreement takes effect on March 1, 2026 between Acme Labs LLC and Campus Tech Inc.
Acme Labs will pay Campus Tech a total of 48,000 US dollars for the work described below.
Payment: invoices are due within 30 days of receipt.
Termination: either party may end this agreement with 60 days' written notice.
Confidentiality: both parties will keep shared data confidential for three years after termination.
This agreement is governed by the laws of the State of Indiana."""

    THREAD = """Turn this chat log into a comment thread. Keep each reply nested under the comment it answers.

dana: thoughts on the redesign?
  luis (replying to dana): love the colors
    sam (replying to luis): agreed, the greens pop
  dana (replying to her own post): the sidebar feels cramped though
    priya (replying to that): could we collapse it on small screens?"""

    ORDER = """Extract the order from this receipt.

CAMPUS STORE · Order ORD-2041
2 x Engineering notebook ........ 18.00
1 x Graph paper pad ............. 5.50
TOTAL ........................... 23.50
Paid with VISA ending in 4242 · Cardholder: A. LEE"""


__all__ = [
    "BankPayment",
    "CardPayment",
    "CashPayment",
    "Clause",
    "ClauseType",
    "CommentNode",
    "Contract",
    "CONTRACT_SOURCE",
    "Event",
    "EVENT_SOURCE",
    "LivePrompts",
    "Order",
    "ORDER_SOURCE",
    "PaymentMethod",
    "THREAD_SOURCE",
]
