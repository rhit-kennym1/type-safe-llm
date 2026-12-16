# Benchmark results: local model (llama3.2 on Ollama)

Measured 2026-12-05 on a laptop. Real timings, not simulated.

## Key numbers

| What | Result |
| --- | --- |
| Starting benchmark: 25 documents, one after another (warm model) | **117.3 s total, 4.69 s per document** (median 4.50 s) |
| Same, repeated a few minutes later | 125.6 s total, 5.02 s per document |
| Where the time goes | **99.99% waiting on the model.** Local parsing and validation: 0.4 ms per document |
| What drives the model's time | Output length: about 40 output tokens per second; output tokens explain 94% of the variation in document time |
| 10 documents at a time | 124.0 s: **no speedup on this machine** (Ollama runs one request at a time here) |
| Repeat run served from cache | **0.02 s** instead of about 121 s |
| Retries needed | 0 of 25 documents (so field retries had nothing to save) |
| Accuracy | 23 of 25 exactly correct in every run |

## Setup

| Item | Value |
| --- | --- |
| Model | `llama3.2` (3B, 2.9 GB), temperature 0 |
| Server | Ollama 0.40.21, default settings |
| Hardware | Intel i7-12700H, 16 GB RAM, NVIDIA RTX A1000 Laptop GPU (4 GB), on AC power |
| GPU fit | 26 of 29 model layers on the GPU, the rest on the CPU (the model doesn't fully fit in 4 GB) |
| Parallelism | Ollama log shows `n_seq_max = 1`: one request is processed at a time |
| Documents | 25 synthetic invoices, `py-wrapper-library/tests/fixtures/benchmark/invoices.json` |
| Average request | 542 input tokens, 185 output tokens |
| Raw results | `py-wrapper-library/benchmark_output/ollama-llama3.2-full.json` and `ollama-llama3.2-recheck.json` (git-ignored) |

Command for the main run (from `py-wrapper-library`):

```powershell
python scripts/benchmark_documents.py --provider ollama --model llama3.2
```

## Starting benchmark: time per document

Two one-after-another runs on a warm model, back to back. Time grows with the number of line items because the answer gets longer.

| Document | Line items | Input tokens | Output tokens | Run A (s) | Run B (s) |
| --- | --- | --- | --- | --- | --- |
| invoice-01 | 2 | 524 | 141 | 3.34 | 3.75 |
| invoice-02 | 2 | 531 | 146 | 3.82 | 3.93 |
| invoice-03 | 2 | 503 | 138 | 3.14 | 3.67 |
| invoice-04 | 5 | 571 | 235 | 5.67 | 5.99 |
| invoice-05 | 5 | 580 | 240 | 5.81 | 7.16 |
| invoice-06 | 5 | 552 | 231 | 5.42 | 6.13 |
| invoice-07 | 2 | 528 | 143 | 3.47 | 3.98 |
| invoice-08 | 3 | 541 | 171 | 4.28 | 4.75 |
| invoice-09 | 3 | 525 | 173 | 4.08 | 4.86 |
| invoice-10 | 3 | 546 | 175 | 4.51 | 4.99 |
| invoice-11 | 3 | 549 | 180 | 4.42 | 4.76 |
| invoice-12 | 3 | 518 | 168 | 4.16 | 4.39 |
| invoice-13 | 2 | 520 | 135 | 3.51 | 3.69 |
| invoice-14 | 5 | 575 | 235 | 5.90 | 6.15 |
| invoice-15 | 5 | 544 | 229 | 5.89 | 5.90 |
| invoice-16 | 5 | 577 | 240 | 6.17 | 6.32 |
| invoice-17 | 4 | 560 | 205 | 5.34 | 5.34 |
| invoice-18 | 3 | 523 | 167 | 4.28 | 4.72 |
| invoice-19 | 2 | 519 | 135 | 3.86 | 4.15 |
| invoice-20 | 2 | 526 | 140 | 3.63 | 4.05 |
| invoice-21 | 4 | 535 | 194 | 5.11 | 5.49 |
| invoice-22 | 4 | 551 | 198 | 5.31 | 5.30 |
| invoice-23 | 3 | 533 | 167 | 4.50 | 4.46 |
| invoice-24 | 5 | 559 | 240 | 6.42 | 6.24 |
| invoice-25 | 4 | 556 | 203 | 5.29 | 5.48 |
| **Total** | | | | **117.3** | **125.6** |
| **Mean / median** | | 542 | 185 | 4.69 / 4.50 | 5.02 / 4.86 |

All 4 one-after-another runs this session took 197.1 s, 127.1 s, 117.3 s and 125.6 s for identical work (no run needed a retry). The first, at 197 s, ran while the machine was slower early in the session. The later three, at 117–127 s, are the representative figure. Differences between runs smaller than about 10% are noise on this laptop.

## Where the time goes

| Part of each document's time | Per document | Share |
| --- | --- | --- |
| Waiting on the model (provider call) | 4.69 s | 99.99% |
| Local parsing and schema validation | 0.4 ms | < 0.01% |
| Other overhead (prompt building, bookkeeping) | 0.2 ms | < 0.01% |

Inside the model call, a straight-line fit of time against output tokens across the 25 documents gives:

- **0.025 s per output token**, about 40 tokens per second (both runs agree to 0.1 tokens/s)
- a fixed cost of 0.1–0.4 s per request, which covers reading the ~540-token prompt
- R² = 0.94: output length explains 94% of the variation

So about 95% of each document's time is the model writing its answer. Making answers shorter (fewer output tokens) or running several at once are the only levers that matter; local code is already negligible.

## Speedup approaches

| Approach | Total (s) | Per document (s) | Compared with the warm baseline (117–127 s) |
| --- | --- | --- | --- |
| One at a time (warm baseline) | 117.3 | 4.69 | — |
| 2 at a time | 196.7 | 15.40 | Ran during the slow early phase; same as that phase's baseline (197.1 s) |
| 5 at a time | 154.2 | 28.65 | Ran while the machine was speeding up; not comparable |
| 10 at a time (main run) | 124.1 | 40.35 | No faster |
| 10 at a time (back-to-back recheck) | 124.0 | 39.95 | No faster: 124.0 s between baselines of 117.3 s and 125.6 s |
| One at a time, field retries | 127.1 | 5.09 | No change: no document needed a retry, so the requests were identical |
| 10 at a time + cache, first run | 121.2 | 39.48 | Same as without the cache |
| 10 at a time + cache, repeat run | **0.02** | 0.0008 | **About 6,000x faster**: every answer came from the cache |

"Per document" under concurrency is each document's time from start to finish, including time spent waiting in line behind other documents.

**Concurrency.** No speedup here, because Ollama on this laptop processes one request at a time (`n_seq_max = 1`) and the model doesn't even fit fully on the 4 GB GPU. Concurrent requests just wait in line, so each document's own wait grows from 4.7 s to about 40 s while the total stays the same. This is a limit of this machine, not of the approach. A hosted provider runs requests on separate hardware, and a local GPU with spare memory could serve several requests at once (Ollama's `OLLAMA_NUM_PARALLEL` setting).

**Field retries.** Not measurable on this data: the model produced valid output on the first try for all 25 documents, so there were no retries to shorten. Field retries only save time on documents that fail validation.

**Caching.** Works as designed: a repeat of the same 25 requests took 0.02 s and used 0 tokens. It helps only when a request repeats exactly, such as re-running a batch.

**Rate limits.** Not tested here: a local model has no rate limit and never returns HTTP 429.

## Accuracy

The same 2 documents were wrong in every run (temperature 0 makes the output deterministic). Every answer passed schema validation; the errors are in the content. In both, the model shortened line-item descriptions:

| Document | Model wrote | Correct |
| --- | --- | --- |
| invoice-18 | "Design consultation" | "Design consultation, hour" |
| invoice-21 | "Design consultation", "Lunch buffet", "Coffee service" | "Design consultation, hour", "Lunch buffet, per person", "Coffee service, per hour" |

All other fields (totals, dates, quantities, prices, currencies, payment terms) were correct in all 25 documents.

## What this does and doesn't show

- **Shows:** the starting benchmark on a real model; that local code is negligible and model output time is everything; that caching removes repeat cost.
- **Doesn't show:** a concurrency speedup, field-retry savings or rate-limit handling, because this machine serves one request at a time, the model needed no retries, and there are no rate limits locally. Those need a hosted model (a free Gemini or Groq key works) or a GPU that can serve requests in parallel.
