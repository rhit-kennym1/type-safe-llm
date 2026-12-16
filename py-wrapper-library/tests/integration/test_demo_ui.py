from fastapi.testclient import TestClient

from demo_ui.app import create_app
from demo_ui.service import LiveConfig, LiveModel


def client() -> TestClient:
    live = LiveConfig(
        base_url="http://localhost:11434/v1",
        api_key="ollama",
        models=(
            LiveModel(
                id="prompt-only",
                label="Asked nicely",
                description="Prompt only",
                model="llama3.2:3b",
                enforce_schema=False,
            ),
            LiveModel(
                id="enforced",
                label="Enforced",
                description="Native schema",
                model="llama3.2:3b",
                enforce_schema=True,
            ),
        ),
    )
    return TestClient(create_app(live))


def test_demo_serves_same_six_step_frontend():
    response = client().get("/")
    assert response.status_code == 200
    assert "The class the developer wrote" in response.text
    assert "The JSON Schema the library generates from it" in response.text
    assert "What the model receives" in response.text
    assert "Answers and checks" in response.text
    assert "What the program gets" in response.text


def test_targets_include_recursive_and_polymorphic_models():
    response = client().get("/api/targets")
    assert response.status_code == 200
    targets = {target["id"]: target for target in response.json()}
    assert set(targets) == {"event", "contract", "thread", "order"}
    assert "$defs" in targets["thread"]["schema"]
    payment = targets["order"]["schema"]["properties"]["payment"]
    assert "oneOf" in payment


def test_scripted_retry_scenario_uses_real_python_library():
    response = client().post("/api/scenarios/self-correction/run")
    assert response.status_code == 200
    result = response.json()
    assert result["outcome"]["type"] == "success"
    assert len(result["attempts"]) == 3
    assert result["attempts"][0]["accepted"] is False
    assert result["attempts"][1]["accepted"] is False
    assert result["attempts"][2]["accepted"] is True
    assert result["attempts"][0]["sent"][0]["role"] == "system"


def test_yaml_scripted_scenario_runs_through_yaml_adapter():
    response = client().post("/api/scenarios/yaml/run")
    assert response.status_code == 200
    result = response.json()
    assert result["format"] == "YAML"
    assert result["outcome"]["type"] == "success"
    assert len(result["attempts"]) == 2


def test_live_models_match_kotlin_demo_choices():
    response = client().get("/api/live/models")
    assert response.status_code == 200
    models = response.json()
    assert [model["id"] for model in models] == ["prompt-only", "enforced"]


_PROVIDER_ENV = (
    "GEMINI_API_KEY", "GOOGLE_API_KEY", "GEMINI_MODEL",
    "ANTHROPIC_API_KEY", "CLAUDE_MODEL",
    "OPENAI_API_KEY", "OPENAI_MODEL",
)


def _clear_provider_env(monkeypatch):
    for name in _PROVIDER_ENV:
        monkeypatch.delenv(name, raising=False)


def test_environment_without_keys_lists_only_local_models(monkeypatch):
    _clear_provider_env(monkeypatch)
    ids = [m.id for m in LiveConfig.from_environment().models]
    assert ids == ["prompt-only", "enforced"]


def test_environment_with_keys_adds_gemini_then_claude(monkeypatch):
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "g-test")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a-test")
    live = LiveConfig.from_environment()
    assert [m.id for m in live.models] == [
        "prompt-only", "enforced",
        "gemini-prompt-only", "gemini-enforced",
        "claude-prompt-only", "claude-enforced",
    ]
    claude = {m.id: m for m in live.models}["claude-enforced"]
    assert claude.backend == "anthropic"
    assert claude.model == "claude-opus-5-5"
    assert claude.enforce_schema is True


def test_claude_model_env_enables_claude_without_a_key(monkeypatch):
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("CLAUDE_MODEL", "claude-haiku-5-5")
    models = {m.id: m for m in LiveConfig.from_environment().models}
    assert models["claude-prompt-only"].model == "claude-haiku-5-5"


