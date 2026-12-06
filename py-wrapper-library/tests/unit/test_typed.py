from enum import Enum
from typing import Annotated, Literal
from pydantic import Field
from typedllm import TypedModel, schema_for_type

class Currency(str, Enum): USD="USD"; EUR="EUR"
class Address(TypedModel):
    city: str
    country: str = "US"
class Customer(TypedModel):
    name: str = Field(description="Full customer name")
    currency: Currency
    address: Address
    nickname: str | None = None
class TreeNode(TypedModel):
    name: str
    children: list["TreeNode"] = Field(default_factory=list)
class Card(TypedModel): kind: Literal["card"]; last_four: str
class Cash(TypedModel): kind: Literal["cash"]; currency: Currency
Payment = Annotated[Card | Cash, Field(discriminator="kind")]
class Order(TypedModel): payment: Payment

def test_schema_features():
    schema=schema_for_type(Customer)
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == {"name","currency","address"}
    assert schema["properties"]["name"]["description"] == "Full customer name"
    assert "Address" in schema["$defs"] and "Currency" in schema["$defs"]

def test_recursive_and_discriminated_union():
    tree=schema_for_type(TreeNode)
    assert tree["$ref"] == "#/$defs/TreeNode"
    order=schema_for_type(Order)
    assert "oneOf" in order["properties"]["payment"]
