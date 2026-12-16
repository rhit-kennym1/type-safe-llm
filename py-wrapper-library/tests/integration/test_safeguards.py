import json
import pytest
from typedllm import (
    ExtractionComplete, ExtractionIncomplete, ExtractionUngrounded,
    FakeProvider, FieldStatus, Safeguards, TypedLLM, TypedModel,
)

class Meeting(TypedModel):
    title: str
    date: str
    time: str
    attendees: int
    room: str | None = None

SOURCE="Design review on Nov 4 at 2pm. Eight of us, so 8 seats please."

def found(quote, value): return {"quote":quote,"value":value}
def missing(): return {"quote":"","value":None}
def answer(**fields): return json.dumps(fields)

@pytest.mark.asyncio
async def test_no_safeguards_is_plain_typed_extraction():
    r=await TypedLLM(FakeProvider('{"title":"Design review","date":"2026-11-04","time":"14:00","attendees":8}')).extract("extract", Meeting, source=SOURCE)
    assert isinstance(r, ExtractionComplete) and r.value.attendees == 8

@pytest.mark.asyncio
async def test_allow_missing_returns_incomplete_without_inventing():
    src="Design review at 2pm, 8 people."
    raw=answer(title=found("Design review","Design review"), date=missing(), time=found("2pm","14:00"), attendees=found("8 people",8), room=missing())
    r=await TypedLLM(FakeProvider(raw)).extract("extract", Meeting, source=src, safeguards=Safeguards(allow_missing=True, require_evidence=True))
    assert isinstance(r, ExtractionIncomplete)
    assert r.missing == ("date",) and "room" not in r.missing
    assert r.partial["title"] == "Design review"

@pytest.mark.asyncio
async def test_bad_quote_flags_ungrounded():
    raw=answer(title=found("Design review","Design review"), date=found("on November 12","2026-11-12"), time=found("at 2pm","14:00"), attendees=found("8 seats",8), room=missing())
    r=await TypedLLM(FakeProvider(raw)).extract("extract", Meeting, source=SOURCE, safeguards=Safeguards(allow_missing=True, require_evidence=True))
    assert isinstance(r, ExtractionUngrounded)
    assert r.flagged == ("date",)

@pytest.mark.asyncio
async def test_targeted_grounding_retry_can_turn_guess_into_missing():
    src="Design review at 2pm, 8 people."
    guessed=answer(title=found("Design review","Design review"), date=found("next Wednesday","2026-11-04"), time=found("at 2pm","14:00"), attendees=found("8 people",8), room=missing())
    honest=answer(title=found("Design review","Design review"), date=missing(), time=found("at 2pm","14:00"), attendees=found("8 people",8), room=missing())
    provider=FakeProvider(guessed,honest)
    r=await TypedLLM(provider).extract("extract", Meeting, source=src, safeguards=Safeguards(allow_missing=True, require_evidence=True, targeted_retry=True))
    assert isinstance(r, ExtractionIncomplete) and r.missing == ("date",)
    assert "not supported by the source" in provider.received_messages[1][-1].content

@pytest.mark.asyncio
async def test_cross_check_disputes_unsupported_plain_value():
    src="Design review at 2pm, 8 people."
    provider=FakeProvider(
        '{"title":"Design review","date":"2026-11-04","time":"14:00","attendees":8}',
        '{"title":"Design review","date":null,"time":"at 2pm","attendees":"8 people","room":null}',
    )
    r=await TypedLLM(provider).extract("extract", Meeting, source=src, safeguards=Safeguards(cross_check=True))
    assert isinstance(r, ExtractionUngrounded)
    assert r.flagged == ("date",)
    assert next(f for f in r.fields if f.name=="date").status is FieldStatus.DISPUTED
    assert r.cross_check is not None
