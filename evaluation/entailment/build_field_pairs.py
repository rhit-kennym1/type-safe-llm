"""Build (premise, claim) pairs from CUAD for comparing entailment models with fuzzy matching.

Usage: python build_field_pairs.py CUADv1.json cuad_subset.csv out.jsonl

Uses contracts that are NOT in the 40-contract baseline subset. Each pair has the
field, the value a model might return, the claim sentence an entailment model sees,
the premise text, and whether the premise supports the value.
"""
import csv
import json
import random
import re
import sys

STATES = ["New York", "New Jersey", "North Carolina", "South Carolina", "Hong Kong"] + (
    "Alabama Alaska Arizona Arkansas California Colorado Connecticut Delaware Florida Georgia "
    "Hawaii Idaho Illinois Indiana Iowa Kansas Kentucky Louisiana Maine Maryland Massachusetts "
    "Michigan Minnesota Mississippi Missouri Montana Nebraska Nevada Ohio Oklahoma Oregon "
    "Pennsylvania Tennessee Texas Utah Vermont Virginia Washington Wisconsin Wyoming "
    "England Ontario Singapore Germany Japan").split()
MONTHS = "january february march april may june july august september october november december".split()
DATE = re.compile(
    r"(?:(\d{1,2})(?:st|nd|rd|th)?\s+day\s+of\s+(%s),?\s+((?:19|20)\d\d))|(?:(%s)\s+(\d{1,2}),?\s+((?:19|20)\d\d))"
    % ("|".join(MONTHS), "|".join(MONTHS)), re.I)
NOTICE = re.compile(r"\((\d+)\)\s*(days|months)|\b(\d+)\s*(days|months)", re.I)
PER_KIND = 20


def spans(doc, field):
    for qa in doc["paragraphs"][0]["qas"]:
        if qa["id"].split("__")[-1] == field:
            return [a["text"] for a in qa["answers"]]
    return []


def governing_law(doc, rng):
    for text in spans(doc, "Governing Law"):
        found = {s for s in STATES if re.search(r"\b%s\b" % s, text)}
        if len(found) == 1:
            state = found.pop()
            other = rng.choice([s for s in STATES if s != state and s not in text])
            claim = "This agreement is governed by the laws of {}."
            yield dict(field="governingLaw", kind="exact", value=state, claim=claim.format(state), premise=text, supported=True)
            yield dict(field="governingLaw", kind="wrong_value", value=other, claim=claim.format(other), premise=text, supported=False)
            for other_text in spans(doc, "Expiration Date")[:1]:
                if state not in other_text:
                    yield dict(field="governingLaw", kind="not_mentioned", value=state, claim=claim.format(state), premise=other_text, supported=False)
            return


def agreement_date(doc, rng):
    for text in spans(doc, "Agreement Date"):
        m = DATE.search(text)
        if m:
            day, month, year = (m.group(1), m.group(2), m.group(3)) if m.group(1) else (m.group(5), m.group(4), m.group(6))
            iso = "%s-%02d-%02d" % (year, MONTHS.index(month.lower()) + 1, int(day))
            wrong = "%d-%02d-%02d" % (int(year) - 1, MONTHS.index(month.lower()) + 1, int(day))
            claim = "The agreement is dated {}."
            yield dict(field="agreementDate", kind="date_format", value=iso, claim=claim.format(iso), premise=text, supported=True)
            yield dict(field="agreementDate", kind="wrong_value", value=wrong, claim=claim.format(wrong), premise=text, supported=False)
            return


def notice_period(doc, rng):
    for text in spans(doc, "Notice Period To Terminate Renewal"):
        m = NOTICE.search(text)
        if m:
            num, unit = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
            value, wrong = "%s %s" % (num, unit.lower()), "%d %s" % (int(num) + 30, unit.lower())
            kind = "number_words" if m.group(1) else "exact"
            claim = "Notice to stop the renewal must be given {} before the term ends."
            yield dict(field="noticePeriod", kind=kind, value=value, claim=claim.format(value), premise=text, supported=True)
            yield dict(field="noticePeriod", kind="wrong_value", value=wrong, claim=claim.format(wrong), premise=text, supported=False)
            return


def main(cuad_json, subset_csv, out_path):
    rng = random.Random(497)
    skip = {row["title"] for row in csv.DictReader(open(subset_csv, encoding="utf-8"))}
    docs = [d for d in json.load(open(cuad_json, encoding="utf-8"))["data"] if d["title"] not in skip]
    rng.shuffle(docs)

    pairs = []
    for make in (governing_law, agreement_date, notice_period):
        counts = {}
        for doc in docs:
            for p in make(doc, rng):
                if counts.get(p["kind"], 0) < PER_KIND:
                    counts[p["kind"]] = counts.get(p["kind"], 0) + 1
                    pairs.append(dict(p, contract=doc["title"]))
    with open(out_path, "w", encoding="utf-8") as f:
        for p in pairs:
            f.write(json.dumps(p) + "\n")
    print(len(pairs), "pairs written to", out_path)


if __name__ == "__main__":
    main(*sys.argv[1:])
