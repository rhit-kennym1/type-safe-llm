from fastapi.testclient import TestClient

from api.app import ProviderSpec, create_app
from typedllm import FakeProvider

SCHEMA = {
    "type": "object",
    "properties": {"name": {"type": "string"}, "age": {"type": "integer"}},
    "required": ["name", "age"],
    "additionalProperties": False,
}


def client(*responses: str, token: str | None = None) -> TestClient:
    fake = FakeProvider(*responses)
    specs = {"fake": ProviderSpec("fake", "fake-model", lambda _model: fake)}
    return TestClient(create_app(specs, api_token=token))


def test_returns_validated_data():
    response = client('{"name": "Ada", "age": 36}').post(
        "/v1/generate", json={"prompt": "Ada is 36.", "schema": SCHEMA}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["data"] == {"name": "Ada", "age": 36}
    assert len(body["attempts"]) == 1


def test_retries_then_succeeds():
    response = client('{"name": "Ada"}', '{"name": "Ada", "age": 36}').post(
        "/v1/generate", json={"prompt": "Ada is 36.", "schema": SCHEMA}
    )
    body = response.json()
    assert response.status_code == 200
    assert [a["succeeded"] for a in body["attempts"]] == [False, True]


def test_all_attempts_fail_returns_422_with_attempts():
    response = client('{"name": "Ada"}', '{"name": "Ada"}').post(
        "/v1/generate", json={"prompt": "Ada.", "schema": SCHEMA, "max_attempts": 2}
    )
    assert response.status_code == 422
    body = response.json()
    assert body["ok"] is False
    assert len(body["attempts"]) == 2
    assert body["attempts"][0]["errors"]


def test_yaml_format():
    response = client("name: Ada\nage: 36\n").post(
        "/v1/generate", json={"prompt": "Ada is 36.", "schema": SCHEMA, "format": "yaml"}
    )
    assert response.status_code == 200
    assert response.json()["data"] == {"name": "Ada", "age": 36}


def test_unknown_format_and_provider_are_400():
    c = client("{}")
    assert c.post("/v1/generate", json={"prompt": "x", "schema": SCHEMA, "format": "toml"}).status_code == 400
    assert c.post("/v1/generate", json={"prompt": "x", "schema": SCHEMA, "provider": "nope"}).status_code == 400


def test_token_required_when_set():
    c = client('{"name": "Ada", "age": 36}', token="secret")
    body = {"prompt": "Ada is 36.", "schema": SCHEMA}
    assert c.post("/v1/generate", json=body).status_code == 401
    assert c.post("/v1/generate", json=body, headers={"Authorization": "Bearer secret"}).status_code == 200
    assert c.get("/health").status_code == 200


def test_lists_formats_and_providers():
    c = client("{}")
    assert "json" in c.get("/v1/formats").json()
    assert c.get("/v1/providers").json() == [{"name": "fake", "default_model": "fake-model"}]
