# Type-Safe LLM

Main flow:

    Application / UI / API
            |
            v
        TypedLLM
            |
            v
      Core Pipeline
    /      |       \
    Prompt   Provider   Validation
          |
          v
      Raw LLM Output
          |
          v
       Parse -> Validate
          |
    Valid? / \ Invalid?
          |     |
        Result Retry
                |
                +----> Provider again

## Running many documents

    from typedllm import RateLimitedProvider, TypedLLM, GenerationConfig
    from typedllm.providers.openai import OpenAICompatibleProvider   # pip install -e ".[openai]"

    provider = RateLimitedProvider(
        OpenAICompatibleProvider.from_environment(),   # OPENAI_MODEL / OPENAI_API_KEY
        max_concurrency=10,
    )
    llm = TypedLLM(provider, config=GenerationConfig(retry_strategy="fields"))
    results = await llm.generate_many(documents, schema, max_concurrency=10)
    # one GenerateResult or TypedLLMError per document, in input order

Wrap the provider in `CachingProvider(provider, directory="...")` to skip
requests that were already answered, for example when resuming a run.
Benchmarks and trade-offs: `../background-information/batch-speedup-investigation.md`.

## Providers

Every provider implements the same `complete()` contract, so swapping one for
another is a one-line change. API keys are read from environment variables:
never write them into code or commit them.

| Provider | Install extra | Class | Credentials |
|---|---|---|---|
| Ollama (local) | `.[ollama]` | `typedllm.providers.ollama.OllamaProvider` | none |
| Google Gemini | `.[gemini]` | `typedllm.providers.gemini.GeminiProvider` | `GEMINI_API_KEY` (or `GOOGLE_API_KEY`) |
| Anthropic Claude | `.[anthropic]` | `typedllm.providers.anthropic.AnthropicProvider` | `ANTHROPIC_API_KEY`, or `ant auth login` |
| OpenAI (ChatGPT models) | `.[openai]` | `typedllm.providers.openai.OpenAICompatibleProvider` | `OPENAI_API_KEY` |

    from typedllm import TypedLLM, TypedModel

    class Event(TypedModel):
        title: str
        date: str
        attendees: list[str]

    # Pick one:
    from typedllm.providers.ollama import OllamaProvider
    provider = OllamaProvider("llama3.2:3b")

    from typedllm.providers.gemini import GeminiProvider
    provider = GeminiProvider.from_environment()       # GEMINI_MODEL, default gemini-3.1-flash-lite

    from typedllm.providers.anthropic import AnthropicProvider
    provider = AnthropicProvider.from_environment()    # CLAUDE_MODEL, default claude-opus-5-5

    from typedllm.providers.openai import OpenAICompatibleProvider
    provider = OpenAICompatibleProvider.from_environment()   # OPENAI_MODEL, default gpt-5-mini

    result = await TypedLLM(provider).generate_typed("lunch friday with dana and luis", Event)
    print(result.data)

The hosted providers send the schema natively (`native_structured_output=True`
by default) so the model can only write JSON that fits it. The library still
parses and validates every answer and retries when one fails.

Notes for OpenAI (`OpenAICompatibleProvider`):

- Uses the Chat Completions API with a strict `json_schema` response format.
  Free-form maps (`dict[str, X]`) can't be strict, so for those the schema is
  left out and the prompt alone guides the model.
