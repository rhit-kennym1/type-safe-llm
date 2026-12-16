import pytest
from pydantic import field_validator
from typedllm import FakeProvider, TypedLLM, TypedModel

class EvenNumber(TypedModel):
    value: int
    @field_validator("value")
    @classmethod
    def even(cls, value):
        if value % 2: raise ValueError("value must be even")
        return value

@pytest.mark.asyncio
async def test_typed_validation_retries():
    provider=FakeProvider('{"value":3}', '{"value":4}')
    result=await TypedLLM(provider).generate_typed("even", EvenNumber)
    assert isinstance(result.data, EvenNumber)
    assert result.data.value == 4
    assert result.attempt_count == 2
    assert "value must be even" in provider.received_messages[1][-1].content
