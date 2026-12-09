# Plan: XML and CSV output formats, with generic format support

Status: **implemented (2026-12-06), not committed.** All phases done; full build passes. Working document; edit it as decisions change.

## Implementation notes (where it differs from the plan below)

- **`instructions` returns only the format's own rules** (empty for JSON and YAML), appended to the shared prompt header. Effect: JSON and YAML prompts are byte-for-byte unchanged.
- **`write(descriptor, tree)` is real code, not test-only.** It produces the example layout in XML and CSV instructions and is the renderer the contract tests use.
- **`decode` also calls `requireSupported`**, so direct callers of `decode` get the clear error too, not only the runners.
- **YAML duplicate keys** are converted from kaml's message to the shared `$.path: duplicate key`. YAML sealed types use a `type:` key; kaml tags (`!<paid>`) are accepted too.
- **CSV type errors use paths (`$[2].seats`), not row numbers.** Syntax errors (column count, unclosed quote) give line numbers, counting lines inside quoted values.
- **CSV prose and missing header** share one check: no header cell matches a field name → "Expected CSV, but the first line is not a header row of field names (…)".
- **Grounding works for YAML as well as XML**, because YAML moved onto the shared pipeline.
- **Skipped contract cases report as skipped** (JUnit `assumeTrue`), not as passes.
- **Extra shared case:** the example layout given in the prompt must itself be a valid answer.
- **Demo:** XML scenario added (unclosed tag → missing date → valid). "JSON syntax" label is now "Syntax". No CSV scenario: the demo's `Event` has a list field.

## Follow-up: every format in the Live tab (2026-12-06)

- Live tab has a "Format the model writes" choice (JSON, YAML, XML, CSV), sent as `format` in `/api/live/run`; `/api/live/formats` lists them.
- Each target lists the formats that can hold it (`TargetType.formats`); the page greys out the rest. Unsupported combinations sent anyway get a 400 with the library's message, before any model call.
- New flat targets `Expense` and `Expense list` (`List<Expense>`) so CSV has something to hold. New scripted "csv" example.
- `RunResult.enforced` is now true only when the format can actually be enforced (JSON); before, choosing "Enforced" with XML would have claimed a schema was sent.
- Demo error explanations understand list paths (`$[1].amount` → "amount in entry 2") and no longer say "in quotes" for formats without quotes.
- demo-ui tests: 28 → 39.

## Files

| File | What |
|---|---|
| `core/.../OutputFormat.kt` | Sealed class with the shared `decode`; JSON, YAML, XML, CSV |
| `core/.../TextValues.kt` | Typing of text values; example values for prompts |
| `core/.../XmlCodec.kt`, `CsvCodec.kt`, `YamlCodec.kt` | Per-format parse, write, instructions, supported shapes |
| `core/.../TypedCallRunner.kt`, `ExtractionRunner.kt`, `PromptTemplates.kt`, `Grounding.kt`, `StrictJson.kt` | No more `== JSON` checks; grounding parses through the format |
| `core/src/test/.../FormatContractTest.kt` | Shared contract + JSON, YAML, XML, CSV subclasses |
| `core/src/test/.../XmlFormatTest.kt`, `CsvFormatTest.kt`, `YamlFormatTest.kt`, `TextValuesTest.kt` | Format-specific edge cases |
| `core/src/test/.../fixtures/FormatFixtures.kt` | Test types |
| `demo-ui/.../ErrorExplainer.kt`, `Scenarios.kt` + tests | XML and CSV errors in plain words; XML scenario |
| `README.md` | "Output formats" section |

## Results

Before: 91 tests (87 passed, 4 skipped). After: 214 tests (200 passed, 14 skipped, 0 failed): core 163, provider-openai 12, provider-gemini 11, demo-ui 28. Skipped: 4 live-provider tests, plus 10 contract cases that don't apply to a format (nested cases for CSV; the CSV-only rejection cases for the other formats).
Mutation check: making number fields accept any text failed 11 tests across YAML, XML and CSV (JSON unaffected, as expected); reverted.

