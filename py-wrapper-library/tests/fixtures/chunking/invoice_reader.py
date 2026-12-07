"""A fake model that reads the invoice text it is given, for chunking tests.

It answers from the document (or document part) in the user message only,
the way a well-behaved model would: fields the text doesn't state come back
null, and line items it doesn't list come back as an empty list. That makes
chunk splitting and merging testable without a real model.

It understands the layout written by scripts/make_long_invoices.py and the
first benchmark invoice template.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from typedllm.providers.base import Message, ProviderResponse

FIXTURE_DIR = Path(__file__).resolve().parent
LONG_INVOICES = FIXTURE_DIR / "long_invoices.json"
BENCHMARK_INVOICES = FIXTURE_DIR.parent / "benchmark" / "invoices.json"

MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]
CURRENCY_OF = {"$": "USD", "€": "EUR", "£": "GBP"}

_DOCUMENT = re.compile(r"<document[^>]*>\n(.*)\n</document>", re.DOTALL)
_ITEM = re.compile(r"^- (?P<description>.+): (?P<quantity>\d+) x (?P<symbol>[$€£])(?P<price>[\d,]+\.\d\d)$")
_DATE = re.compile(r"^Date of issue: (?P<month>[A-Z][a-z]+) (?P<day>\d+), (?P<year>\d{4})$")


def load(path: Path = LONG_INVOICES) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def read_invoice(text: str) -> dict[str, Any]:
    """Return what ``text`` states, with null for anything it doesn't."""

    found: dict[str, Any] = {
        "vendor": None, "invoice_number": None, "invoice_date": None,
        "currency": None, "total": None, "line_items": [], "payment_terms": None,
    }
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("From: "):
            found["vendor"] = line.removeprefix("From: ")
        elif line.startswith("Invoice no.: "):
            found["invoice_number"] = line.removeprefix("Invoice no.: ")
        elif match := _DATE.match(line):
            month = MONTHS.index(match["month"]) + 1
            found["invoice_date"] = f"{match['year']}-{month:02d}-{int(match['day']):02d}"
        elif line.startswith("All amounts are in "):
            found["currency"] = line.removeprefix("All amounts are in ").rstrip(".")
        elif line.startswith("Total due: "):
            amount = line.removeprefix("Total due: ")
            found["currency"] = found["currency"] or CURRENCY_OF[amount[0]]
            found["total"] = float(amount[1:].replace(",", ""))
        elif line.startswith("Payment terms: "):
            found["payment_terms"] = line.removeprefix("Payment terms: ")
        elif match := _ITEM.match(line):
            found["currency"] = found["currency"] or CURRENCY_OF[match["symbol"]]
            found["line_items"].append({
                "description": match["description"],
                "quantity": int(match["quantity"]),
                "unit_price": float(match["price"].replace(",", "")),
            })
    return found


class InvoiceReaderProvider:
    """Answers from the document text in the request.

    Options for exercising failure paths:

    - ``miss_on_first_pass``: item descriptions left out the first time a
      given chunk is asked (a later pass over the same chunk finds them).
    - ``broken_parts``: 1-based part numbers that always get an answer that
      fails validation.
    - ``invalid_first_answer``: the first attempt for every request is
      invalid, so the pipeline's own retry has to fix it.
    - ``delay``: seconds per call, to observe concurrency.
    """

    model = "invoice-reader"

    def __init__(
        self,
        *,
        miss_on_first_pass: Sequence[str] = (),
        broken_parts: Sequence[int] = (),
        invalid_first_answer: bool = False,
        delay: float = 0.0,
    ) -> None:
        self.miss_on_first_pass = set(miss_on_first_pass)
        self.broken_parts = set(broken_parts)
        self.invalid_first_answer = invalid_first_answer
        self.delay = delay
        self.calls: list[tuple[str, dict[str, Any] | None]] = []
        self.first_attempts: Counter[str] = Counter()
        self.active = 0
        self.peak = 0

    async def complete(
        self,
        messages: Sequence[Message],
        *,
        response_schema: dict[str, Any] | None = None,
    ) -> ProviderResponse:
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            await asyncio.sleep(self.delay)
        finally:
            self.active -= 1

        request = messages[1].content
        is_retry = len(messages) > 2
        self.calls.append((request, response_schema))
        if not is_retry:
            self.first_attempts[request] += 1

        match = _DOCUMENT.search(request)
        if match is None:
            raise ValueError("no <document> in the request")
        part = re.search(r'<document part="(\d+)"', request)
        if part and int(part[1]) in self.broken_parts:
            return ProviderResponse(text='{"vendor": 42}', provider="fake", model=self.model)
        if self.invalid_first_answer and not is_retry:
            return ProviderResponse(text="not json", provider="fake", model=self.model)

        answer = read_invoice(match[1])
        if self.first_attempts[request] == 1 and self.miss_on_first_pass:
            answer["line_items"] = [item for item in answer["line_items"]
                                    if item["description"] not in self.miss_on_first_pass]
        return ProviderResponse(text=json.dumps(answer), provider="fake", model=self.model)


def normalize(value: Any) -> Any:
    """Round floats so sums compare reliably."""

    if isinstance(value, dict):
        return {key: normalize(item) for key, item in value.items()}
    if isinstance(value, list):
        return [normalize(item) for item in value]
    if isinstance(value, float):
        return round(value, 2)
    return value
