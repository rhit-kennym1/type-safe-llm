from typedllm.providers.schema_adapters import adapt_gemini_schema, adapt_openai_schema

def test_openai_adapter_inlines_root_ref_and_makes_objects_strict():
    schema={
        "$ref":"#/$defs/Person",
        "$defs":{"Person":{"type":"object","properties":{"name":{"type":"string"},"nick":{"anyOf":[{"type":"string"},{"type":"null"}]}},"required":["name"],"additionalProperties":False}},
    }
    out=adapt_openai_schema(schema)
    assert out is not None
    assert out["type"] == "object"
    assert out["required"] == ["name","nick"]
    assert out["additionalProperties"] is False
    assert "$defs" in out

def test_openai_adapter_rewrites_oneof_and_rejects_free_form_map():
    schema={"type":"object","properties":{"x":{"oneOf":[{"type":"string"},{"type":"integer"}]}},"additionalProperties":False}
    out=adapt_openai_schema(schema)
    assert out is not None and "anyOf" in out["properties"]["x"]
    assert adapt_openai_schema({"type":"object","additionalProperties":{"type":"string"}}) is None

def test_gemini_adapter_rewrites_oneof_and_collapses_ref_allof():
    schema={"type":"object","properties":{"x":{"oneOf":[{"allOf":[{"$ref":"#/$defs/X"}]}]}},"$defs":{"X":{"type":"string"}}}
    out=adapt_gemini_schema(schema)
    assert "anyOf" in out["properties"]["x"]
    assert out["properties"]["x"]["anyOf"][0] == {"$ref":"#/$defs/X"}
