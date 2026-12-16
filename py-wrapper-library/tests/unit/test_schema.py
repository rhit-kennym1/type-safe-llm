import pytest

from typedllm.core.schema import InvalidSchemaError, validate_schema


def test_valid_schema_is_accepted():
    schema = {
        "type": "object",
        "properties": {
            "name": {"type": "string"},
            "age": {"type": "integer"},
        },
        "required": ["name", "age"],
        "additionalProperties": False,
    }

    validate_schema(schema)


def test_invalid_schema_is_rejected():
    schema = {
        "type": "not-a-real-json-schema-type",
    }

    with pytest.raises(InvalidSchemaError):
        validate_schema(schema)


def test_checked_validators_are_cached_by_schema_content():
    from typedllm.core.schema import validator_for_schema

    first = validator_for_schema({"type": "object", "required": ["a"]})
    same_content = validator_for_schema({"required": ["a"], "type": "object"})

    assert first is same_content


def test_invalid_schema_still_raises_every_time():
    import pytest

    from typedllm.core.schema import validator_for_schema
    from typedllm.errors import InvalidSchemaError

    for _ in range(2):
        with pytest.raises(InvalidSchemaError):
            validator_for_schema({"type": "not-a-type"})
