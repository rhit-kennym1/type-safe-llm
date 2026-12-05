"""Generate the synthetic invoice set used by benchmark_documents.py.

The 25 invoices are invented: vendors, items, prices and dates are drawn from
the lists below with a fixed random seed, so rerunning this script reproduces
tests/fixtures/benchmark/invoices.json exactly. Each invoice's correct answer
is computed alongside it and stored as "expected".

    python scripts/make_benchmark_invoices.py
"""
import json
import random
import sys
from pathlib import Path

rng = random.Random(20261205)

VENDORS = [
    ("Northwind Office Supply", "USD"), ("Bluefin Logistics GmbH", "EUR"),
    ("Harbor & Pine Catering", "USD"), ("Kestrel Software Ltd", "GBP"),
    ("Granite Peak Electrical", "USD"), ("Atelier Moreau", "EUR"),
    ("Riverside Print Co.", "USD"), ("Thistle Facilities Ltd", "GBP"),
    ("Copperline Networks", "USD"), ("Vela Translation Services", "EUR"),
]
ITEMS = [
    ("A4 copy paper, 5-ream box", 18, 42), ("Toner cartridge, black", 60, 140),
    ("Freight, pallet (Hamburg-Rotterdam)", 180, 420), ("Customs handling fee", 35, 90),
    ("Lunch buffet, per person", 14, 32), ("Coffee service, per hour", 45, 80),
    ("Annual licence, seat", 120, 480), ("Support hours", 85, 160),
    ("Conduit install, per metre", 9, 22), ("Panel inspection", 150, 300),
    ("Design consultation, hour", 70, 150), ("Brochure print run, 500 units", 210, 600),
    ("Cleaning visit", 95, 180), ("Switch, 24-port managed", 280, 640),
    ("Translation, per 1,000 words", 90, 160), ("Proofreading, per hour", 40, 75),
]
TERMS = ["Net 30", "Net 15", "Due on receipt", "Net 45", None]
SYMBOL = {"USD": "$", "EUR": "€", "GBP": "£"}

TEMPLATES = [
    """INVOICE

From: {vendor}
Invoice no.: {number}
Date of issue: {date_long}

Bill to: Rose Valley School District, Accounts Payable

{items_table}

Total due: {money_total}
{terms_line}
Thank you for your business.""",
    """Hi team,

Please find our invoice {number} dated {date_long} below. All amounts are in {currency}.

{items_lines}

That brings the total to {money_total}. {terms_sentence}

Best regards,
Accounts receivable
{vendor}""",
    """{vendor} | Tax invoice
Ref {number} | Issued {date_iso}

Line items
{items_table}

AMOUNT PAYABLE ({currency}): {plain_total}
{terms_line}""",
]


def money(currency, amount):
    return f"{SYMBOL[currency]}{amount:,.2f}"


def build(i):
    vendor, currency = VENDORS[i % len(VENDORS)]
    number = f"{vendor[:3].upper()}-{2026}-{rng.randint(100, 9999):04d}"
    month, day = rng.randint(1, 11), rng.randint(1, 28)
    date_iso = f"2026-{month:02d}-{day:02d}"
    months = ["January", "February", "March", "April", "May", "June", "July",
              "August", "September", "October", "November", "December"]
    date_long = f"{months[month - 1]} {day}, 2026"
    items = []
    for desc, lo, hi in rng.sample(ITEMS, rng.randint(2, 5)):
        items.append({
            "description": desc,
            "quantity": rng.randint(1, 12),
            "unit_price": round(rng.uniform(lo, hi), 2),
        })
    total = round(sum(it["quantity"] * it["unit_price"] for it in items), 2)
    terms = rng.choice(TERMS)
    table = "\n".join(
        f"- {it['description']}: {it['quantity']} x {money(currency, it['unit_price'])}"
        for it in items
    )
    lines = "\n".join(
        f"{it['quantity']} units of \"{it['description']}\" at "
        f"{money(currency, it['unit_price'])} each."
        for it in items
    )
    text = TEMPLATES[i % len(TEMPLATES)].format(
        vendor=vendor, number=number, date_long=date_long, date_iso=date_iso,
        currency=currency, items_table=table, items_lines=lines,
        money_total=money(currency, total), plain_total=f"{total:,.2f}",
        terms_line=f"Payment terms: {terms}" if terms else "",
        terms_sentence=f"Payment terms are {terms}." if terms else "",
    ).strip()
    expected = {
        "vendor": vendor, "invoice_number": number, "invoice_date": date_iso,
        "currency": currency, "total": total, "line_items": items,
        "payment_terms": terms,
    }
    return {"id": f"invoice-{i + 1:02d}", "text": text, "expected": expected}


SCHEMA = {
    "type": "object",
    "properties": {
        "vendor": {"type": "string", "description": "Company that issued the invoice."},
        "invoice_number": {"type": "string"},
        "invoice_date": {"type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$",
                         "description": "Issue date as YYYY-MM-DD."},
        "currency": {"type": "string", "enum": ["USD", "EUR", "GBP"]},
        "total": {"type": "number", "description": "Total amount payable."},
        "line_items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "description": {"type": "string"},
                    "quantity": {"type": "integer"},
                    "unit_price": {"type": "number"},
                },
                "required": ["description", "quantity", "unit_price"],
                "additionalProperties": False,
            },
        },
        "payment_terms": {"type": ["string", "null"],
                          "description": "Payment terms, or null if the invoice states none."},
    },
    "required": ["vendor", "invoice_number", "invoice_date", "currency", "total",
                 "line_items", "payment_terms"],
    "additionalProperties": False,
}

data = {
    "description": "25 synthetic invoices for the batch-throughput benchmark (SCRUM-8). "
                   "Generated deterministically; 'expected' is the ground truth.",
    "prompt": "Extract the invoice details from the document below.",
    "schema": SCHEMA,
    "documents": [build(i) for i in range(25)],
}
default = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "benchmark" / "invoices.json"
with open(sys.argv[1] if len(sys.argv) > 1 else default, "w", encoding="utf-8") as f:
    json.dump(data, f, indent=2, ensure_ascii=False)
    f.write("\n")
