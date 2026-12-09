"""Benchmark entailment models served by Ollama, and compare them with the library's fuzzy matching.

Usage:
  python run_entailment.py --model bespoke-minicheck --style minicheck
  python run_entailment.py --model llama3.2:3b --style judge
  python run_entailment.py --compare results_bespoke-minicheck.csv results_llama3.2_3b.csv --fuzzy fuzzy_results.jsonl

Styles:
  minicheck  "Document: ... Claim: ..." answered Yes or No (for bespoke-minicheck)
  judge      a general model answers SUPPORTED, CONTRADICTED or NOT_MENTIONED

Each run checks every pair in cuad_field_pairs.jsonl and contractnli_sample60.jsonl and
writes results_<model>.csv. --compare prints the summary tables side by side.
"""
import argparse
import csv
import json
import time
import urllib.request
from collections import defaultdict

URL = "http://localhost:11434/api/generate"
JUDGE = (
    "Read the document and the claim.\n"
    "Answer with one word: SUPPORTED if the document states or clearly implies the claim, "
    "CONTRADICTED if the document says the opposite, NOT_MENTIONED otherwise.\n\n"
    "Document: {premise}\n\nClaim: {claim}\n\nAnswer:"
)


def load_pairs(field_pairs, nli_pairs):
    pairs = []
    for i, p in enumerate(map(json.loads, open(field_pairs, encoding="utf-8"))):
        pairs.append(dict(id=f"cuad-{i}", source="cuad", field=p["field"], kind=p["kind"], value=p["value"],
                          claim=p["claim"], premise=p["premise"], expected=p["supported"], label=""))
    for i, p in enumerate(map(json.loads, open(nli_pairs, encoding="utf-8"))):
        settings = [("document", p["document"])] + ([("evidence", p["evidence"])] if p["evidence"] else [])
        for setting, premise in settings:
            pairs.append(dict(id=f"nli-{i}-{setting}", source="contractnli-" + setting, field=p["hypothesis_id"],
                              kind=p["label"], value="", claim=p["hypothesis"], premise=premise,
                              expected=p["label"] == "Entailment", label=p["label"]))
    return pairs


