"""Deterministic evidence/source-grounding checks."""
from __future__ import annotations
from dataclasses import dataclass
import math
import re
from typing import Any, Protocol

MONTHS = [
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
]
ISO_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
MONTH_DAY = re.compile(r"^(?:[a-z]+,?\s+)?([a-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?$")
DAY_MONTH = re.compile(r"^(?:[a-z]+,?\s+)?(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?([a-z]{3,9})\.?(?:,?\s+(\d{4}))?$")
NUMERIC_DATE = re.compile(r"^(\d{1,2})/(\d{1,2})(?:/(\d{4}))?$")
YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
TIME = re.compile(r"^(\d{1,2}):(\d{2})$")
NUMBER = re.compile(r"-?\d[\d,]*(?:\.\d+)?")
WORD = re.compile(r"[^\W_]+", re.UNICODE)
UNIT = re.compile(r"(-?\d[\d,]*(?:\.\d+)?)\s*([a-z]+)\b")

UNITS: list[tuple[re.Pattern[str], tuple[float, ...]]] = [
    (re.compile(r"kg|kilograms?"), (1.0, 1000.0, 2.20462)),
    (re.compile(r"g|grams?"), (0.001, 1.0)),
    (re.compile(r"lbs?|pounds?"), (0.453592, 1.0, 453.592)),
    (re.compile(r"oz|ounces?"), (0.0283495, 1.0, 28.3495)),
    (re.compile(r"km|kilometers?|kilometres?"), (1.0, 0.621371)),
    (re.compile(r"mi|miles?"), (1.609344, 1.0)),
]

_small = [
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen",
]
_tens = ["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
NUMBER_WORDS = {word: i for i, word in enumerate(_small)}
NUMBER_WORDS.update({word: (i + 2) * 10 for i, word in enumerate(_tens)})
NUMBER_WORDS.update({"dozen": 12, "hundred": 100})

CURRENCIES = {
    "USD": ("$", "usd", "dollar"), "EUR": ("€", "eur", "euro"),
    "GBP": ("£", "gbp", "pound", "sterling"), "JPY": ("¥", "jpy", "yen"),
    "CAD": ("cad", "canadian dollar"), "AUD": ("aud", "australian dollar"),
    "INR": ("₹", "inr", "rupee"), "CNY": ("cny", "yuan", "rmb"),
    "CHF": ("chf", "swiss franc"),
}

class EvidenceField(Protocol):
    kind: Any
    item_kind: Any | None

@dataclass(frozen=True, slots=True)
class EvidenceMatch:
    text: str
    score: float

@dataclass(frozen=True, slots=True)
class CheckedEvidence:
    value: Any
    problem: str | None
    note: str | None


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower()
        .replace("‘", "'").replace("’", "'")
        .replace("“", '"').replace("”", '"')
        .replace("–", "-").replace("—", "-")).strip().strip('"\'.… ')


def locate(quote: str, source: str) -> EvidenceMatch | None:
    q = normalize(quote)
    s = normalize(source)
    if not q:
        return None
    if q in s:
        return EvidenceMatch(q, 1.0)
    if len(q) < 12 or len(s) > 5000:
        return None

    dist = [0] * (len(s) + 1)
    start = list(range(len(s) + 1))
    for i in range(1, len(q) + 1):
        d = [0] * (len(s) + 1)
        d[0] = i
        st = [0] * (len(s) + 1)
        for j in range(1, len(s) + 1):
            replace = dist[j - 1] + (0 if q[i - 1] == s[j - 1] else 1)
            drop_quote = dist[j] + 1
            skip_source = d[j - 1] + 1
            best = min(replace, drop_quote, skip_source)
            d[j] = best
            if best == replace:
                st[j] = start[j - 1]
            elif best == drop_quote:
                st[j] = start[j]
            else:
                st[j] = st[j - 1]
        dist, start = d, st

    end = min(range(1, len(s) + 1), key=lambda j: dist[j])
    text = s[start[end]:end].strip()
    denominator = max(len(q), len(text), 1)
    score = 1.0 - dist[end] / denominator
    return EvidenceMatch(text, score) if score >= 0.90 else None


