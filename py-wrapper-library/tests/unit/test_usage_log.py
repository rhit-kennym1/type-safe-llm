from demo_ui.usage_log import RunRecord, UsageLog, summarize


def record(**overrides):
    base = dict(
        timestamp="2026-12-16T10:00:00Z", choice="enforced", provider="ollama",
        model="llama3.2:3b", mode="enforced", target="event", outcome="success",
        attempts=1, input_tokens=100, output_tokens=20, model_ms=900, wall_ms=1000,
    )
    base.update(overrides)
    return RunRecord(**base)


def test_record_writes_csv_and_markdown(tmp_path):
    log = UsageLog(tmp_path)
    log.record(record())
    log.record(record(outcome="failure", attempts=3, input_tokens=300, output_tokens=60, wall_ms=3000))

    assert log.csv_path.read_text(encoding="utf-8").startswith("timestamp,choice,provider")
    report = log.report_path.read_text(encoding="utf-8")
    assert "# Demo model usage" in report
    assert "| ollama | `llama3.2:3b` | enforced | 2 | 50% | 2.0 | 200 | 40 | 480 | 2.0 s | 3.0 s |" in report
    assert len(log.runs()) == 2


def test_summary_groups_by_provider_model_and_mode():
    rows = summarize([
        record(),
        record(mode="prompt only", choice="prompt-only"),
        record(provider="anthropic", model="claude-haiku-5-5"),
    ])
    assert [(r["provider"], r["mode"]) for r in rows] == [
        ("ollama", "enforced"), ("ollama", "prompt only"), ("anthropic", "enforced"),
    ]


def test_missing_tokens_are_left_blank(tmp_path):
    log = UsageLog(tmp_path)
    log.record(record(outcome="error", attempts=0, input_tokens=None, output_tokens=None))
    row = log.view()["summary"][0]
    assert row["avgInputTokens"] is None and row["totalTokens"] is None
    assert "| — |" in log.markdown()


def test_reset_and_empty_views(tmp_path):
    log = UsageLog(tmp_path)
    assert log.view()["summary"] == []
    assert log.csv_text().startswith("timestamp,")
    log.record(record())
    log.reset()
    assert not log.csv_path.exists() and log.runs() == []


def test_env_var_sets_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_USAGE_DIR", str(tmp_path / "x"))
    assert UsageLog().directory == tmp_path / "x"
