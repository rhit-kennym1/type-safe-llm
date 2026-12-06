import pytest
from typedllm import FakeProvider, TypedLLM

SCHEMA={"type":"object","properties":{"age":{"type":"integer"}},"required":["age"],"additionalProperties":False}

@pytest.mark.asyncio
async def test_on_attempt_sees_each_generation_attempt():
    seen=[]
    llm=TypedLLM(FakeProvider('{"age":"x"}','{"age":21}'), on_attempt=seen.append)
    await llm.generate("age", SCHEMA)
    assert [a.number for a in seen] == [1,2]
    assert seen[0].succeeded is False and seen[1].succeeded is True

@pytest.mark.asyncio
async def test_async_on_attempt_is_supported():
    seen=[]
    async def callback(attempt): seen.append(attempt.number)
    await TypedLLM(FakeProvider('{"age":21}'), on_attempt=callback).generate("age", SCHEMA)
    assert seen == [1]