def check(value: Any, field: EvidenceField, quote: str, source: str) -> CheckedEvidence:
    if not quote.strip():
        return CheckedEvidence(value, "no quote given", None)
    match = locate(quote, source)
    if match is None:
        return CheckedEvidence(value, "quote not found in the source", None)
    corrected = value
    if match.score < 1.0:
        corrected = correct_spelling(value, _word_fixes(normalize(quote), match.text))
    if not value_in_quote(corrected, field, match.text):
        return CheckedEvidence(value, "value doesn't appear in its quote", None)
    if corrected != value:
        return CheckedEvidence(corrected, None, f"corrected to the source's spelling (model wrote {value!r})")
    if match.score < 1.0:
        return CheckedEvidence(corrected, None, f"quote matched the source approximately ({int(match.score * 100)}%)")
    return CheckedEvidence(corrected, None, None)


def _distance(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (0 if ca == cb else 1))
        prev = cur
    return prev[-1]


def _word_fixes(model_quote: str, source_text: str) -> dict[str, str]:
    a = WORD.findall(model_quote)
    b = WORD.findall(source_text)

    def close(x: str, y: str) -> bool:
        return (
            x != y and not any(ch.isdigit() for ch in x) and not any(ch.isdigit() for ch in y)
            and min(len(x), len(y)) >= 3
            and _distance(x, y) <= (2 if max(len(x), len(y)) >= 8 else 1)
        )

    cost = [[0] * (len(b) + 1) for _ in range(len(a) + 1)]
    for i in range(len(a) + 1): cost[i][0] = i * 2
    for j in range(len(b) + 1): cost[0][j] = j * 2
    for i in range(1, len(a) + 1):
        for j in range(1, len(b) + 1):
            pair = 0 if a[i-1] == b[j-1] else (1 if close(a[i-1], b[j-1]) else 4)
            cost[i][j] = min(cost[i-1][j-1] + pair, cost[i-1][j] + 2, cost[i][j-1] + 2)

    fixes: dict[str, str] = {}
    i, j = len(a), len(b)
    while i > 0 and j > 0:
        pair = 0 if a[i-1] == b[j-1] else (1 if close(a[i-1], b[j-1]) else 4)
        if cost[i][j] == cost[i-1][j-1] + pair:
            if pair == 1: fixes[a[i-1]] = b[j-1]
            i -= 1; j -= 1
        elif cost[i][j] == cost[i-1][j] + 2:
            i -= 1
        else:
            j -= 1
    return fixes


def correct_spelling(value: Any, fixes: dict[str, str]) -> Any:
    if not fixes:
        return value
    def fix_text(text: str) -> str:
        def repl(m: re.Match[str]) -> str:
            original = m.group(0)
            replacement = fixes.get(original.lower())
            if replacement is None:
                return original
            return replacement.capitalize() if original[:1].isupper() else replacement
        return WORD.sub(repl, text)
    if isinstance(value, str):
        return fix_text(value)
    if isinstance(value, list):
        return [fix_text(item) if isinstance(item, str) else item for item in value]
    return value


def value_in_quote(value: Any, field: EvidenceField, quote: str) -> bool:
    kind = getattr(getattr(field, "kind", None), "value", getattr(field, "kind", None))
    item_kind = getattr(getattr(field, "item_kind", None), "value", getattr(field, "item_kind", None))
    if kind == "string" and isinstance(value, str):
        return string_in_quote(value, quote)
    if kind == "number" and isinstance(value, (int, float)) and not isinstance(value, bool):
        return number_in_quote(float(value), quote)
    if kind == "array" and item_kind == "string" and isinstance(value, list):
        return all(not isinstance(item, str) or string_in_quote(item, quote) for item in value)
    return True


