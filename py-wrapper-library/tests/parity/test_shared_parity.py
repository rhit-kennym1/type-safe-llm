from __future__ import annotations

import json
from enum import Enum
from pathlib import Path

import pytest

from typedllm import (
    ExtractionComplete,
    ExtractionIncomplete,
    ExtractionUngrounded,
    FakeProvider,
    GenerationConfig,
    Safeguards,
    TypedLLM,
    TypedModel,
    TypedOutputError,
    schema_for_type,
)


SHARED = json.loads(
    (Path(__file__).resolve().parents[3] / "parity" / "shared_cases.json").read_text(
        encoding="utf-8"
    )
)
FIXTURES = SHARED["fixtures"]


class Priority(str, Enum):
    LOW = "LOW"
    HIGH = "HIGH"


class SchemaRecord(TypedModel):
    title: str
    priority: Priority
    owner: str | None = None


class RetryRecord(TypedModel):
    title: str
    count: int


class Meeting(TypedModel):
    title: str
    date: str
    time: str
    attendees: int
    room: str | None = None


class LocationFact(TypedModel):
    location: str


class DateFact(TypedModel):
    date: str


def _enum_values(schema: dict, property_name: str) -> list[str]:
    field_schema = schema["properties"][property_name]
    ref = field_schema.get("$ref")
    if ref:
        name = ref.removeprefix("#/$defs/")
        field_schema = schema["$defs"][name]
    return field_schema["enum"]


def test_shared_case_catalog_has_required_cases():
    assert {case["id"] for case in SHARED["cases"]} == {
        "PARITY-SCHEMA-001",
        "PARITY-RETRY-001",
        "PARITY-RETRY-002",
        "PARITY-RETRY-003",
        "PARITY-SAFE-001",
        "PARITY-SAFE-002",
        "PARITY-SAFE-003",
        "PARITY-SAFE-004",
    }


def test_parity_schema_001_generate_schema_from_class():
    expected = FIXTURES["schema"]
    schema = schema_for_type(SchemaRecord)

    assert set(schema["required"]) == set(expected["required"])
    assert all(name not in schema["required"] for name in expected["optional"])
    assert _enum_values(schema, "priority") == expected["enum_values"]
    assert schema["additionalProperties"] is expected["additional_properties"]


@pytest.mark.asyncio
async def test_parity_retry_001_error_is_sent_back():
    case = FIXTURES["retry_error"]
    provider = FakeProvider(*case["responses"])

    result = await TypedLLM(provider).generate_typed(case["prompt"], RetryRecord)

    assert result.attempt_count == 2
    assert case["error_field"] in " ".join(result.attempts[0].errors)
    assert case["error_field"] in provider.received_messages[1][-1].content


@pytest.mark.asyncio
async def test_parity_retry_002_attempt_limit_is_respected():
    case = FIXTURES["retry_limit"]
    provider = FakeProvider(*case["responses"])
    llm = TypedLLM(provider, config=GenerationConfig(max_attempts=case["max_attempts"]))

    with pytest.raises(TypedOutputError) as exc_info:
        await llm.generate_typed(case["prompt"], RetryRecord)

    assert len(exc_info.value.attempts) == case["max_attempts"]
    assert len(provider.received_messages) == case["max_attempts"]


@pytest.mark.asyncio
async def test_parity_retry_003_every_attempt_is_recorded():
    case = FIXTURES["attempt_recording"]
    provider = FakeProvider(*case["responses"])

    result = await TypedLLM(provider).generate_typed(case["prompt"], RetryRecord)

    assert result.attempt_count == case["expected_attempts"]
    assert [attempt.number for attempt in result.attempts] == [1, 2, 3]
    assert [attempt.raw_output for attempt in result.attempts] == case["responses"]
    assert result.final_attempt.succeeded


@pytest.mark.asyncio
async def test_parity_safe_001_allow_missing():
    case = FIXTURES["allow_missing"]
    result = await TypedLLM(FakeProvider(case["response"])).extract(
        case["prompt"],
        Meeting,
        source=case["source"],
        safeguards=Safeguards(allow_missing=True, require_evidence=True),
    )

    assert isinstance(result, ExtractionIncomplete)
    assert list(result.missing) == case["missing_required"]
    assert "room" not in result.missing


@pytest.mark.asyncio
async def test_parity_safe_002_evidence_quotes():
    case = FIXTURES["evidence_quote"]
    result = await TypedLLM(FakeProvider(case["response"])).extract(
        case["prompt"],
        Meeting,
        source=case["source"],
        safeguards=Safeguards(allow_missing=True, require_evidence=True),
    )

    assert isinstance(result, ExtractionComplete)
    report = next(field for field in result.fields if field.name == case["field"])
    assert report.quote == case["quote"]
    assert report.note is None


@pytest.mark.asyncio
async def test_parity_safe_003_fuzzy_spelling_correction():
    case = FIXTURES["fuzzy_spelling"]
    result = await TypedLLM(FakeProvider(case["response"])).extract(
        case["prompt"],
        LocationFact,
        source=case["source"],
        safeguards=Safeguards(allow_missing=True, require_evidence=True),
    )

    assert isinstance(result, ExtractionComplete)
    assert result.value.location == case["expected_value"]
    report = next(field for field in result.fields if field.name == case["field"])
    assert report.value == case["expected_value"]
    assert report.note is not None and "corrected to the source's spelling" in report.note

    wrong_digits = await TypedLLM(FakeProvider(case["wrong_digit_response"])).extract(
        case["prompt"],
        LocationFact,
        source=case["source"],
        safeguards=Safeguards(allow_missing=True, require_evidence=True),
    )
    assert isinstance(wrong_digits, ExtractionUngrounded)
    assert list(wrong_digits.flagged) == [case["field"]]


@pytest.mark.asyncio
async def test_parity_safe_004_targeted_retry():
    case = FIXTURES["targeted_retry"]
    provider = FakeProvider(*case["responses"])
    result = await TypedLLM(provider).extract(
        case["prompt"],
        DateFact,
        source=case["source"],
        safeguards=Safeguards(
            allow_missing=True,
            require_evidence=True,
            targeted_retry=True,
        ),
    )

    assert isinstance(result, ExtractionIncomplete)
    assert list(result.missing) == [case["field"]]
    assert len(result.attempts) == case["expected_attempts"]
    follow_up = provider.received_messages[1][-1].content
    assert case["field"] in follow_up
    assert "not supported by the source" in follow_up
