import json

import pytest

from typedllm import FakeProvider, GenerationConfig, TypedLLM, TypedOutputError
from typedllm.core.schema import validator_for_schema
from typedllm.core.validation import validate_output
from typedllm.safeguards.targeted_retry import merge_field_retry, plan_field_retry


SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "age": {"type": "integer"},
        "email": {"type": "string", "pattern": "@"},
        "tags": {"type": "array", "items": {"$ref": "#/$defs/tag"}},
    },
    "required": ["name", "age", "email"],
    "additionalProperties": False,
    "$defs": {"tag": {"type": "string"}},
}

FIELDS = GenerationConfig(retry_strategy="fields")


def plan_for(data):
    return plan_field_retry(data, SCHEMA, validate_output(data, SCHEMA))


def test_plan_keeps_passing_fields_and_narrows_schema():
    plan = plan_for({"name": "Alice", "age": "21", "email": "a@x.org", "tags": ["x"]})

    assert plan is not None
    assert plan.retry_fields == ("age",)
    assert plan.kept == {"name": "Alice", "email": "a@x.org", "tags": ["x"]}
    assert plan.schema["properties"] == {"age": {"type": "integer"}}
    assert plan.schema["required"] == ["age"]
    assert plan.schema["additionalProperties"] is False


def test_plan_covers_missing_required_and_drops_unexpected_keys():
    plan = plan_for({"name": "Alice", "age": "21", "nickname": "Al"})

    assert plan is not None
    assert set(plan.retry_fields) == {"age", "email"}
    assert plan.kept == {"name": "Alice"}


def test_plan_copies_defs_so_refs_still_resolve():
    plan = plan_for({"name": "Alice", "age": 21, "email": "a@x.org", "tags": [1]})

    assert plan is not None
    assert plan.retry_fields == ("tags",)
    assert "$defs" in plan.schema
    validator_for_schema(plan.schema)


@pytest.mark.parametrize(
    "data",
    [
        ["not", "an", "object"],
        {"name": 1, "age": "x", "email": 2, "tags": "y"},  # every field fails
        {"name": "Alice", "age": 21, "email": "a@x.org", "extra": 1},  # only an extra key
    ],
)
def test_plan_falls_back_to_full_retry(data):
    assert plan_for(data) is None


def test_plan_falls_back_for_root_rules_not_tied_to_fields():
    schema = {**SCHEMA, "minProperties": 4}
    data = {"name": "Alice", "age": "21", "email": "a@x.org"}

    assert plan_field_retry(data, schema, validate_output(data, schema)) is None


def test_merge_ignores_keys_outside_the_retry():
    plan = plan_for({"name": "Alice", "age": "21", "email": "a@x.org"})

    merged, errors = merge_field_retry(plan, {"age": 21, "name": "Mallory"})

    assert errors == ()
    assert merged == {"name": "Alice", "email": "a@x.org", "age": 21}


def test_merge_rejects_non_objects():
    plan = plan_for({"name": "Alice", "age": "21", "email": "a@x.org"})

    merged, errors = merge_field_retry(plan, [21])

    assert merged is None
    assert "age" in errors[0]


async def test_field_retry_asks_only_for_failing_fields():
    provider = FakeProvider(
        '{"name": "Alice", "age": "21", "email": "a@x.org"}',
        '{"age": 21}',
    )

    result = await TypedLLM(provider).generate("Extract.", SCHEMA, config=FIELDS)

    assert result.data == {"name": "Alice", "email": "a@x.org", "age": 21}
    assert result.attempt_count == 2
    assert provider.received_schemas[1]["properties"] == {"age": {"type": "integer"}}
    correction = provider.received_messages[1][-1].content
    assert "only these fields: age" in correction
    assert '"name": "Alice"' in correction


async def test_merged_result_is_validated_against_full_schema():
    provider = FakeProvider(
        '{"name": "Alice", "age": "21", "email": "a@x.org"}',
        '{"age": "still wrong"}',
        '{"age": 21}',
    )

    result = await TypedLLM(provider).generate("Extract.", SCHEMA, config=FIELDS)

    assert result.attempts[1].succeeded is False
    assert result.attempts[1].parsed_output["age"] == "still wrong"
    assert result.data["age"] == 21


async def test_field_retry_falls_back_to_full_retry_after_parse_error():
    provider = FakeProvider(
        "not json",
        '{"name": "Alice", "age": 21, "email": "a@x.org"}',
    )

    result = await TypedLLM(provider).generate("Extract.", SCHEMA, config=FIELDS)

    assert result.attempt_count == 2
    assert provider.received_schemas[1] == SCHEMA


async def test_full_strategy_is_unchanged_default():
    provider = FakeProvider(
        '{"name": "Alice", "age": "21", "email": "a@x.org"}',
        '{"name": "Alice", "age": 21, "email": "a@x.org"}',
    )

    await TypedLLM(provider).generate("Extract.", SCHEMA)

    assert provider.received_schemas == [SCHEMA, SCHEMA]


async def test_field_retry_exhaustion_still_raises():
    provider = FakeProvider(
        '{"name": "Alice", "age": "21", "email": "a@x.org"}',
        '{"age": "x"}',
    )

    with pytest.raises(TypedOutputError) as info:
        await TypedLLM(provider).generate(
            "Extract.", SCHEMA, config=GenerationConfig(max_attempts=2, retry_strategy="fields")
        )

    assert len(info.value.attempts) == 2


def test_invalid_retry_strategy_is_rejected():
    with pytest.raises(ValueError, match="retry_strategy"):
        GenerationConfig(retry_strategy="partial")  # type: ignore[arg-type]


async def test_attempt_records_provider_time_separately():
    result = await TypedLLM(FakeProvider(json.dumps({"name": "A", "age": 1, "email": "@"}))).generate(
        "Extract.", SCHEMA
    )

    attempt = result.final_attempt
    assert attempt.provider_duration_ms is not None
    assert 0 <= attempt.provider_duration_ms <= attempt.duration_ms
