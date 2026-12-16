"""Token usage and runtime log for live demo runs.

Every live run is appended to ``runs.csv`` and a Markdown report,
``report.md``, is rewritten from it with one summary row per provider, model
and mode, plus the most recent runs. Both files live in
``py-wrapper-library/results/demo-usage/`` (git-ignored) unless
``DEMO_USAGE_DIR`` points elsewhere.

Only numbers and labels are stored: no prompts, answers or API keys.
"""
from __future__ import annotations

import csv
import io
import os
import threading
from collections import OrderedDict
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_DIR = Path(__file__).resolve().parent.parent / "results" / "demo-usage"
RECENT_ROWS = 20


@dataclass(frozen=True, slots=True)
class RunRecord:
    timestamp: str
    choice: str
    provider: str
    model: str
    mode: str            # "enforced" or "prompt only"
    target: str
    outcome: str         # success, incomplete, unverified, failure, error
    attempts: int
    input_tokens: int | None
    output_tokens: int | None
    model_ms: int        # time spent waiting on the model, summed over calls
    wall_ms: int         # whole run, including validation and retries

    @property
    def total_tokens(self) -> int | None:
        if self.input_tokens is None and self.output_tokens is None:
            return None
        return (self.input_tokens or 0) + (self.output_tokens or 0)


_COLUMNS = [f.name for f in fields(RunRecord)]


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class UsageLog:
    def __init__(self, directory: str | Path | None = None) -> None:
        env = os.getenv("DEMO_USAGE_DIR")
        self.directory = Path(directory or env or DEFAULT_DIR)
        self._lock = threading.Lock()

    @property
    def csv_path(self) -> Path:
        return self.directory / "runs.csv"

    @property
    def report_path(self) -> Path:
        return self.directory / "report.md"

    def record(self, run: RunRecord) -> None:
        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            new_file = not self.csv_path.is_file()
            with self.csv_path.open("a", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=_COLUMNS)
                if new_file:
                    writer.writeheader()
                writer.writerow({k: ("" if v is None else v) for k, v in asdict(run).items()})
            self.report_path.write_text(render_markdown(self._read()), encoding="utf-8")

    def runs(self) -> list[RunRecord]:
        with self._lock:
            return self._read()

    def reset(self) -> None:
        with self._lock:
            for path in (self.csv_path, self.report_path):
                path.unlink(missing_ok=True)

    def csv_text(self) -> str:
        with self._lock:
            if self.csv_path.is_file():
                return self.csv_path.read_text(encoding="utf-8")
        buffer = io.StringIO()
        csv.writer(buffer).writerow(_COLUMNS)
        return buffer.getvalue()

    def markdown(self) -> str:
        return render_markdown(self.runs())

    def view(self) -> dict[str, Any]:
        runs = self.runs()
        return {
            "summary": summarize(runs),
            "recent": [_run_view(run) for run in reversed(runs[-RECENT_ROWS:])],
            "directory": str(self.directory),
        }

    def _read(self) -> list[RunRecord]:
        if not self.csv_path.is_file():
            return []
        with self.csv_path.open(newline="", encoding="utf-8") as handle:
            return [r for r in (_parse(row) for row in csv.DictReader(handle)) if r is not None]


def summarize(runs: list[RunRecord]) -> list[dict[str, Any]]:
    groups: "OrderedDict[tuple[str, str, str], list[RunRecord]]" = OrderedDict()
    for run in runs:
        groups.setdefault((run.provider, run.model, run.mode), []).append(run)

    summary = []
    for (provider, model, mode), items in groups.items():
        count = len(items)
        succeeded = sum(1 for r in items if r.outcome == "success")
        inputs = [r.input_tokens for r in items if r.input_tokens is not None]
        outputs = [r.output_tokens for r in items if r.output_tokens is not None]
        summary.append({
            "provider": provider,
            "model": model,
            "mode": mode,
            "runs": count,
            "successes": succeeded,
            "successRate": succeeded / count,
            "avgAttempts": sum(r.attempts for r in items) / count,
            "avgInputTokens": sum(inputs) / len(inputs) if inputs else None,
            "avgOutputTokens": sum(outputs) / len(outputs) if outputs else None,
            "totalTokens": (sum(inputs) + sum(outputs)) if (inputs or outputs) else None,
            "avgWallMs": sum(r.wall_ms for r in items) / count,
            "maxWallMs": max(r.wall_ms for r in items),
        })
    return summary


def render_markdown(runs: list[RunRecord]) -> str:
    lines = [
        "# Demo model usage",
        "",
        f"Generated {now_utc()} from {len(runs)} live run(s). "
        "Tokens are as reported by each provider; runtime is the whole run, "
        "including validation and retries.",
        "",
        "## By model",
        "",
    ]
    summary = summarize(runs)
    if not summary:
        lines.append("No live runs yet.")
    else:
        lines += [
            "| Provider | Model | Mode | Runs | Success | Avg tries | Avg tokens in | Avg tokens out | Total tokens | Avg runtime | Max runtime |",
            "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for row in summary:
            lines.append(
                f"| {row['provider']} | `{row['model']}` | {row['mode']} | {row['runs']} "
                f"| {row['successRate']:.0%} | {row['avgAttempts']:.1f} "
                f"| {_num(row['avgInputTokens'])} | {_num(row['avgOutputTokens'])} "
                f"| {_num(row['totalTokens'])} | {_secs(row['avgWallMs'])} | {_secs(row['maxWallMs'])} |"
            )

    if runs:
        lines += [
            "",
            f"## Most recent runs (up to {RECENT_ROWS})",
            "",
            "| Time (UTC) | Provider | Model | Mode | Class | Outcome | Tries | Tokens in | Tokens out | Runtime |",
            "|---|---|---|---|---|---|---:|---:|---:|---:|",
        ]
        for run in reversed(runs[-RECENT_ROWS:]):
            lines.append(
                f"| {run.timestamp} | {run.provider} | `{run.model}` | {run.mode} | {run.target} "
                f"| {run.outcome} | {run.attempts} | {_num(run.input_tokens)} "
                f"| {_num(run.output_tokens)} | {_secs(run.wall_ms)} |"
            )
    return "\n".join(lines) + "\n"


def _run_view(run: RunRecord) -> dict[str, Any]:
    view = asdict(run)
    view["total_tokens"] = run.total_tokens
    return view


def _parse(row: dict[str, str]) -> RunRecord | None:
    try:
        return RunRecord(
            timestamp=row["timestamp"],
            choice=row["choice"],
            provider=row["provider"],
            model=row["model"],
            mode=row["mode"],
            target=row["target"],
            outcome=row["outcome"],
            attempts=int(row["attempts"]),
            input_tokens=_opt_int(row.get("input_tokens")),
            output_tokens=_opt_int(row.get("output_tokens")),
            model_ms=int(row["model_ms"]),
            wall_ms=int(row["wall_ms"]),
        )
    except (KeyError, ValueError, TypeError):
        return None  # skip a damaged line rather than break the report


def _opt_int(value: str | None) -> int | None:
    return int(value) if value not in (None, "") else None


def _num(value: float | int | None) -> str:
    return "—" if value is None else f"{round(value):,}"


def _secs(ms: float) -> str:
    return f"{ms / 1000:.1f} s"


__all__ = ["RunRecord", "UsageLog", "render_markdown", "summarize"]
