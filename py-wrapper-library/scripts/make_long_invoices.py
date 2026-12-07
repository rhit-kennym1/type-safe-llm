"""Build long, multi-page invoices for the chunking tests and demo.

Each long invoice is stitched together from the 25 benchmark invoices in
tests/fixtures/benchmark/invoices.json: the header (vendor, number, date,
currency, payment terms) comes from one invoice, and the line items from it
and several others in the same currency, spread over pages with ordinary
filler text between them. The total appears only on the last page.

The correct answer is computed from the source invoices' known answers, so
accuracy can still be checked. A fixed seed makes the output reproducible:

    python scripts/make_long_invoices.py
"""
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "tests" / "fixtures" / "benchmark" / "invoices.json"
DEFAULT_OUT = ROOT / "tests" / "fixtures" / "chunking" / "long_invoices.json"

SYMBOL = {"USD": "$", "EUR": "€", "GBP": "£"}
MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]

# Filler with no amounts, dates or totals, so it can't be mistaken for data.
FILLER = [
    "Delivery notes: goods were delivered to the loading dock at the north entrance. "
    "Please inspect every package on arrival and report visible damage to the driver "
    "before signing the delivery receipt.",
    "Returns: unopened items may be returned within the period stated in our standard "
    "terms. Contact our customer service team for a return authorisation before sending "
    "anything back, and include the authorisation reference on the parcel.",
    "Remittance: when paying by bank transfer, quote the invoice number as the payment "
    "reference so that your payment is matched to this invoice without delay.",
    "Questions about this invoice? Our accounts team is available on weekdays during "
    "normal office hours and will usually reply within one working day.",
    "Services listed on this invoice were performed according to the scope agreed in "
    "the original order. Any additional work requested on site is billed separately.",
    "Please keep this document for your records. A copy has also been sent to the "
    "purchasing contact named on the original order.",
]


def money(currency: str, amount: float) -> str:
    return f"{SYMBOL[currency]}{amount:,.2f}"


def long_date(iso: str) -> str:
    year, month, day = iso.split("-")
    return f"{MONTHS[int(month) - 1]} {int(day)}, {year}"


def build(index: int, header: dict, extras: list[dict], rng: random.Random) -> dict:
    expected = header["expected"]
    currency = expected["currency"]

    items: list[dict] = []
    seen: set[str] = set()
    for source in [header, *extras]:
        for item in source["expected"]["line_items"]:
            key = json.dumps(item, sort_keys=True)
            if key not in seen:  # a repeated line would be ambiguous ground truth
                seen.add(key)
                items.append(item)

    pages: list[list[dict]] = []
    while len(pages) * 4 < len(items):
        pages.append(items[len(pages) * 4:len(pages) * 4 + 4])
    page_count = len(pages) + 1

    lines = [
        f"INVOICE{' ' * 40}Page 1 of {page_count}",
        "",
        f"From: {expected['vendor']}",
        f"Invoice no.: {expected['invoice_number']}",
        f"Date of issue: {long_date(expected['invoice_date'])}",
        "Bill to: Rose Valley School District, Accounts Payable",
        f"All amounts are in {currency}.",
        "",
    ]
    for page_number, page_items in enumerate(pages, start=1):
        if page_number > 1:
            lines += ["", f"{' ' * 47}Page {page_number} of {page_count}",
                      "Line items (continued)"]
        else:
            lines.append("Line items")
        lines += [f"- {it['description']}: {it['quantity']} x {money(currency, it['unit_price'])}"
                  for it in page_items]
        lines += ["", *rng.sample(FILLER, 2)]

    total = round(sum(it["quantity"] * it["unit_price"] for it in items), 2)
    lines += ["", f"{' ' * 47}Page {page_count} of {page_count}", "",
              f"Total due: {money(currency, total)}"]
    if expected["payment_terms"]:
        lines.append(f"Payment terms: {expected['payment_terms']}")
    lines += ["", rng.choice(FILLER), "", "Thank you for your business."]

    return {
        "id": f"long-invoice-{index + 1:02d}",
        "source_ids": [header["id"], *(e["id"] for e in extras)],
        "text": "\n".join(lines),
        "expected": {**expected, "line_items": items, "total": total},
    }


def main() -> None:
    fixture = json.loads(SOURCE.read_text(encoding="utf-8"))
    documents = fixture["documents"]
    rng = random.Random(20261206)

    long_documents = []
    for index in range(8):
        header = documents[index]
        currency = header["expected"]["currency"]
        same_currency = [d for d in documents
                         if d is not header and d["expected"]["currency"] == currency]
        extras = rng.sample(same_currency, min(len(same_currency), 2 + index % 4))
        long_documents.append(build(index, header, extras, rng))

    data = {
        "description": "8 long, multi-page invoices built from the benchmark invoices for "
                       "the chunking tests and demo. Generated deterministically by "
                       "scripts/make_long_invoices.py; 'expected' is the ground truth.",
        "prompt": fixture["prompt"],
        "schema": fixture["schema"],
        "documents": long_documents,
    }
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUT
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    sizes = [len(d["text"]) for d in long_documents]
    print(f"wrote {len(long_documents)} documents to {out} "
          f"({min(sizes)}-{max(sizes)} characters)")


if __name__ == "__main__":
    main()