def test_google_api_key_also_enables_gemini(monkeypatch):
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("GOOGLE_API_KEY", "g-test")
    ids = [m.id for m in LiveConfig.from_environment().models]
    assert "gemini-enforced" in ids


def test_live_models_endpoint_never_returns_keys(monkeypatch):
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "g-secret-value")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a-secret-value")
    response = TestClient(create_app(LiveConfig.from_environment())).get("/api/live/models")
    assert response.status_code == 200
    assert "secret-value" not in response.text


def test_live_run_with_claude_end_to_end(monkeypatch):
    import json

    import pytest

    anthropic = pytest.importorskip("anthropic")
    httpx2 = pytest.importorskip("httpx2")
    from typedllm.providers.anthropic import AnthropicProvider

    sent = {}

    def handler(request):
        sent["body"] = json.loads(request.content)
        answer = '{"title":"capstone sync","date":"friday oct 30","location":"moench hall F-217","attendees":["dana","luis","priya"]}'
        return httpx2.Response(200, json={
            "id": "msg_test", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
            "content": [{"type": "text", "text": answer}],
            "stop_reason": "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": 100, "output_tokens": 40},
        })

    mock_client = anthropic.AsyncAnthropic(
        api_key="test", max_retries=0,
        http_client=anthropic.DefaultAsyncHttpxClient(transport=httpx2.MockTransport(handler)),
    )

    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    live = LiveConfig.from_environment()

    def provider_for(model):
        return AnthropicProvider(model.model, client=mock_client, native_structured_output=model.enforce_schema)

    monkeypatch.setattr(LiveConfig, "provider_for", lambda self, model: provider_for(model))
    response = TestClient(create_app(live)).post(
        "/api/live/run",
        json={"prompt": "Extract the event: capstone sync friday", "modelId": "claude-enforced", "targetId": "event"},
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["outcome"]["type"] == "success"
    assert result["model"] == "claude-opus-5-5"
    assert result["enforced"] is True
    assert sent["body"]["output_config"]["format"]["type"] == "json_schema"


def test_openai_key_adds_openai_choices_last(monkeypatch):
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "g-test")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a-test")
    monkeypatch.setenv("OPENAI_API_KEY", "o-test")
    live = LiveConfig.from_environment()
    assert [m.id for m in live.models][-2:] == ["openai-prompt-only", "openai-enforced"]
    enforced = {m.id: m for m in live.models}["openai-enforced"]
    assert (enforced.backend, enforced.model, enforced.enforce_schema) == ("openai", "gpt-5-mini", True)

    monkeypatch.setenv("OPENAI_MODEL", "gpt-custom")
    assert {m.id: m for m in LiveConfig.from_environment().models}["openai-prompt-only"].model == "gpt-custom"


def test_openai_provider_for_uses_openai_endpoint_and_key(monkeypatch):
    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("OPENAI_API_KEY", "o-test")
    live = LiveConfig.from_environment()
    models = {m.id: m for m in live.models}
    enforced = live.provider_for(models["openai-enforced"])
    prompt_only = live.provider_for(models["openai-prompt-only"])
    assert enforced._url == "https://api.openai.com/v1/chat/completions"
    assert enforced._headers["Authorization"] == "Bearer o-test"
    assert enforced.provider_name == "openai"
    assert enforced.response_format == "json_schema"
    assert prompt_only.response_format is None