def ask(model, prompt):
    body = json.dumps({"model": model, "prompt": prompt, "stream": False,
                       "options": {"temperature": 0, "num_ctx": 16384}}).encode()
    req = urllib.request.Request(URL, body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as resp:
        return json.load(resp)["response"].strip()


def verdict(style, answer):
    """(supported?, three-way label) from the model's answer."""
    a = answer.upper()
    if style == "minicheck":
        return a.startswith("YES"), "SUPPORTED" if a.startswith("YES") else "NOT_SUPPORTED"
    for label in ("NOT_MENTIONED", "CONTRADICTED", "SUPPORTED"):
        if label in a or label.replace("_", " ") in a:
            return label == "SUPPORTED", label
    return False, "UNPARSED"


def run(model, style, pairs, limit):
    out_path = "results_%s.csv" % model.replace(":", "_").replace("/", "_")
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", "source", "field", "kind", "label", "value", "claim", "expected", "predicted", "verdict", "answer", "seconds"])
        for n, p in enumerate(pairs[:limit] if limit else pairs, 1):
            prompt = (f"Document: {p['premise']}\nClaim: {p['claim']}" if style == "minicheck"
                      else JUDGE.format(**p))
            start = time.time()
            answer = ask(model, prompt)
            seconds = time.time() - start
            predicted, label = verdict(style, answer)
            w.writerow([p["id"], p["source"], p["field"], p["kind"], p["label"], p["value"], p["claim"],
                        p["expected"], predicted, label, answer[:80], f"{seconds:.2f}"])
            f.flush()
            if n % 10 == 0:
                print(f"{n} pairs done")
    print("results written to", out_path)
    summarize({model: read_results(out_path)})


def read_results(path):
    rows = list(csv.DictReader(open(path, encoding="utf-8")))
    for r in rows:
        r["expected"], r["predicted"] = r["expected"] == "True", r["predicted"] == "True"
    return rows


def read_fuzzy(fuzzy_path, field_pairs):
    rows = []
    pairs = list(map(json.loads, open(field_pairs, encoding="utf-8")))
    for i, (p, r) in enumerate(zip(pairs, map(json.loads, open(fuzzy_path, encoding="utf-8")))):
        rows.append(dict(id=f"cuad-{i}", source="cuad", kind=p["kind"], label="", field=p["field"], value=p["value"],
                         claim=p["claim"], expected=p["supported"], predicted=r["supported"], verdict=r["status"],
                         answer=r.get("note") or "", seconds=str(r["ms"] / 1000)))
    return rows


def stats(rows):
    tp = sum(r["expected"] and r["predicted"] for r in rows)
    fp = sum(not r["expected"] and r["predicted"] for r in rows)
    fn = sum(r["expected"] and not r["predicted"] for r in rows)
    correct = sum(r["expected"] == r["predicted"] for r in rows)
    return dict(n=len(rows), acc=correct / max(len(rows), 1),
                precision=tp / max(tp + fp, 1), recall=tp / max(tp + fn, 1),
                seconds=sum(float(r["seconds"]) for r in rows) / max(len(rows), 1))


def summarize(results):
    groups = defaultdict(dict)
    for name, rows in results.items():
        by = defaultdict(list)
        for r in rows:
            by[(r["source"], "all")].append(r)
            by[(r["source"], r["kind"])].append(r)
        for key, rs in by.items():
            groups[key][name] = stats(rs)

    names = list(results)
    print("\naccuracy per group (precision / recall of 'supported', avg seconds per check)")
    print(f"{'group':42s}" + "".join(f"{n[:24]:>26s}" for n in names))
    for key in sorted(groups):
        cells = []
        for n in names:
            s = groups[key].get(n)
            cells.append(f"{s['acc']:.0%} ({s['precision']:.0%}/{s['recall']:.0%}) {s['seconds']:.1f}s"
                         if s else "-")
        print(f"{key[0] + ' / ' + key[1]:42s}" + "".join(f"{c:>26s}" for c in cells))

    for name, rows in results.items():
        nli = [r for r in rows if r["label"] in ("Contradiction", "NotMentioned") and r["verdict"] in ("CONTRADICTED", "NOT_MENTIONED")]
        if nli:
            right = sum(r["verdict"] == {"Contradiction": "CONTRADICTED", "NotMentioned": "NOT_MENTIONED"}[r["label"]] for r in nli)
            print(f"{name}: of 'not supported' answers on ContractNLI, right reason (contradicted vs not mentioned) {right}/{len(nli)}")


def write_disagreements(results, path="disagreements.csv"):
    """Field pairs where at least one checker is wrong, with every checker's answer, for finding edge cases."""
    by_id = defaultdict(dict)
    meta = {}
    for name, rows in results.items():
        for r in rows:
            if r["source"] == "cuad":
                by_id[r["id"]][name] = r
                meta[r["id"]] = r
    names = list(results)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", "field", "kind", "value", "claim", "expected"] + [f"{n} predicted" for n in names] + [f"{n} answer" for n in names])
        for pid, per in by_id.items():
            m = meta[pid]
            if any(per[n]["predicted"] != m["expected"] for n in per):
                w.writerow([pid, m["field"], m["kind"], m["value"], m["claim"], m["expected"]]
                           + [per.get(n, {}).get("predicted", "") for n in names]
                           + [per.get(n, {}).get("answer", "") for n in names])
    print("pairs where a checker was wrong written to", path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model")
    ap.add_argument("--style", choices=["minicheck", "judge"], default="minicheck")
    ap.add_argument("--field-pairs", default="cuad_field_pairs.jsonl")
    ap.add_argument("--nli-pairs", default="contractnli_sample60.jsonl")
    ap.add_argument("--limit", type=int, default=0, help="only run the first N pairs, for a quick test")
    ap.add_argument("--compare", nargs="*", help="results CSVs from earlier runs")
    ap.add_argument("--fuzzy", help="fuzzy_results.jsonl from the Kotlin eval module")
    args = ap.parse_args()

    if args.compare is not None:
        results = {path: read_results(path) for path in args.compare}
        if args.fuzzy:
            results["fuzzy matching"] = read_fuzzy(args.fuzzy, args.field_pairs)
        summarize(results)
        write_disagreements(results)
    else:
        run(args.model, args.style, load_pairs(args.field_pairs, args.nli_pairs), args.limit)


if __name__ == "__main__":
    main()
