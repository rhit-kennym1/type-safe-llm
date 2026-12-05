# Speeding up multi-document runs: investigation

2026-12-05

## Summary

Running documents concurrently is the main speedup: 7.3x faster on 25 documents at 10 at a time in simulation, at the same cost and accuracy. Every criterion has an answer and working code in the Python library. The baseline was measured on a local model (llama3.2 on Ollama): 117.3 s for 25 documents, 4.69 s each. Full local results are in [local-model-benchmark-results.md](local-model-benchmark-results.md). That machine runs one request at a time, so the concurrency, field-retry and rate-limit figures below still come from a simulated hosted model.

| Acceptance criterion | Status | Answer |
| --- | --- | --- |
| Starting benchmark on one hosted model | Done (local model) | llama3.2 on Ollama: 117.3 s total, 4.69 s per document. A cloud-hosted run is still open |
| Where the majority of the time is spent | Done | Measured: 99.99% waiting on the model, mostly generating output (~40 tokens/s). Local parsing and validation: 0.4 ms per document |
| Concurrent calls | Done (simulated) | Adopt. `generate_many`: 7.3x faster at 10 concurrent |
| Provider batch APIs (pricing) | Done | Defer. 50% cheaper at OpenAI, Anthropic and Gemini, but results take up to 24 hours and each retry round is another batch |
| Keep fields that pass between retries | Done (simulated) | Adopt as an option. 21% fewer output tokens, 16% faster |
| Caching to skip repeated requests | Done (simulated) | Adopt as an option. Repeat runs take 0.03 s instead of 8.8 s |
| Provider rate-limit handling for large batches | Done (simulated) | Against a limit below demand, 25/25 documents succeed instead of 15/25 |

## Starting benchmark

The baseline runs 25 invoice documents one after another and records time per document and total time. It was measured on a local model; per-document times are in [local-model-benchmark-results.md](local-model-benchmark-results.md). A cloud-hosted run is still open.

**Method.** The documents are synthetic invoices of 2–5 line items each, with a known correct answer, so every run also checks accuracy. Each is extracted into a 7-field JSON Schema (vendor, invoice number, date, currency, total, line items, payment terms). The model runs at temperature 0 and gets up to 3 attempts per document.

**To run it on a hosted model** (from `py-wrapper-library`):

```powershell
pip install -e ".[openai,dev]"
$env:OPENAI_API_KEY = "sk-..."
python scripts/benchmark_documents.py --provider openai --model gpt-4o-mini --experiments baseline
```

Any OpenAI-compatible endpoint also works, including Gemini, through `--base-url` and `--api-key-env`. Results print as a table and are saved as JSON in `benchmark_output/`. Leave off `--experiments baseline` to run every approach below in the same go.

| Run | Model | Docs | Total (s) | Per doc (s) | Requests | Retries | Output tokens | Correct |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Local baseline (measured) | llama3.2 on Ollama, laptop GPU | 25 | 117.3 | 4.69 | 25 | 0 | 4,629 | 23/25 |
| Cloud-hosted baseline | (to fill in) | 25 | | | | | | |
| Simulated baseline | simulated hosted model | 25 | 63.9 | 2.56 | 32 | 7 | 3,633 | 25/25 |

The simulated model takes 0.6 s to the first token, then generates 80 output tokens a second, with ±25% random variation. Every fourth document's first answer has a wrong type for `total`, forcing a retry. These are stand-in numbers, not a measurement of a real provider.

## Where the time is spent

Almost all of a document's time is spent waiting on the model. Measured on the local model, the model call is 99.99% of each document's time and local work is 0.4 ms per document. Output length explains 94% of the variation in document time: the model writes about 40 tokens a second.

The pipeline now records provider time separately from local parsing and validation (a new `provider_duration_ms` on each attempt). The benchmark splits each document's time three ways: provider, local work, and overhead such as waiting for a free slot.

Local costs measured in this repository, with the invoice schema on Python 3.11:

| Step | Time per call |
| --- | --- |
| Parsing the JSON answer | 0.006 ms |
| Validating the answer against the schema | 0.09 ms |
| Checking the schema itself is valid | 3.4 ms before the fix; cached now |

The schema check was the one local cost worth fixing. It ran at least twice per document and made up 97% of local CPU time. It also paused every other document while it ran, because concurrent documents share one thread. It is now cached, which brought a 25-document run with all answers cached down from 0.53 s to 0.03 s.

Inside a provider call, time is roughly the wait for the first token plus the output length divided by generation speed. Output tokens are the costly part, which is why resending only failed fields helps (see below). Retries also add whole calls: 7 of the 25 simulated documents needed a second attempt, making 32 requests in total.

## Comparing approaches to speed up

Concurrency gives the biggest gain. Field retries and caching help in narrower cases, and batch APIs trade speed for a 50% lower price.

| Approach | Speed effect | Cost effect | Accuracy | Effort | Recommendation |
| --- | --- | --- | --- | --- | --- |
| Concurrent calls | Up to about N×, until rate limits | None | Unchanged | Low | Adopt |
| Provider batch APIs | Slower: up to 24 h per round | 50% cheaper | Unchanged | High | Defer to offline jobs |
| Keep fields that pass between retries | Fewer output tokens on retries | Lower | Unchanged: final result still checked against full schema | Medium | Adopt as an option |
| Caching repeated requests | Instant on repeats, none on first run | Repeats are free | Unchanged for identical requests | Low | Adopt as an option |

Simulated results, 25 invoices (simulated hosted model, not a real provider):