def test_live_run_with_openai_end_to_end(monkeypatch):
    import json

    import httpx

    from typedllm.providers.openai import OpenAICompatibleProvider

    sent = {}

    def handler(request):
        sent["auth"] = request.headers["authorization"]
        sent["body"] = json.loads(request.content)
        answer = '{"title":"capstone sync","date":"friday oct 30","location":null,"attendees":["dana","luis","priya"]}'
        return httpx.Response(200, json={
            "model": "gpt-5-mini-2026",
            "choices": [{"message": {"role": "assistant", "content": answer}}],
            "usage": {"prompt_tokens": 90, "completion_tokens": 30},
        })

    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("OPENAI_API_KEY", "o-test")
    live = LiveConfig.from_environment()

    def provider_for(self, model):
        return OpenAICompatibleProvider(
            model.model, api_key="o-test",
            response_format="json_schema" if model.enforce_schema else None,
            client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )

    monkeypatch.setattr(LiveConfig, "provider_for", provider_for)
    response = TestClient(create_app(live)).post(
        "/api/live/run",
        json={"prompt": "Extract the event: capstone sync friday", "modelId": "openai-enforced", "targetId": "event"},
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["outcome"]["type"] == "success"
    assert result["model"] == "gpt-5-mini"
    assert sent["auth"] == "Bearer o-test"
    assert sent["body"]["response_format"]["json_schema"]["strict"] is True


def _fake_openai_live(monkeypatch, handler):
    import httpx

    from typedllm.providers.openai import OpenAICompatibleProvider

    _clear_provider_env(monkeypatch)
    monkeypatch.setenv("OPENAI_API_KEY", "o-test")
    live = LiveConfig.from_environment()

    def provider_for(self, model):
        return OpenAICompatibleProvider(
            model.model, api_key="o-test",
            response_format="json_schema" if model.enforce_schema else None,
            client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )

    monkeypatch.setattr(LiveConfig, "provider_for", provider_for)
    return TestClient(create_app(live))


def test_live_run_reports_usage_and_logs_it(monkeypatch):
    import httpx

    answers = iter([
        '{"title": "sync"}',  # missing fields: rejected, retried
        '{"title":"sync","date":"fri","location":null,"attendees":["dana"]}',
    ])

    def handler(request):
        return httpx.Response(200, json={
            "model": "gpt-5-mini",
            "choices": [{"message": {"role": "assistant", "content": next(answers)}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 10},
        })

    client = _fake_openai_live(monkeypatch, handler)
    assert client.get("/api/usage").json()["summary"] == []

    result = client.post(
        "/api/live/run",
        json={"prompt": "sync friday with dana", "modelId": "openai-enforced", "targetId": "event"},
    ).json()
    usage = result["usage"]
    assert usage["calls"] == 2
    assert (usage["inputTokens"], usage["outputTokens"]) == (200, 20)
    assert usage["wallMs"] >= usage["modelMs"] >= 0

    logged = client.get("/api/usage").json()
    row = logged["summary"][0]
    assert (row["provider"], row["model"], row["mode"], row["runs"]) == ("openai", "gpt-5-mini", "enforced", 1)
    assert row["totalTokens"] == 220
    assert logged["recent"][0]["outcome"] == "success"
    assert "sync friday" not in client.get("/api/usage/runs.csv").text  # prompts are never stored

    report = client.get("/api/usage/report.md")
    assert report.status_code == 200
    assert "| openai | `gpt-5-mini` | enforced | 1 | 100% | 2.0 | 200 | 20 | 220 |" in report.text

    assert client.post("/api/usage/reset").json()["summary"] == []


def test_provider_errors_are_logged(monkeypatch):
    import httpx

    client = _fake_openai_live(monkeypatch, lambda request: httpx.Response(401, text="bad key"))
    response = client.post(
        "/api/live/run",
        json={"prompt": "x", "modelId": "openai-prompt-only", "targetId": "event"},
    )
    assert response.status_code == 502
    recent = client.get("/api/usage").json()["recent"]
    assert recent[0]["outcome"] == "error" and recent[0]["mode"] == "prompt only"


def test_scripted_examples_are_not_logged():
    c = client()
    c.post("/api/scenarios/self-correction/run")
    assert c.get("/api/usage").json()["summary"] == []


def test_page_has_usage_section():
    html = client().get("/").text
    assert "Usage by model" in html and "/api/usage/report.md" in html
