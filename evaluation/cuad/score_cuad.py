"""Score the library's CUAD results against the lawyer labels.

Usage: python score_cuad.py cuad_subset.jsonl results.jsonl [rows.csv]

results.jsonl comes from the Kotlin eval module ("cuad" command). Prints one table
per model and setting, and optionally writes every field decision to rows.csv so you
can look at the mistakes.
"""
import csv
import json
import re
import sys
from collections import Counter, defaultdict

FIELDS = {  # library field name -> CUAD label name
    "parties": "Parties",
    "agreementDate": "Agreement Date",
    "effectiveDate": "Effective Date",
    "expiration": "Expiration Date",
    "renewalTerm": "Renewal Term",
    "noticePeriodToTerminateRenewal": "Notice Period To Terminate Renewal",
    "governingLaw": "Governing Law",
}
MONTHS = "january february march april may june july august september october november december".split()
NUMBER_WORDS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve".split())}
NUMBER_WORDS.update({"thirty": 30, "sixty": 60, "ninety": 90, "forty-five": 45, "one hundred twenty": 120,
                     "one hundred eighty": 180, "fifteen": 15, "twenty": 20})


def norm(text):
    return re.sub(r"[^a-z0-9 ]+", " ", str(text).lower()).split()


def dates(text):
    """Every (year, month, day) found in text; year may be None."""
    t, found = str(text).lower(), []
    t = re.sub(r"(\d)\s*([snrt])\s+([tdh])\b", r"\1\2\3", t)  # PDF text splits ordinals: "26t h day"
    for y, m, d in re.findall(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", t):
        found.append((int(y), int(m), int(d)))
    for m, d, y in re.findall(r"\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b", t):
        found.append((int(y) % 100 + 2000 if len(y) == 2 else int(y), int(m), int(d)))
    month = "|".join(MONTHS + [m[:3] for m in MONTHS])
    for mo, d, y in re.findall(r"\b(%s)\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s*(\d{4})?" % month, t):
        found.append((int(y) if y else None, [m[:3] for m in MONTHS].index(mo[:3]) + 1, int(d)))
    for d, mo, y in re.findall(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:day\s+)?(?:of\s+)?(%s),?\s*(\d{4})?" % month, t):
        found.append((int(y) if y else None, [m[:3] for m in MONTHS].index(mo[:3]) + 1, int(d)))
    return found


def same_date(value, label):
    for vy, vm, vd in dates(value):
        for ly, lm, ld in dates(label):
            if (vm, vd) == (lm, ld) and (vy is None or ly is None or vy == ly):
                return True
    return False


def durations(text):
    """Every (number, unit) in text, with number words converted: 'ninety (90) days' -> (90, 'day')."""
    t = str(text).lower()
    for word, n in sorted(NUMBER_WORDS.items(), key=lambda kv: -len(kv[0])):
        t = re.sub(r"\b%s\b" % word, str(n), t)
    return {(int(n), unit) for n, unit in re.findall(r"(\d+)\)?\s*\(?\d*\)?\s*(day|month|year)", t)}


def supported(field, value, labels, quote):
    joined = " ".join(labels)
    if field in ("agreementDate", "effectiveDate"):
        return same_date(value, joined)
    if field in ("renewalTerm", "noticePeriodToTerminateRenewal"):
        got = durations(value)
        return bool(got) and got <= durations(joined) or " ".join(norm(value)) in " ".join(norm(joined))
    if field == "governingLaw":
        words = [w for w in norm(value) if w not in {"the", "state", "of", "laws", "law", "commonwealth"}]
        return bool(words) and all(w in norm(joined) for w in words)
    if field == "expiration":
        text = " ".join(norm(joined))
        return (quote and " ".join(norm(quote))[:40] in text) or " ".join(norm(value)) in text or same_date(value, joined)
    return False


def score_parties(values, labels):
    """(correct names, invented names) for a list of party names."""
    gold = [" ".join(norm(l)) for l in labels]
    ok = sum(1 for v in values if any(" ".join(norm(v)) in g or g in " ".join(norm(v)) for g in gold))
    return ok, len(values) - ok


PLACEHOLDERS = {"null", "none", "n/a", "na", "unknown", "tbd", "not specified", "not stated", "not applicable"}


def outcome(field, value, labels, quote, other_dates):
    if isinstance(value, str) and value.strip().lower() in PLACEHOLDERS:
        return "placeholder text"
    present, given = bool(labels), value not in (None, "", [])
    if present and field in ("agreementDate", "effectiveDate") and not dates(" ".join(labels)):
        # The clause gives no actual date ("effective as of the date first written above", "[___], 2020").
        if given and same_date(value, other_dates):
            return "inferred"
        return "no date in clause, value given" if given else "no date in clause, missing"
    if present and not given:
        return "wrongly missing"
    if not present and not given:
        return "correct missing"
    if present and field == "expiration" and dates(value) and not any(y and m and d for y, m, d in dates(" ".join(labels))):
        # The clause gives a term ("one year from the Effective Date"), so a date has to be worked out.
        return "calculated"
    if not present:
        if field == "effectiveDate" and same_date(value, other_dates):
            return "inferred"
        return "invented"
    return "correct" if supported(field, value, labels, quote) else "wrong value"


def main(subset_path, results_path, rows_path=None):
    gold = {c["title"]: c for c in map(json.loads, open(subset_path, encoding="utf-8"))}
    tables = defaultdict(Counter)
    flags = defaultdict(Counter)
    party = defaultdict(Counter)
    runs = defaultdict(list)
    rows = []

    for r in map(json.loads, open(results_path, encoding="utf-8")):
        key = (r["model"], r["setting"])
        runs[key].append(r)
        if r["outcome"] in ("Failed", "Error"):
            continue  # no fields to score; counted in the results line instead
        contract = gold[r["title"]]
        reports = {f["name"]: f for f in r["fields"]}
        for field, label_name in FIELDS.items():
            labels = [a["text"] for a in contract["gold"][label_name]]
            rep = reports.get(field, {})
            value, status, quote = rep.get("value"), rep.get("status", "MISSING"), rep.get("quote")
            if status == "MISSING":
                value = None
            if field == "parties":
                ok, bad = score_parties(value or [], labels)
                party[key]["names"] += ok + bad
                party[key]["invented names"] += bad
                continue
            agreement = " ".join(a["text"] for a in contract["gold"]["Agreement Date"])
            result = outcome(field, value, labels, quote, agreement)
            tables[key][(field, result)] += 1
            tables[key][result] += 1
            flagged = status in ("UNVERIFIED", "DISPUTED")
            bad = result in ("wrong value", "invented", "placeholder text")
            if r["setting"] != "off" and value is not None:
                flags[key]["caught" if flagged and bad else "missed" if bad else
                           "wrongly flagged" if flagged else "accepted correctly"] += 1
            rows.append([r["model"], r["setting"], r["title"], field, result, status, json.dumps(value), quote or "",
                         " | ".join(labels)[:300]])

    for key in sorted(tables):
        t, f, p, rs = tables[key], flags[key], party[key], runs[key]
        present = t["correct"] + t["wrong value"] + t["wrongly missing"]
        absent = t["correct missing"] + t["invented"] + t["inferred"]
        given = t["correct"] + t["wrong value"] + t["invented"]
        failed = sum(r["outcome"] in ("Failed", "Error") for r in rs)
        print(f"\n=== {key[0]}  safeguards: {key[1]}  ({len(rs)} contracts, {failed} failed and not scored) ===")
        print(f"precision (correct / values given)     {t['correct']}/{given} = {t['correct'] / max(given, 1):.0%}")
        print(f"recall (correct / fields present)      {t['correct']}/{present} = {t['correct'] / max(present, 1):.0%}")
        print(f"invented (of fields absent)            {t['invented']}/{absent} = {t['invented'] / max(absent, 1):.0%}")
        print(f"inferred (date copied from agreement)  {t['inferred']}")
        print(f"clause has no date: value given / missing  {t['no date in clause, value given']} / {t['no date in clause, missing']}")
        print(f"wrongly missing (of fields present)    {t['wrongly missing']}/{present}")
        print(f"placeholder text (\"null\", \"N/A\")      {t['placeholder text']}")
        print(f"calculated expiration dates            {t['calculated']}")
        print(f"party names not in the labels          {p['invented names']}/{p['names']}")
        if key[1] != "off":
            bad = f["caught"] + f["missed"]
            good = f["wrongly flagged"] + f["accepted correctly"]
            print(f"caught (wrong or invented values flagged)  {f['caught']}/{bad} = {f['caught'] / max(bad, 1):.0%}")
            print(f"wrongly flagged (correct values flagged)   {f['wrongly flagged']}/{good} = {f['wrongly flagged'] / max(good, 1):.0%}")
        outcomes = Counter(r["outcome"] for r in rs)
        print("results:", dict(outcomes))
        print(f"avg attempts {sum(r['attempts'] for r in rs) / len(rs):.2f}, "
              f"avg time {sum(r['ms'] for r in rs) / len(rs) / 1000:.1f}s, "
              f"avg tokens in/out {sum(r['inputTokens'] for r in rs) // len(rs)}/{sum(r['outputTokens'] for r in rs) // len(rs)}")
        print("per field (correct / wrong / wrongly missing / invented):")
        for field in list(FIELDS)[1:]:
            print(f"  {field:32s} {t[(field, 'correct')]:3d} {t[(field, 'wrong value')]:3d} "
                  f"{t[(field, 'wrongly missing')]:3d} {t[(field, 'invented')]:3d}")

    if rows_path:
        with open(rows_path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["model", "setting", "contract", "field", "outcome", "library status", "value", "quote", "labels"])
            w.writerows(rows)
        print(f"\nevery field decision written to {rows_path}")


if __name__ == "__main__":
    main(*sys.argv[1:])