## Goal (from the spec)

- Define the supported shapes: **XML**: nested objects, lists, optional fields. **CSV**: flat records or lists of records only.
- Document what happens for classes CSV can't represent (a clear error).
- XML and CSV output go through the same strict check as JSON: wrong types, missing fields and extra fields are caught, reported by path, and sent back to the model on retry.
- Tests cover valid output, malformed output (unclosed tags, wrong column count) and type errors for both formats, and run in CI.

Also in scope: **generic support**, so a later format only needs one new class.

## Core idea

The model writes the requested format directly. The library converts that text to a `JsonElement` tree **internally**, only to run the shared strict check. The model never sees that converted tree: on a retry, the conversation holds its own XML or CSV plus the error messages. (It does see JSON in two places: the JSON Schema describing the type in the prompt, and the `$.a.b` style of error paths.) `Attempt.rawOutput` keeps exactly what it wrote; the result is the Kotlin object.

```
model text → strip fences → format.parse(descriptor, text) → JsonElement → StrictJson.check → Json.decodeFromJsonElement → T
             (format-specific: syntax errors, duplicates)     (shared: types, missing, unknown, enums, sealed; $.paths)
```

The conversion is driven by the target type's descriptor, because XML and CSV values are untyped text.

## Where the code is tied to JSON today

