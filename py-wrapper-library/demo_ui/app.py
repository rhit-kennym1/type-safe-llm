"""Run the Python demo UI.

Usage after installing the demo extra:

    pip install -e ".[demo]"
    python -m demo_ui.app

or:

    typedllm-demo

The page mirrors the Kotlin demo UI and defaults to an Ollama OpenAI-compatible
endpoint at http://localhost:11434/v1.
"""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from typedllm import ProviderError, Safeguards

from .service import DemoService, LiveConfig

MAX_PROMPT_CHARS = 4_000
STATIC_DIR = Path(__file__).with_name("static")


class SafeguardsRequest(BaseModel):
    allowMissing: bool = False
    requireEvidence: bool = False
    targetedRetry: bool = False
    crossCheck: bool = False

    def to_library(self) -> Safeguards:
        return Safeguards(
            allow_missing=self.allowMissing,
            require_evidence=self.requireEvidence,
            targeted_retry=self.targetedRetry,
            cross_check=self.crossCheck,
        )


class LiveRunRequest(BaseModel):
    prompt: str
    modelId: str
    targetId: str = "event"
    safeguards: SafeguardsRequest = Field(default_factory=SafeguardsRequest)


def create_app(live: LiveConfig | None = None) -> FastAPI:
    service = DemoService(live)
    app = FastAPI(title="typed-llm demo", docs_url=None, redoc_url=None)

    @app.get("/api/target")
    async def default_target() -> dict:
        return service.targets()[0]

    @app.get("/api/targets")
    async def targets() -> list[dict]:
        return service.targets()

    @app.get("/api/scenarios")
    async def scenarios() -> list[dict]:
        return service.scenarios()

    @app.post("/api/scenarios/{scenario_id}/run")
    async def run_scenario(scenario_id: str) -> dict:
        result = await service.run_scenario(scenario_id)
        if result is None:
            raise HTTPException(status_code=404, detail="Scenario not found")
        return result

    @app.get("/api/live/models")
    async def live_models() -> list[dict]:
        return service.live_models()

    @app.post("/api/live/run")
    async def run_live(request: LiveRunRequest) -> dict:
        prompt = request.prompt.strip()
        if not prompt or len(prompt) > MAX_PROMPT_CHARS:
            return JSONResponse(
                status_code=400,
                content={"error": f"Enter a prompt under {MAX_PROMPT_CHARS} characters."},
            )
        if not service.has_target(request.targetId):
            return JSONResponse(
                status_code=400,
                content={"error": f"Unknown class '{request.targetId}'."},
            )
        try:
            result = await service.run_live(
                prompt=prompt,
                model_id=request.modelId,
                target_id=request.targetId,
                safeguards=request.safeguards.to_library(),
            )
        except ProviderError as exc:
            return JSONResponse(status_code=502, content={"error": str(exc)})
        if result is None:
            return JSONResponse(status_code=404, content={"error": "Unknown model or class."})
        return result

    @app.get("/api/usage")
    async def usage() -> dict:
        return service.usage_log.view()

    @app.get("/api/usage/report.md")
    async def usage_report() -> PlainTextResponse:
        return PlainTextResponse(
            service.usage_log.markdown(),
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="demo-usage-report.md"'},
        )

    @app.get("/api/usage/runs.csv")
    async def usage_csv() -> PlainTextResponse:
        return PlainTextResponse(
            service.usage_log.csv_text(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="demo-usage-runs.csv"'},
        )

    @app.post("/api/usage/reset")
    async def usage_reset() -> dict:
        service.usage_log.reset()
        return service.usage_log.view()

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    # Mount after API routes so /api/* always wins.
    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
    return app


app = create_app()


def main() -> None:
    import uvicorn

    port = int(os.getenv("PORT", "8080"))
    print(f"typed-llm demo running at http://localhost:{port}")
    uvicorn.run("demo_ui.app:app", host="127.0.0.1", port=port, reload=False)


if __name__ == "__main__":
    main()
