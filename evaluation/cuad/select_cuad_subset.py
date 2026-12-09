"""Pick a small CUAD subset for the first baseline run.

Usage: python select_cuad_subset.py path/to/CUADv1.json out_dir

Keeps contracts between 3,000 and 20,000 characters, then picks 40 with a fixed
seed so that fields which are often absent (renewal term, notice period) still
show up often enough to score.
"""
import csv
import json
import random
import sys
from pathlib import Path

FIELDS = [
    "Parties",
    "Agreement Date",
    "Effective Date",
    "Expiration Date",
    "Renewal Term",
    "Notice Period To Terminate Renewal",
    "Governing Law",
]
MIN_CHARS, MAX_CHARS = 3_000, 20_000
SIZE, WITH_RENEWAL, WITH_NOTICE = 40, 15, 10
SEED = 497


def load(path):
    contracts = []
    for doc in json.load(open(path, encoding="utf-8"))["data"]:
        para = doc["paragraphs"][0]
        gold = {f: [] for f in FIELDS}
        for qa in para["qas"]:
            field = qa["id"].split("__")[-1]
            if field in gold:
                gold[field] = [{"text": a["text"], "start": a["answer_start"]} for a in qa["answers"]]
        contracts.append({"title": doc["title"], "text": para["context"], "gold": gold})
    return contracts


def main(cuad_json, out_dir):
    rng = random.Random(SEED)
    pool = [c for c in load(cuad_json) if MIN_CHARS <= len(c["text"]) <= MAX_CHARS]
    rng.shuffle(pool)

    has = lambda c, f: bool(c["gold"][f])
    picked = [c for c in pool if has(c, "Notice Period To Terminate Renewal")][:WITH_NOTICE]
    picked += [c for c in pool if c not in picked and has(c, "Renewal Term")][: WITH_RENEWAL - sum(has(c, "Renewal Term") for c in picked)]
    picked += [c for c in pool if c not in picked and not has(c, "Renewal Term")][: SIZE - len(picked)]
    picked.sort(key=lambda c: c["title"])

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "cuad_subset.jsonl", "w", encoding="utf-8") as f:
        for c in picked:
            f.write(json.dumps(c) + "\n")
    with open(out / "cuad_subset.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["title", "chars"] + FIELDS)
        for c in picked:
            w.writerow([c["title"], len(c["text"])] + ["yes" if has(c, x) else "no" for x in FIELDS])
    print(f"{len(picked)} contracts written to {out}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
