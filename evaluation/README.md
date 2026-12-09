# Running the SCRUM-11 and SCRUM-7 evaluations

Everything runs on your machine. Put the `scrum11` and `scrum7` folders somewhere easy, for example `C:\eval`. The commands below are PowerShell and assume that folder.

## 0. Setup (once)

1. In the repo, apply the eval module and check it builds:
   ```
   git apply $HOME\Downloads\eval-module.diff
   cd kotlin-library
   .\gradlew :eval:build
   ```
   This adds a small `eval` module (`kotlin-library/eval/`) and one line in `settings.gradle.kts`. It only calls the library's public API. Merge your evidence fixes first if you want the baseline to include them.
2. Ollama, for the local runs:
   ```
   ollama pull llama3.2:3b
   ollama pull bespoke-minicheck
   ```
   Contracts are up to about 5,000 tokens, and Ollama cuts off longer input without an error. Quit the Ollama tray app and start the server with a bigger context window:
   ```
   $env:OLLAMA_CONTEXT_LENGTH = "16384"
   ollama serve
   ```
   Leave that window open. (If your Ollama version ignores this variable, update Ollama.)
3. For Gemini runs, set `$env:GEMINI_API_KEY = "..."` in the window you run Gradle from.

## SCRUM-11: CUAD baseline for the current library

**Quick test with 3 contracts first:**
```
cd C:\eval\scrum11
python -c "import itertools; open('cuad3.jsonl','w',encoding='utf-8').writelines(itertools.islice(open('cuad_subset.jsonl',encoding='utf-8'),3))"
cd <repo>\kotlin-library
.\gradlew :eval:run --args="cuad C:\eval\scrum11\cuad3.jsonl C:\eval\scrum11\results_test.jsonl ollama llama3.2:3b"
cd C:\eval\scrum11
python score_cuad.py cuad_subset.jsonl results_test.jsonl rows_test.csv
```

**Full run** (40 contracts, each with safeguards off and with allowMissing + requireEvidence):
```
.\gradlew :eval:run --args="cuad C:\eval\scrum11\cuad_subset.jsonl C:\eval\scrum11\results_llama.jsonl ollama llama3.2:3b"
.\gradlew :eval:run --args="cuad C:\eval\scrum11\cuad_subset.jsonl C:\eval\scrum11\results_gemini.jsonl gemini gemini-2.5-flash native"
```
- Use full paths: Gradle runs from the `eval` folder.
- Results are written one line at a time, so you can stop and still score what's done.
- A 3B model on a laptop may take a minute or more per contract.

**Score:**
```
python score_cuad.py cuad_subset.jsonl results_llama.jsonl rows_llama.csv
```
It prints, per model and setting:
- precision: correct values out of all values given
- recall: correct values out of fields that are present
- invented rate: values given for fields the contract doesn't have
- inferred dates
- wrongly missing
- with safeguards on: the caught rate and the wrongly-flagged rate
- attempts, time and tokens

`rows_llama.csv` has every field decision next to the lawyer label, for finding the mistakes.

## SCRUM-7: entailment models vs. fuzzy matching

**1. Fuzzy matching on the same pairs** (no model needed, takes seconds):
```
.\gradlew :eval:run --args="fuzzy C:\eval\scrum7\cuad_field_pairs.jsonl C:\eval\scrum7\fuzzy_results.jsonl"
```

**2. Two entailment models through Ollama:**
```
cd C:\eval\scrum7
python run_entailment.py --model bespoke-minicheck --style minicheck --limit 10
python run_entailment.py --model bespoke-minicheck --style minicheck
python run_entailment.py --model llama3.2:3b --style judge
```
- The `--limit 10` run is a quick test.
- Each full run checks 159 CUAD field pairs plus the 60 ContractNLI pairs (the latter against both the evidence sentences and the whole NDA).
- Each run writes `results_<model>.csv`.

**3. Compare all three:**
```
python run_entailment.py --compare results_bespoke-minicheck.csv results_llama3.2_3b.csv --fuzzy fuzzy_results.jsonl
```
This prints accuracy, precision/recall of "supported", and seconds per check, for each kind of pair:

| Kind | What it tests |
|---|---|
| exact | the value is written the same way |
| number_words | "ninety (90) days" vs. "90 days" |
| date_format | "July 20, 2018" vs. "2018-07-20" |
| wrong_value | a different state, date or number of days |
| not_mentioned | the claim is checked against an unrelated clause |
| ContractNLI | entailed / contradicted / not mentioned |

It also writes `disagreements.csv`: every pair a checker got wrong, with each checker's answer. Use it for the "edge cases the models get wrong" criterion.

## Regenerating the data (optional)

With CUAD's `CUADv1.json` (from github.com/TheAtticusProject/cuad, `data.zip`):
```
python select_cuad_subset.py CUADv1.json .
python build_field_pairs.py CUADv1.json ..\scrum11\cuad_subset.csv cuad_field_pairs.jsonl
```
Both use a fixed seed, so you get the same files.
