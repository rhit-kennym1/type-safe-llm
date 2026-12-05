# Scripts

`benchmark_documents.py` times a batch of 25 documents and compares speedups:
sequential baseline, concurrency levels, field retries, and caching. See
`../background-information/batch-speedup-investigation.md`.

    python scripts/benchmark_documents.py --provider simulated            # offline
    python scripts/benchmark_documents.py --provider openai --model gpt-4o-mini --rpm 450
