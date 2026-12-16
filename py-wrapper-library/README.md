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
        OpenAICompatibleProvider("gpt-4o-mini"),   # reads OPENAI_API_KEY
        max_concurrency=10,
    )
    llm = TypedLLM(provider, config=GenerationConfig(retry_strategy="fields"))
    results = await llm.generate_many(documents, schema, max_concurrency=10)
    # one GenerateResult or TypedLLMError per document, in input order

Wrap the provider in `CachingProvider(provider, directory="...")` to skip
requests that were already answered, for example when resuming a run.
Benchmarks and trade-offs: `../background-information/batch-speedup-investigation.md`.

## Demo UI

The Python library includes the same six-step browser demo flow as the Kotlin
library: class -> generated schema -> prompt -> messages sent to the model ->
attempts/checks -> final typed result.

Install the demo dependencies:

    pip install -e ".[demo]"

Run the demo:

    typedllm-demo

or:

    python -m demo_ui.app

Then open `http://localhost:8080`.

The **Examples** tab is fully scripted and does not require an LLM. The **Live
model** tab defaults to Ollama's OpenAI-compatible endpoint at
`http://localhost:11434/v1` and model `llama3.2:3b`.

For local Ollama:

    ollama serve
    ollama pull llama3.2:3b

Optional environment variables:

- `LIVE_MODEL` - default local model
- `LIVE_PROMPT_ONLY_MODEL` - model used by "Asked nicely"
- `LIVE_ENFORCED_MODEL` - model used by "Enforced"
- `LIVE_BASE_URL` - OpenAI-compatible base URL
- `LIVE_API_KEY` - API key for that endpoint; defaults to `ollama`
- `GEMINI_API_KEY` - adds native Gemini choices to the Live model tab
- `GEMINI_MODEL` - Gemini model name
- `PORT` - demo server port; defaults to `8080`