- The same class works with any OpenAI-compatible server (Groq, OpenRouter,
  Ollama's `/v1`, ...) through `base_url`, `api_key_env` and `provider_name`.
- A ChatGPT Plus/Pro subscription does not include API access; the API is
  billed separately at https://platform.openai.com.

Notes for Claude (`AnthropicProvider`):

- Uses the official `anthropic` SDK and its async client.
- The schema is sent as `output_config.format`. Claude rejects recursive
  schemas and free-form maps (`dict[str, X]`); for those the schema is left out
  and the prompt alone guides the model.
- `effort="low" | "medium" | "high" | "xhigh" | "max"` trades depth for speed
  and cost; `max_tokens` defaults to 16000.
- Server-side refusal fallback is on by default (`refusal_fallback=True`): if
  the model declines a request for policy reasons, the API retries it on a
  substitute model in the same call. A refusal that still stands raises
  `ProviderError`.
- A 429 raises `RateLimitError` with `retry_after`, so `RateLimitedProvider`
  works as it does for the other providers.

## Demo UI

The Python library includes the same six-step browser demo flow as the Kotlin
library: class -> generated schema -> prompt -> messages sent to the model ->
attempts/checks -> final typed result.

Install once, from `py-wrapper-library/`:

    pip install -e ".[demo]"

The **Examples** tab is scripted and needs no model. The **Live model** tab
lists one pair of choices per provider you have set up: "asked nicely" (fields
only described in the prompt) and "enforced" (schema also sent to the
provider). Commands below are PowerShell; on macOS/Linux use
`export NAME=value` instead of `$env:NAME = "value"`.

### 1. Ollama (local, free)

    ollama pull llama3.2:3b
    ollama serve            # skip if the Ollama app is already running
    typedllm-demo

Open `http://localhost:8080`, choose **Live model**, pick a class, pick
**Asked nicely** or **Enforced**, and press **Run**.

### 2. Gemini

Create a key at https://aistudio.google.com/apikey, then in the same terminal:

    $env:GEMINI_API_KEY = "<your key>"
    typedllm-demo

The Live model tab now also lists **Gemini, asked nicely** and **Gemini,
enforced**. Set `GEMINI_MODEL` to try another Gemini model.

### 3. Claude

Sign in once with the Anthropic CLI (`ant auth login`, opens a browser; no key
to copy), then tell the demo to show Claude:

    ant auth login
    $env:CLAUDE_MODEL = "claude-opus-5-5"
    typedllm-demo

Or use an API key from https://platform.claude.com/settings/keys:

    $env:ANTHROPIC_API_KEY = "<your key>"
    typedllm-demo

The Live model tab now also lists **Claude, asked nicely** and **Claude,
enforced**. `CLAUDE_MODEL` picks the model (default `claude-opus-5-5`; for
example `claude-sonnet-5-5` or `claude-haiku-5-5`).

### 4. OpenAI

Create a key at https://platform.openai.com/api-keys (API use is billed
separately from ChatGPT subscriptions), then:

    $env:OPENAI_API_KEY = "<your key>"
    typedllm-demo

The Live model tab now also lists **OpenAI, asked nicely** and **OpenAI,
enforced**. `OPENAI_MODEL` picks the model (default `gpt-5-mini`).

All providers can be set at once; the choices appear in the order Ollama,
Gemini, Claude, OpenAI. `$env:` variables last only for that terminal. To keep a key
between sessions, store it as a user environment variable
(`setx GEMINI_API_KEY "<your key>"`, then open a new terminal), never in a file
in this repository.

### Token usage and runtime

Each attempt in step 5 shows its own runtime and tokens, and step 6 shows the
totals for the whole run (model calls, tokens in/out, total runtime, and time
spent waiting on the model).

Every live run is also saved, with numbers and labels only: no prompts,
answers or keys. Section 7, **Usage by model**, shows one row per provider,
model and mode: runs, success rate, average tries, average tokens, total
tokens and average runtime. Runs that fail with a provider error are logged
too. The log is two files in `results/demo-usage/` (git-ignored):

- `runs.csv` - one row per run, for spreadsheets
- `report.md` - a Markdown summary, rewritten after every run

Both can be downloaded from section 7, and **Clear log** starts over. To keep
a log somewhere else, set `DEMO_USAGE_DIR`. To share results with the team,
copy `report.md` into `background-information/`.

Token counts come from each provider's response; Ollama reports them through
its OpenAI-compatible endpoint. Scripted examples are not logged.

### Environment variables

- `LIVE_MODEL` - default local model (`llama3.2:3b`)
- `LIVE_PROMPT_ONLY_MODEL` - model used by "Asked nicely"
- `LIVE_ENFORCED_MODEL` - model used by "Enforced"
- `LIVE_BASE_URL` - OpenAI-compatible base URL (`http://localhost:11434/v1`)
- `LIVE_API_KEY` - API key for that endpoint; defaults to `ollama`
- `GEMINI_API_KEY` / `GOOGLE_API_KEY` - adds the Gemini choices
- `GEMINI_MODEL` - Gemini model (`gemini-3.1-flash-lite`)
- `ANTHROPIC_API_KEY` - adds the Claude choices
- `CLAUDE_MODEL` - Claude model (`claude-opus-5-5`); setting it also adds the
  Claude choices when you signed in with `ant auth login` instead of a key
- `OPENAI_API_KEY` - adds the OpenAI choices
- `OPENAI_MODEL` - OpenAI model (`gpt-5-mini`)
- `DEMO_USAGE_DIR` - where the usage log is saved (`results/demo-usage/`)
- `PORT` - demo server port; defaults to `8080`
