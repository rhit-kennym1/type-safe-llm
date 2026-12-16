# API Layer

The API should be a thin adapter around TypedLLM.
It should not contain separate validation/retry logic.

## Run

```bash
pip install -e ".[demo,gemini,openai]"
export GEMINI_API_KEY=...            # and/or OPENAI_API_KEY (+ OPENAI_BASE_URL)
export TYPEDLLM_API_TOKEN=pick-one   # optional; required on any shared network
python -m uvicorn api.app:app --host 0.0.0.0 --port 8000
```

Interactive docs (try requests in the browser): `http://<host>:8000/docs`.
On the HPC cluster, use `deploy/hpc/` instead (`SERVER=api` in `hpc.env`).

## Endpoints

| Method | Path | What it does |
|---|---|---|
| `POST` | `/v1/generate` | Prompt + JSON Schema in, validated data out |
| `GET` | `/v1/providers` | Providers configured on the server, with default models |
| `GET` | `/v1/formats` | Output formats the library supports (`json`, `yaml`, ...) |
| `GET` | `/health` | Liveness check; needs no token |

## Example

```bash
curl -X POST http://<host>:8000/v1/generate \
  -H "Authorization: Bearer $TYPEDLLM_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "prompt": "Extract the person: Ada Lovelace was born in 1815.",
    "schema": {
      "type": "object",
      "properties": {"name": {"type": "string"}, "born": {"type": "integer"}},
      "required": ["name", "born"],
      "additionalProperties": false
    },
    "format": "yaml",
    "provider": "gemini",
    "max_attempts": 3
  }'
```

Request fields: `prompt` and `schema` are required. `format` (default `json`), `provider` (default: the first configured), `model`, `max_attempts` (1–5, default 3) and `retry_strategy` (`full` or `fields`) are optional.

## Responses

| Status | Meaning | Body |
|---|---|---|
| 200 | Valid output | `{"ok": true, "data": {...}, "attempts": [...], "provider", "model", "format"}` |
| 422 | Every attempt failed validation | `{"ok": false, "error": "...", "attempts": [...]}`; each attempt lists its errors and raw output |
| 400 | Bad request: unknown format or provider, invalid schema, empty prompt | `{"detail": "..."}` |
| 401 | Missing or wrong token | `{"detail": "..."}` |
| 429 / 502 | Provider rate limit / provider failure | `{"detail": "..."}` |

API keys for the model providers stay on the server; callers never send them.
