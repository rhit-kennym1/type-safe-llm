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
