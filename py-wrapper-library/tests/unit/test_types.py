from __future__ import annotations

from enum import Enum
from typing import Annotated, Literal

from pydantic import Field

from typedllm import (
    TypedModel,
    schema_for_type,
)


class Currency(str, Enum):
    USD = "USD"
    EUR = "EUR"


class Address(TypedModel):
    """Postal address for a customer."""

    city: str
    country: str = "US"


class Customer(TypedModel):
    """Customer information returned by the model."""

    name: str = Field(
        description="Full customer name"
    )

    age: int

    currency: Currency

    address: Address

    nickname: str | None = None


class TreeNode(TypedModel):
    name: str

    children: list["TreeNode"] = Field(
        default_factory=list
    )


class CardPayment(TypedModel):
    kind: Literal["card"]

    last_four: str = Field(
        description=(
            "Last four digits of the card"
        )
    )


class CashPayment(TypedModel):
    kind: Literal["cash"]

    currency: Currency


Payment = Annotated[
    CardPayment | CashPayment,
    Field(
        discriminator="kind"
    ),
]


class Order(TypedModel):
    payment: Payment


def test_schema_from_model_preserves_required_defaults_and_descriptions():
    schema = schema_for_type(
        Customer
    )

    assert schema["type"] == "object"

    assert (
        schema["additionalProperties"]
        is False
    )

    assert (
        schema["description"]
        ==
        "Customer information returned by the model."
    )

    assert set(
        schema["required"]
    ) == {
        "name",
        "age",
        "currency",
        "address",
    }

    assert (
        "nickname"
        not in schema["required"]
    )

    assert (
        schema["properties"]["name"][
            "description"
        ]
        ==
        "Full customer name"
    )

    assert (
        schema["properties"]["nickname"][
            "default"
        ]
        is None
    )


def test_schema_supports_nested_models_and_enums():
    schema = schema_for_type(
        Customer
    )

    assert "$defs" in schema

    assert (
        "Address"
        in schema["$defs"]
    )

    assert (
        "Currency"
        in schema["$defs"]
    )

    assert (
        schema["$defs"]["Currency"][
            "enum"
        ]
        ==
        ["USD", "EUR"]
    )


def test_schema_supports_recursive_models():
    schema = schema_for_type(
        TreeNode
    )

    assert "$defs" in schema

    assert (
        "TreeNode"
        in schema["$defs"]
    )

    assert (
        schema["$ref"]
        ==
        "#/$defs/TreeNode"
    )

    children = (
        schema["$defs"]["TreeNode"]
        ["properties"]["children"]
    )

    assert (
        children["items"]["$ref"]
        ==
        "#/$defs/TreeNode"
    )


def test_schema_supports_discriminated_unions():
    schema = schema_for_type(
        Order
    )

    payment = (
        schema["properties"]["payment"]
    )

    assert "oneOf" in payment

    assert (
        payment["discriminator"][
            "propertyName"
        ]
        ==
        "kind"
    )

    assert len(
        payment["oneOf"]
    ) == 2