| Approach | Total (s) | Documents per minute | Speedup | Output tokens | Correct |
| --- | --- | --- | --- | --- | --- |
| One at a time (baseline) | 63.9 | 23.5 | 1.0x | 3,633 | 25/25 |
| One at a time, field retries | 53.5 | 28.0 | 1.2x | 2,865 | 25/25 |
| Concurrent, 2 at a time | 35.0 | 42.9 | 1.8x | 3,633 | 25/25 |
| Concurrent, 5 at a time | 15.8 | 94.7 | 4.0x | 3,633 | 25/25 |
| Concurrent, 10 at a time | 8.7 | 172.3 | 7.3x | 3,633 | 25/25 |
| Concurrent 10 + cache, first run | 8.8 | 170.4 | 7.3x | 3,633 | 25/25 |
| Concurrent 10 + cache, repeat run | 0.03 | — | — | 0 | 25/25 |

Adding a cache costs nothing on a first run: it matches plain concurrency. Field retries help a little even without concurrency.

### Concurrent calls

`TypedLLM.generate_many(prompts, schema, max_concurrency=N)` processes up to N documents at once. Results come back in input order, and a failed document returns its error without stopping the others. Waiting on the network uses no CPU, so concurrent documents overlap almost perfectly. Ten at a time cannot reach 10x on 25 documents, because the last group only partly fills the slots. The Kotlin library can do the same with coroutines and a semaphore, since its providers are already asynchronous; only the Python side was built.

### Provider batch APIs and pricing

All three major providers charge half price for batch requests, in exchange for results that can take up to 24 hours.

| Provider | Discount | Turnaround |
| --- | --- | --- |
| [OpenAI Batch API](https://developers.openai.com/api/docs/guides/batch) | 50% of the normal price | Within 24 h, often sooner; unfinished work is cancelled at 24 h |
| [Anthropic Message Batches](https://docs.claude.com/en/docs/build-with-claude/message-batches) | 50% on input and output | Within 24 h, most much sooner |
| [Gemini Batch Mode](https://ai.google.dev/gemini-api/docs/batch-mode) | 50% of the normal price | 24 h target, not guaranteed; usually quicker |

Batch APIs fit badly with the retry loop. A correction needs the previous answer, so a document needing 3 attempts needs 3 batches in a row, each possibly hours long. They are worth building only for large offline jobs where cost matters more than turnaround: send every first attempt as one batch, then only the failures as the next.

### Keeping fields that pass between retries

With `GenerationConfig(retry_strategy="fields")`, a retry keeps the top-level fields that passed and asks the model only for the ones that failed. The answer is merged back and checked against the full schema, so invalid data can never get through. If a failure can't be tied to particular fields, such as unparseable output, the pipeline falls back to a normal retry. In simulation this cut output tokens from 3,633 to 2,865 (21%) and total time from 63.9 s to 53.5 s. It saves output tokens, not input tokens, so it helps most on wide schemas with large arrays.

### Caching to skip repeated requests

`CachingProvider` saves each answer under a key built from the full request: prompt, document, schema and model. Any change in those is a fresh request. Answers can be saved to disk, which lets a long run resume after a failure without paying again for finished documents. A first run of distinct documents gets no benefit. It is off by default, because at temperature above 0 it returns the same answer every time instead of a new sample.

## Rate-limit handling for large batches

With rate-limit handling, a batch that exceeds the provider's limit still finishes every document; without it, 40% failed in simulation. Hosted providers cap requests per minute and answer "too many requests" (HTTP 429) above it.

`RateLimitedProvider` wraps any provider and is shared by the whole batch:

- **Concurrency cap:** limits how many requests are in flight at once.
- **Optional pacing:** spaces requests evenly to stay under a requests-per-minute figure.
- **Retry on 429:** waits as long as the provider's `Retry-After` header asks. Without one, it waits longer after each failure, with some randomness.
- **Shared pause:** one 429 holds back every waiting request, so the rest of the batch doesn't hit the same limit.

The new hosted provider turns 429 responses into a `RateLimitError` carrying the suggested wait. It never retries by itself, so all retry logic lives in one place.

Simulated test: 25 documents, 10 at a time, against a limit of 20 requests per rolling minute (the batch needs 32):

| Setup | Documents succeeded | 429 responses | Total (s) |
| --- | --- | --- | --- |
| No rate-limit handling | 15/25 | 10 | 5.0 |
| Retry on 429 only (default) | 25/25 | 1 | 64.8 |
| Retry on 429 and pace at 18 per minute | 25/25 | 0 | 105.4 |

Retrying on 429 alone was faster, because it uses the burst the limit allows and then waits exactly as long as asked. Pacing avoids 429s entirely but gives up that burst. Recommendation: keep 429 retries on always, and add pacing only for providers that don't send `Retry-After`.

## Next steps and code locations

- [x] Run the baseline on a local model
- [ ] Run the baseline on a cloud-hosted model and fill in the Starting benchmark table
- [ ] Rerun every approach on that same model and replace the simulated figures
- [ ] Check on that run that models answer field-only retries reliably, before making them the default
- [ ] Port `generate_many` and rate-limit handling to the Kotlin library if the demo UI needs multi-document runs

| What | Where (in `py-wrapper-library`) |
| --- | --- |
| Benchmark script | `scripts/benchmark_documents.py` |
| Benchmark documents | `tests/fixtures/benchmark/invoices.json` |
| Timing helpers | `typedllm/benchmark.py` |
| Concurrent runs | `TypedLLM.generate_many` in `typedllm/client.py` |
| Rate-limit handling | `typedllm/providers/rate_limit.py` |
| Caching | `typedllm/providers/caching.py` |
| Field-only retries | `typedllm/safeguards/targeted_retry.py` |
| Hosted provider (OpenAI-compatible) | `typedllm/providers/openai.py` |
