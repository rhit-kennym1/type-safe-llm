from __future__ import annotations

from typing import Annotated, Literal

import pytest
from pydantic import (
    Field,
    field_validator,
)

from typedllm import (
    FakeProvider,
    GenerationConfig,
    TypedLLM,
    TypedModel,
    TypedOutputError,
)


class Person(TypedModel):
    name: str = Field(
        description=(
            "Person's full name"
        )
    )

    age: int

    city: str = "Unknown"


class EvenNumber(TypedModel):
    value: int

    @field_validator("value")
    @classmethod
    def must_be_even(
        cls,
        value: int,
    ) -> int:
        if value % 2 != 0:
            raise ValueError(
                "value must be even"
            )

        return value


class Card(TypedModel):
    kind: Literal["card"]
    last_four: str


class Cash(TypedModel):
    kind: Literal["cash"]
    currency: str


Payment = Annotated[
    Card | Cash,
    Field(
        discriminator="kind"
    ),
]


@pytest.mark.asyncio
async def test_generate_typed_returns_model_instance_and_generated_schema():
    provider = FakeProvider(
        '{"name":"Alice","age":24}',
    )

    llm = TypedLLM(
        provider
    )

    result = (
        await llm.generate_typed(
            "Extract Alice's information.",
            Person,
        )
    )

    assert isinstance(
        result.data,
        Person,
    )

    assert (
        result.data.name
        ==
        "Alice"
    )

    assert (
        result.data.age
        ==
        24
    )

    # Default was not produced by the model.
    # Pydantic fills it correctly.
    assert (
        result.data.city
        ==
        "Unknown"
    )

    assert (
        result.attempt_count
        ==
        1
    )

    sent_schema = (
        provider.received_schemas[0]
    )

    assert (
        sent_schema
        is not None
    )

    assert (
        sent_schema["type"]
        ==
        "object"
    )

    assert (
        sent_schema["properties"]["name"][
            "description"
        ]
        ==
        "Person's full name"
    )

    assert (
        "city"
        not in sent_schema["required"]
    )


@pytest.mark.asyncio
async def test_typed_validation_failure_participates_in_retry_loop():
    # Both values satisfy the generated JSON Schema
    # because they are integers.
    #
    # The first fails the Pydantic custom validator.
    #
    # This proves typed validation runs INSIDE
    # the retry loop rather than after generation.
    provider = FakeProvider(
        '{"value":3}',
        '{"value":4}',
    )

    llm = TypedLLM(
        provider
    )

    result = (
        await llm.generate_typed(
            "Return an even number.",
            EvenNumber,
        )
    )

    assert isinstance(
        result.data,
        EvenNumber,
    )

    assert (
        result.data.value
        ==
        4
    )

    assert (
        result.attempt_count
        ==
        2
    )

    assert any(
        "value must be even"
        in error
        for error
        in result.attempts[0].errors
    )

    retry_message = (
        provider
        .received_messages[1][-1]
        .content
    )

    assert (
        "value must be even"
        in retry_message
    )


@pytest.mark.asyncio
async def test_generate_typed_supports_root_discriminated_union():
    provider = FakeProvider(
        (
            '{"kind":"card",'
            '"last_four":"1234"}'
        ),
    )

    llm = TypedLLM(
        provider
    )

    result = (
        await llm.generate_typed(
            "Return the payment method.",
            Payment,
        )
    )

    assert isinstance(
        result.data,
        Card,
    )

    assert (
        result.data.last_four
        ==
        "1234"
    )


@pytest.mark.asyncio
async def test_generate_many_typed_keeps_input_order():
    provider = FakeProvider(
        '{"name":"Alice","age":24}',
        (
            '{"name":"Bob",'
            '"age":30,'
            '"city":"Boston"}'
        ),
    )

    llm = TypedLLM(
        provider
    )

    results = (
        await llm.generate_many_typed(
            [
                "Alice",
                "Bob",
            ],
            Person,
            max_concurrency=1,
        )
    )

    assert isinstance(
        results[0].data,
        Person,
    )

    assert isinstance(
        results[1].data,
        Person,
    )

    assert (
        results[0].data.name
        ==
        "Alice"
    )

    assert (
        results[1].data.name
        ==
        "Bob"
    )

    assert (
        results[1].data.city
        ==
        "Boston"
    )


@pytest.mark.asyncio
async def test_typed_generation_respects_attempt_limit():
    provider = FakeProvider(
        '{"value":1}',
        '{"value":3}',
    )

    llm = TypedLLM(
        provider,
        config=GenerationConfig(
            max_attempts=2
        ),
    )

    with pytest.raises(
        TypedOutputError
    ) as exc_info:
        await llm.generate_typed(
            "Return an even number.",
            EvenNumber,
        )

    assert (
        len(
            exc_info.value.attempts
        )
        ==
        2
    )