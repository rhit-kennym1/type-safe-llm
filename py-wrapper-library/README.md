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