def string_in_quote(value: str, quote: str) -> bool:
    v, q = normalize(value), normalize(quote)
    if not v or v in q:
        return True
    names = CURRENCIES.get(value.strip().upper())
    if names and any(name in q for name in names):
        return True
    parsed = _parse_date(v)
    if parsed is not None:
        return _date_in_quote(*parsed, q)
    match = TIME.fullmatch(value.strip())
    if match:
        return _time_in_quote(int(match.group(1)), int(match.group(2)), q)
    quote_words = set(WORD.findall(q))
    value_words = WORD.findall(v)
    return bool(value_words) and all(word in quote_words for word in value_words)


def number_in_quote(value: float, quote: str) -> bool:
    q = normalize(quote)
    if any(math.isclose(float(m.group(0).replace(",", "")), value, abs_tol=1e-6) for m in NUMBER.finditer(q)):
        return True
    if any(math.isclose(n, value, abs_tol=1e-6) for n in _number_words(q)):
        return True
    for match in UNIT.finditer(q):
        n = float(match.group(1).replace(",", ""))
        factors = next((factors for unit, factors in UNITS if unit.fullmatch(match.group(2))), None)
        if factors and any(math.isclose(n * factor, value, rel_tol=0.01, abs_tol=1e-6) for factor in factors):
            return True
    return False


def _number_words(text: str) -> list[float]:
    words = WORD.findall(text)
    found: list[float] = []
    for i, word in enumerate(words):
        n = NUMBER_WORDS.get(word)
        if n is None:
            continue
        found.append(float(n))
        nxt = NUMBER_WORDS.get(words[i+1]) if i + 1 < len(words) else None
        if n >= 20 and n % 10 == 0 and nxt is not None and nxt < 10:
            found.append(float(n + nxt))
    return found


def _parse_date(value: str) -> tuple[int | None, int, int] | None:
    def month(word: str) -> int:
        return next((i + 1 for i, name in enumerate(MONTHS) if name.startswith(word)), 0)
    m = ISO_DATE.fullmatch(value)
    if m: return int(m.group(1)), int(m.group(2)), int(m.group(3))
    m = MONTH_DAY.fullmatch(value)
    if m:
        mo = month(m.group(1)); return (int(m.group(3)) if m.group(3) else None, mo, int(m.group(2))) if mo else None
    m = DAY_MONTH.fullmatch(value)
    if m:
        mo = month(m.group(2)); return (int(m.group(3)) if m.group(3) else None, mo, int(m.group(1))) if mo else None
    m = NUMERIC_DATE.fullmatch(value)
    if m: return (int(m.group(3)) if m.group(3) else None, int(m.group(1)), int(m.group(2)))
    return None


def _date_in_quote(year: int | None, month: int, day: int, quote: str) -> bool:
    if month not in range(1, 13): return False
    years = [int(m.group(0)) for m in YEAR.finditer(quote)]
    if year is not None and years and year not in years: return False
    name = MONTHS[month - 1]
    day_token = re.compile(rf"(?<!\d)0?{day}(?:st|nd|rd|th)?(?!\d)")
    has_month_name = re.search(rf"\b{name[:3]}[a-z]*\.?", quote) is not None
    numeric = re.search(rf"(?<!\d)0?{month}[/.-]0?{day}(?!\d)", quote) is not None
    return numeric or (has_month_name and day_token.search(quote) is not None)


def _time_in_quote(hour: int, minute: int, quote: str) -> bool:
    mm = f"{minute:02d}"
    if re.search(rf"(?<!\d)0?{hour}:{mm}(?!\d)", quote): return True
    if hour == 12 and minute == 0 and "noon" in quote: return True
    h12 = 12 if hour % 12 == 0 else hour % 12
    suffix = "a" if hour < 12 else "p"
    minute_part = r"(?::00)?" if minute == 0 else rf":{mm}"
    return re.search(rf"(?<!\d){h12}{minute_part}\s*{suffix}\.?m\b", quote) is not None

__all__ = ["CheckedEvidence", "EvidenceMatch", "check", "correct_spelling", "locate", "normalize", "number_in_quote", "string_in_quote", "value_in_quote"]