| Place | Tie | Action |
|---|---|---|
| `TypedCallRunner.kt:16`, `ExtractionRunner.kt:36` | `format == OutputFormat.JSON` decides the native schema | Move to `format.supportsNativeSchema` |
| `PromptTemplates.structuredOutput` | Always "conforms to the JSON Schema below" | Each format provides `instructions` |
| `OutputFormat.JSON.decode` | Strict checking is inside JSON only (YAML doesn't get it) | Shared pipeline for every format |
| No place | No way for a format to reject a type before the call | `format.requireSupported` |
| `ExtractionRunner.kt:25, 134`, `Grounding.unwrap` | Grounding parses JSON text; quietly turned off for other formats | Grounding uses the format's parser (step 1c) |
| `PromptTemplates.groundedOutput` | "Respond with ONLY a JSON document" | Use the format's instructions |
| demo `ErrorExplainer` | "JSON syntax" label, kotlinx message patterns | Add XML and CSV syntax rules |

Stays JSON on purpose:
- `SchemaGenerator` (JSON Schema describes the type; providers require it).
- `StrictJson.check` working on a tree (that's what makes it reusable).
- The cross-check call (internal question; the user never sees it).
- Provider native schemas (OpenAI `json_schema` and Gemini `application/json` are JSON-only).

## Phase 1: Generic format support (refactor)

### 1a. One shared pipeline
`OutputFormat` becomes a sealed class with a final, shared `decode`:

```kotlin
sealed class OutputFormat {
    abstract val displayName: String
    open val supportsNativeSchema: Boolean = false
    open fun requireSupported(descriptor: SerialDescriptor) {}
    abstract fun instructions(descriptor: SerialDescriptor, schema: JsonObject): String
    internal abstract fun parse(descriptor: SerialDescriptor, text: String): JsonElement

    fun <T> decode(serializer: KSerializer<T>, text: String): T {
        val tree = parse(serializer.descriptor, stripFences(text))
        StrictJson.check(serializer.descriptor, tree)
        return Json.decodeFromJsonElement(serializer, tree)
    }
}
```

- `decode(serializer, text)` keeps its signature (callers: both runners, demo `ErrorExplainerTest`).
- JSON: `parse = StrictJson.parse`, `supportsNativeSchema = true`, its current prompt text. Behavior unchanged; existing tests prove it.
- YAML: **must move onto the pipeline too**, because `decode` is final and every format has to supply `parse`. `parse` reads YAML with kaml into its node tree (kaml already rejects duplicate keys and bad syntax) and converts it to a `JsonElement`, using `TextValues` (1d) for scalars, since kaml doesn't say whether a scalar was quoted.
  - Gains: YAML gets the full strict check (every problem at once, by path), like JSON.
  - Behavior change: error messages change from kaml's wording to the shared `$.path` wording; the demo's `ErrorExplainer` YAML rules and its YAML test need updating. A quoted number (`seats: "2"`) is accepted for an `Int`, because quoting isn't visible after parsing. Document this.

### 1b. Runners stop checking for JSON by name
- Native schema: `takeIf { format.supportsNativeSchema }` in both runners.
- Call `format.requireSupported(descriptor)` **before the retry loop**. `UnsupportedTypeException` is an `IllegalArgumentException`, and inside the loop it would be treated as a bad model answer.
- `PromptTemplates.structuredOutput` uses `format.instructions(...)`.

### 1c. Grounding uses the format's parser
- Build an **envelope descriptor** at runtime (`buildClassSerialDescriptor`): for each top-level field of `T`, `{ quote: String, status: found|missing, value: <field type> }`, matching the keys the safeguards enable (as `Grounding.envelope` does for the schema).
- Grounded answers: `format.requireSupported(envelopeDescriptor)`, then `format.parse(envelopeDescriptor, text)`.
- `Grounding.unwrap` takes a `JsonElement`, not JSON text. Everything after it is unchanged.
- `PromptTemplates.groundedOutput` uses the format's name and instructions.
- Result: grounding works for JSON and XML. CSV rejects it with the standard flat-records error (the envelope is nested), before any model call.
- Cross-check stays JSON.

### 1d. Shared helper for untyped text values
`TextValues.toElement(descriptor, text)`:
- Whole-number field and the text is a whole number → JSON number.
- Decimal field and the text parses as a number → JSON number.
- Boolean field and the text is exactly `true` / `false` → JSON boolean.
- Anything else stays **text**, so the checker still reports type errors (`"two"` in an `Int` → `$.seats: expected a whole number, got the text "two"`).

### 1e. A shared contract test every format must pass
An abstract test class, `FormatContractTest`, with one small subclass per format.

Test cases are written **once, as data**: valid sample objects as `JsonElement` trees, plus changes to them (remove `venue.name`, add `mood`, set `seats` to the text `"two"`, several at once). Each format's subclass supplies only:
- `format`: the `OutputFormat` under test.
- `render(tree): String`: writes a tree in that format (about 20 lines). Could be shared with the format's prompt skeleton later.
- `malformed`: a few answers with that format's own syntax errors.

Formats with shape limits (CSV) run the shared cases on a flat sample type; nested cases are skipped for them and replaced by a test that the nested type is rejected. No new test libraries: `kotlin.test` on JUnit 5 runs `@Test` methods inherited from an abstract base class.

The shared tests then check, for every format:
- A valid answer decodes to the expected object.
- Missing, unknown and wrongly typed fields are reported with the **same** `$.path` messages as JSON.
- Several problems are reported together, not one per attempt.
- Malformed input fails with an `IllegalArgumentException` (so it is retried), not a crash.
- The full retry loop works: a bad answer, then the error is sent back, then a correct answer.
- `responseSchema` is sent only when `supportsNativeSchema` is true.
- Unsupported types fail before any provider call.

This is what makes "generic support" checkable: a new format isn't done until its contract subclass passes. A new shared case added to the base class runs against every format automatically.

Additional shared cases (matching or extending what JSON is tested on today):
- **Round trip:** render a valid tree, decode it, get the same object back (catches lossy renderers and samples).
- Bad enum value; sealed types (missing `type`, unknown `type`, wrong field in a branch); `List<T>` at the top level; nested, nullable and optional fields; `init` rules.
- Plain prose (`Sure! …`): the same text for every format. CSV needs explicit prose detection, because one line of prose looks like a one-column header.
- Code fences: a rendered answer wrapped in ```` ``` ```` still decodes.
- Grounding (formats that can hold nested data): a valid grounded answer, a missing field, a flagged quote, a structural problem retried. Envelope answers are written as trees and rendered. Quote matching itself (number words, typos, dates) is format-independent and stays only in `SafeguardsTest`.

Hand-written per format (a tree can't hold them), asserted with the shared messages where one exists:
- Syntax errors (`malformed`).
- **Duplicates** (`duplicates`): two keys or elements with the same name; expected `$.path: duplicate key`.
- Escaping: XML entities and CDATA; CSV commas, quotes and line breaks in values.

Declared per format, so no shared case fails or passes for the wrong reason:
- `distinguishesQuotedValues`: true for JSON only. XML, CSV and parsed YAML can't tell `2` from `"2"`, so the "number written as text" cases run only where this is true. This is a limit of the format, not of the tests; document it.
- Empty values: in XML and CSV an empty element or cell means null, so shared samples don't use `""` for nullable fields (the round-trip case catches violations).
- Shape limits: formats that reject nested types (CSV) run the shared cases on a flat sample type.

Unchanged and format-independent: `SchemaGeneratorTest`, `SchemaGeneratorAdvancedTest`, the quote-matching tests in `SafeguardsTest`. The existing JSON tests stay as regression tests for the refactor. Format-specific edge cases (unclosed tags, column counts) stay in each format's own test file.

### Adding a format after phase 1
Checklist:
1. One subclass of `OutputFormat` in `core`: `displayName`, `parse`, `instructions`, and `requireSupported` if some types don't fit. Use `TextValues` if the format's values are untyped text.
2. One `FormatContractTest` subclass (a `render` function and a few malformed samples), plus tests for any format-specific edge cases.
3. A README row in the formats table.
4. Optional: demo `ErrorExplainer` rules for its syntax errors.

Strict checking, path errors, retries, the final decode, native-schema handling and grounding come from the shared code.

### Known limits of the generic design
- **Formats live in `core`.** `OutputFormat` stays sealed, so library users can't add their own formats from outside. Opening it up (making `parse` public and the class non-sealed) is possible later, but it makes `parse` part of the public API.
- **Native schemas are JSON Schema only.** `CompletionRequest.responseSchema` is a JSON Schema, which is all OpenAI and Gemini accept. If a future provider could enforce another format (for example a grammar), the request would need a more general field. Not needed now.
- **Formats must map to a tree of objects, lists and values.** Every data format does. Formats that can only hold part of that (like CSV) declare it in `requireSupported`.

## Phase 2: XML

**Supports:** nested objects, lists, optional and nullable fields, enums, primitives, sealed classes (`<type>` element, like JSON's `"type"` key).
**Rejects (requireSupported):** `Map` fields. Keys can be any text, and most text isn't a valid element name.

Conventions (given to the model in its instructions):
```xml
<result>
  <title>Gig</title>
  <seats>2</seats>
  <tags><item>live</item><item>jazz</item></tags>   <!-- lists: one <item> per element -->
  <venue><name>Hall</name><capacity>300</capacity></venue>
  <note/>                                            <!-- empty element = null (nullable fields only) -->
</result>
```
- Root element `<result>`; a top-level list is `<result><item>…</item></result>`.
- Leaving out an optional field uses its default (same as leaving out the key in JSON).
- No attributes.

Parser (JDK StAX, `javax.xml.stream`; no new dependency):
- A `List` field is always an array, even with one `<item>`.
- Syntax errors (unclosed or mismatched tags, text after the root, prose) → `XML syntax error at line N: …`.
- Repeated element for a non-list field → `$.title: duplicate key`. Attributes and stray text in objects are errors.
- **Security:** DTDs and external entities disabled (model output is untrusted; prevents XXE).
- Text values trimmed; entities and CDATA decoded normally.

## Phase 3: CSV

**Supports:**
- A flat class (fields are only primitives, enums or nullable versions of those) → exactly one data row.
- `List<FlatClass>` → zero or more rows.

**Rejects (requireSupported), with `UnsupportedTypeException` before any model call:** anything else, naming the field. For example: "CSV can only represent flat records: `Ticket.venue` is an object. Use JSON or XML for this type." Grounded extraction is rejected the same way.

Conventions:
```csv
title,seats,paid,note
"Gig, live",2,true,
```
- Header row required; names must match fields; any column order.
- Unknown column → unknown field. Missing column → missing field (an optional field's column may be left out to use its default).
- RFC 4180 quoting (commas, quote characters and line breaks inside quoted values).
- Empty cell → **null** for nullable fields, **empty string** for text fields, otherwise a type error (`$.seats: expected a whole number, got the text ""`).

Parser (hand-written, about 80 lines):
- Wrong column count → `CSV row 3 has 5 columns, but the header has 4`.
- Unclosed quote, missing header, duplicate header names.
- Zero or several data rows when the type is a single record.
- Rows map to `$[0]`, `$[1]`, …; messages also give the row number.

## Phase 4: Docs and demo
- README: "Output formats" section with what each format supports, the conventions above, the error for unsupported types, and which formats support grounding.
- KDoc on each format.
- Demo `ErrorExplainer`: XML and CSV syntax rules; "JSON syntax" label becomes "Syntax".
- Optional: scripted XML and CSV scenarios next to the YAML one.

## Phase 5: Tests (run in CI via `./gradlew build`)

| Test file | Covers |
|---|---|
| `XmlFormatTest` | Valid: nested, single-item and multi-item lists, optional left out, null, enum, sealed. Malformed: unclosed tag, mismatched tag, prose, attributes, external entity. Type errors: wrong type, missing, unknown, duplicate, with paths. Map field rejected |
| `CsvFormatTest` | Valid: single record, list, quoted commas, optional column left out, empty cell as null. Malformed: wrong column count, unclosed quote, no header, wrong row count. Type errors: `$[2].seats`. Unsupported types → `UnsupportedTypeException` |
| `FormatContractTest` + one subclass each for JSON, YAML, XML, CSV | The shared behavior from step 1e, identical for every format |
| `TextValuesTest` | Text-to-value rules; `"two"` stays text |
| `TypedLLMTest` additions | Retry flow for both formats (bad answer → error sent back → correct answer). `responseSchema` is null for XML and CSV. Unsupported CSV type never reaches the provider |
| Grounding tests | Grounded XML: valid quote, unsupported quote flagged, missing field. Grounded CSV rejected before any call |
| Existing tests | Unchanged and passing (JSON and YAML behave as before) |

## Order of work
1. Phase 1a, 1b, 1d (JSON and YAML on the pipeline). Run all existing tests; JSON tests must pass unchanged, YAML message tests updated on purpose.
2. Phase 1e: `FormatContractTest` with JSON and YAML subclasses.
3. Phase 1c (grounding through the format's parser). Existing grounding tests must pass.
4. Phase 2 (XML) with its tests and contract subclass.
5. Phase 3 (CSV) with its tests and contract subclass.
6. Phase 4 (docs and demo).

Baseline before any change (2026-12-06, local build): 91 tests, 87 passed, 4 skipped (live provider tests), 0 failed. The 5 newer commits on GitHub `main` don't touch `kotlin-library`.

## Decisions

Made:
- The model writes the requested format; the JSON tree is internal only.
- Grounding must work for XML (not just a loud error).
- Cross-check stays JSON.
- Error paths use the same `$.a.b[0]` style for every format.

Defaults, unless changed:
- XML: root `<result>`, list items `<item>`, empty element = null, no attributes, maps rejected.
- CSV empty cells: null for nullable, empty string for text, error otherwise.
- YAML moves onto the shared pipeline (required by the generic design; see 1a).
- `OutputFormat` stays sealed: formats are added inside `core` only.

Open:
- **CSV grounding:** implemented as the default (refused with a clear error before any call). Flattening the envelope into columns (`title.quote,title.value,…`) is a possible follow-up.
