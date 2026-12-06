# typed-llm

Ask an LLM for a Kotlin type. Get back a validated instance of that type, or a typed exception. Never a half-parsed object, never a stray `null`.

```kotlin
@Serializable data class Contract(val parties: List<String>, val effectiveDate: String, val totalValue: Double)

val llm = TypedLLM(provider, format = OutputFormat.YAML, maxAttempts = 3)
val contract: Contract = llm.call("Extract the contract terms from: ...")
```

## Modules
- **`core`** is the library: schema generation, strict decoding, and the self-correcting retry loop.
- **`provider-openai`** connects to OpenAI (or any OpenAI-compatible API). It can use native structured output on models that support it, or prompt-only mode on models that don't.
- **`demo-ui`** is a local web demo. A small Ktor server runs scripted scenarios through `core` and serves a page that shows each attempt.

## The guarantee
`call<T>()` either returns a `T` that fully satisfies the type (every required field present, correct types, valid enum values, no unknown fields) or throws `TypedOutputException` with every attempt recorded. This holds in every output format (see below).

## Output formats
Pick one with `TypedLLM(provider, format = OutputFormat.XML)`. The model writes that format directly. Every format goes through the same strict check as JSON: wrong types, missing fields, unknown fields, invalid enum values and duplicates are all reported together, each with a path like `$.venue.capacity`, and sent back to the model on retry.

| Format | Can represent | Provider-enforced schema | Evidence safeguards |
|---|---|---|---|
| `JSON` (default) | any type | yes | yes |
| `YAML` | any type | no | yes |
| `XML` | nested objects, lists, optional and nullable fields, enums, sealed types (no maps) | no | yes |
| `CSV` | a flat record, or a list of flat records | no | no |

**XML conventions.** The root element is `<result>`. Each field is a child element named after the field. A list holds one `<item>` per entry. An empty element (`<note/>`) is null for a nullable field. Leaving out an optional field uses its default. A sealed type names its kind in a `<type>` element. Attributes aren't allowed, and DOCTYPE declarations and external entities are refused.

```xml
<result>
  <title>Gig</title>
  <seats>2</seats>
  <tags><item>live</item><item>jazz</item></tags>
  <venue><name>Hall</name><capacity>300</capacity></venue>
</result>
```

**CSV conventions.** A header row of field names (any order), then one row for a single record, or one row per entry for a list. Values are quoted per RFC 4180 when they contain commas, quotes or line breaks. An empty cell is null for a nullable field. An optional field's column can be left out.

**Types CSV can't represent.** A flat record has only text, number, boolean and enum fields (nullable or not). Anything else fails before the model is called, with an `UnsupportedTypeException` that names the field:

```
CSV can only represent flat records: `Gig.tags` is a list. Use JSON, YAML or XML for this type.
```

Evidence safeguards (`allowMissing`, `requireEvidence`) wrap each field in a quote-and-value object, which CSV can't hold, so they're refused for CSV in the same way.

**Numbers written as text.** Only JSON can tell `2` from `"2"`. In YAML, XML and CSV the two look the same once parsed, so `2` is accepted for a number field however it's written. Anything that isn't a number (`two`) is still reported.

## Commands (run from this folder)
```
.\gradlew.bat test              # all tests, both modules
.\gradlew.bat :demo-ui:run      # start the demo, then open http://localhost:8080
```

### Live model tab (free, runs locally)
1. Install Ollama from https://ollama.com and start it.
2. Download the default model once: `ollama pull llama3.2:3b`
3. Run the demo and open the Live model tab.
4. Pick a class, the **format the model writes** (JSON, YAML, XML or CSV) and a model. Formats that can't hold the chosen class are greyed out; CSV is offered for the flat `Expense` and `Expense list` classes. Only JSON can be enforced by the provider, so with the other formats every answer relies on the library's checks.

Any OpenAI-compatible endpoint works instead: set `LIVE_BASE_URL`, `LIVE_API_KEY` and `LIVE_MODEL` before starting the demo.

### Live tests against OpenAI
Skipped by default so normal runs and CI cost nothing. To run them (PowerShell):
```
$env:OPENAI_API_KEY = "sk-..."
$env:TYPED_LLM_LIVE = "1"
.\gradlew.bat :provider-openai:test --tests "*Live*" --rerun
```
