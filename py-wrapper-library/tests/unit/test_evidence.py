from typedllm.safeguards import evidence
from typedllm.safeguards.grounding import PlanField, ValueKind

def field(kind=ValueKind.STRING, item_kind=None):
    return PlanField("x", {}, True, False, kind, item_kind, None)

def test_dates_times_numbers_currency_units():
    assert evidence.string_in_quote("2026-11-04", "on Nov 4 at 2pm")
    assert not evidence.string_in_quote("2026-11-04", "Nov 14")
    assert evidence.string_in_quote("14:00", "at 2pm")
    assert evidence.number_in_quote(8.0, "Eight of us")
    assert evidence.number_in_quote(25.0, "twenty-five people")
    assert evidence.string_in_quote("USD", "paid in US dollars")
    assert evidence.number_in_quote(2.4, "weighs 2,400 g")

def test_fuzzy_quote_and_spelling_correction_but_not_digits():
    src="moving the capstone sync to friday oct 30 at 2pm in moench hall F-217."
    match=evidence.locate("moving capstone sync to friday oct 30", src)
    assert match is not None and match.score >= .9
    fixed=evidence.check("Moech hall F-217", field(), "moech hall F-217", src)
    assert fixed.problem is None and fixed.value == "Moench hall F-217"
    wrong=evidence.check("moench hall F-218", field(), "moench hall F-218", src)
    assert wrong.problem == "value doesn't appear in its quote"

def test_string_arrays_checked_item_by_item():
    f=field(ValueKind.ARRAY, ValueKind.STRING)
    assert evidence.value_in_quote(["dana","luis"], f, "dana and luis are in")
    assert not evidence.value_in_quote(["dana","sam"], f, "dana and luis are in")
