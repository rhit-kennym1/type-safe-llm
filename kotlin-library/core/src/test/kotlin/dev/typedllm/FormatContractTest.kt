package dev.typedllm

import dev.typedllm.fixtures.Booking
import dev.typedllm.fixtures.Gig
import dev.typedllm.fixtures.GigRow
import dev.typedllm.fixtures.Range
import dev.typedllm.fixtures.Visit
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.KSerializer
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.jupiter.api.Assumptions.assumeFalse
import org.junit.jupiter.api.Assumptions.assumeTrue
import kotlin.test.Test
import kotlin.test.assertContains
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * Behavior every output format must share. Each format adds one small subclass that supplies only what can't be
 * generated: the format itself, a few malformed answers and duplicate-key answers in its own syntax.
 * Everything else is written once, as trees, and rendered with the format's own [OutputFormat.write].
 *
 * A new format isn't done until its subclass passes. A case added here runs against every format.
 */
abstract class FormatContractTest {
    abstract val format: OutputFormat

    /** False for formats that only hold flat records (CSV): nested cases are skipped and replaced by a rejection test. */
    open val holdsNested: Boolean = true

    /** Answers with this format's own syntax errors (unclosed tags, wrong column counts, ...). */
    abstract val malformed: List<String>

    /** Answers that give one key twice, each with a line its error must contain. A tree can't hold a duplicate. */
    abstract val duplicates: List<Pair<String, String>>

    // ------------------------------------------------------------ samples, written once as trees

    private val record: KSerializer<Any?> get() = any(if (holdsNested) Gig.serializer() else GigRow.serializer())

    private val valid: JsonObject
        get() = buildJsonObject {
            put("title", "Jazz & blues night")
            put("seats", 2)
            put("price", 25.5)
            put("paid", true)
            put("level", "HIGH")
            put("note", "Front row")
            if (holdsNested) {
                put("tags", JsonArray(listOf(JsonPrimitive("live"), JsonPrimitive("jazz"))))
                put("venue", buildJsonObject { put("name", "Hall"); put("capacity", 300) })
            }
        }

    @Suppress("UNCHECKED_CAST")
    private fun any(serializer: KSerializer<*>) = serializer as KSerializer<Any?>

    private fun render(serializer: KSerializer<*>, tree: JsonElement) = format.write(serializer.descriptor, tree)

    private fun decode(serializer: KSerializer<*>, tree: JsonElement): Any? = format.decode(any(serializer), render(serializer, tree))

    /** Decodes, then writes the value back as a tree, to compare with what was rendered. */
    private fun roundTrip(serializer: KSerializer<*>, tree: JsonElement): JsonElement =
        Json.encodeToJsonElement(any(serializer), decode(serializer, tree))

    private fun problems(serializer: KSerializer<*>, text: String): List<String> =
        assertFailsWith<IllegalArgumentException> { format.decode(any(serializer), text) }.message!!.lines()

    private fun problems(tree: JsonElement, serializer: KSerializer<*> = record) = problems(serializer, render(serializer, tree))

    private fun JsonObject.with(key: String, value: JsonElement?): JsonObject =
        JsonObject(if (value == null) this - key else this + (key to value))

    // ------------------------------------------------------------ valid answers

    @Test
    fun `a valid answer decodes, and reading back what was written gives the same value`() {
        assertEquals(valid, roundTrip(record, valid))
    }

    @Test
    fun `a list field with one entry stays a list`() {
        assumeTrue(holdsNested, "format holds only flat records")
        val one = valid.with("tags", JsonArray(listOf(JsonPrimitive("solo"))))
        assertEquals(one, roundTrip(record, one))
    }

    @Test
    fun `null and left-out optional fields both give the default`() {
        val explicitNull = roundTrip(record, valid.with("note", JsonNull)) as JsonObject
        val leftOut = roundTrip(record, valid.with("note", null)) as JsonObject
        assertNull(explicitNull["note"])
        assertNull(leftOut["note"])
    }

    @Test
    fun `a code fence around the answer is removed`() {
        val fenced = "```${format.displayName.lowercase()}\n${render(record, valid)}\n```"
        assertEquals(valid, Json.encodeToJsonElement(record, format.decode(record, fenced)))
    }

    @Test
    fun `a list of records at the top level`() {
        val list = ListSerializer(GigRow.serializer())
        val rows = JsonArray(listOf(valid.flat(), valid.flat().with("title", JsonPrimitive("Second"))))
        assertEquals(rows, Json.encodeToJsonElement(any(list), decode(list, rows)))
        val bad = JsonArray(listOf(valid.flat(), valid.flat().with("seats", JsonPrimitive("two"))))
        assertContains(problems(bad, list), "$[1].seats: expected a whole number, got the text \"two\"")
    }

    private fun JsonObject.flat() = JsonObject(filterKeys { it != "tags" && it != "venue" })

    // ------------------------------------------------------------ type problems, same messages as JSON

    @Test
    fun `a missing field is reported by path`() {
        assertContains(problems(valid.with("title", null)), "$.title: required field is missing")
        if (holdsNested) {
            val noName = valid.with("venue", buildJsonObject { put("capacity", 300) })
            assertContains(problems(noName), "$.venue.name: required field is missing")
        }
    }

    @Test
    fun `an unknown field is reported by path`() {
        assertContains(problems(valid.with("mood", JsonPrimitive("good"))), "$.mood: unknown field")
    }

    @Test
    fun `wrong types are reported by path`() {
        val wrong = valid.with("seats", JsonPrimitive("two")).with("paid", JsonPrimitive("maybe")).with("price", JsonPrimitive("cheap"))
        val found = problems(wrong)
        assertContains(found, "$.seats: expected a whole number, got the text \"two\"")
        assertContains(found, "$.paid: expected true or false, got the text \"maybe\"")
        assertContains(found, "$.price: expected a number, got the text \"cheap\"")
    }

    @Test
    fun `several problems are reported together, not one per attempt`() {
        val wrong = valid.with("title", null).with("seats", JsonPrimitive("two")).with("mood", JsonPrimitive("good"))
        assertEquals(
            listOf(
                "$.mood: unknown field",
                "$.seats: expected a whole number, got the text \"two\"",
                "$.title: required field is missing",
            ),
            problems(wrong).drop(1).sorted(),
        )
    }

    @Test
    fun `an invalid enum value is reported`() {
        assertContains(problems(valid.with("level", JsonPrimitive("MEDIUM"))), "$.level: the text \"MEDIUM\" is not one of LOW, HIGH")
    }

    @Test
    fun `numbers and booleans written as text are rejected only where the format can tell`() {
        val quoted = valid.with("seats", JsonPrimitive("2")).with("paid", JsonPrimitive("true"))
        if (format.distinguishesQuotedValues) {
            assertContains(problems(quoted), "$.seats: expected a whole number, got the text \"2\"")
        } else {
            // In this format `2` and "2" are written the same way, so the value is accepted. Documented limit.
            assertEquals(valid, roundTrip(record, quoted))
        }
    }

    @Test
    fun `the example layout given in the prompt is itself a valid answer`() {
        val types = if (holdsNested) listOf(Gig.serializer(), Booking.serializer(), Visit.serializer()) else listOf(GigRow.serializer(), Visit.serializer())
        for (type in types + ListSerializer(GigRow.serializer())) {
            val example = format.write(type.descriptor, TextValues.example(type.descriptor))
            format.decode(any(type), example)
        }
    }

    @Test
    fun `sealed types are checked`() {
        assumeTrue(holdsNested, "format holds only flat records")
        val booking = Booking.serializer()
        val paid = buildJsonObject { put("id", 1); put("ticket", buildJsonObject { put("type", "paid"); put("amount", 12.5) }) }
        assertEquals(paid, roundTrip(booking, paid))
        val free = buildJsonObject { put("id", 2); put("ticket", buildJsonObject { put("type", "free") }) }
        assertEquals(free, roundTrip(booking, free))

        val untyped = paid.with("ticket", buildJsonObject { put("amount", 12.5) })
        assertContains(problems(untyped, booking), "$.ticket: missing \"type\", which must be one of free, paid")
        val unknownKind = paid.with("ticket", buildJsonObject { put("type", "gift"); put("amount", 12.5) })
        assertContains(problems(unknownKind, booking), "$.ticket.type: \"gift\" is not one of the allowed kinds: free, paid")
    }

    @Test
    fun `rules in init blocks still run`() {
        val error = assertFailsWith<IllegalArgumentException> {
            decode(Range.serializer(), buildJsonObject { put("min", 5); put("max", 1) })
        }
        assertContains(error.message!!, "min must not exceed max")
    }

    // ------------------------------------------------------------ malformed answers

    @Test
    fun `plain prose is reported as not being this format`() {
        val error = assertFailsWith<IllegalArgumentException> { format.decode(record, "Sure! The gig is on Friday, two seats.") }
        assertTrue(error.message!!.startsWith("Expected ${format.displayName}"), error.message)
    }

    @Test
    fun `malformed answers fail with a decode error, so they are retried`() {
        assertTrue(malformed.isNotEmpty())
        for (text in malformed) assertFailsWith<IllegalArgumentException>(text) { format.decode(record, text) }
    }

    @Test
    fun `duplicate keys are reported, not resolved silently`() {
        assertTrue(duplicates.isNotEmpty())
        for ((text, expected) in duplicates) {
            val error = assertFailsWith<IllegalArgumentException>(text) { format.decode(record, text) }
            assertContains(error.message!!, expected)
        }
    }

    // ------------------------------------------------------------ the retry loop

    @Test
    fun `the error goes back to the model and the corrected answer is accepted`() = runTest {
        val provider = FakeProvider(render(record, valid.with("title", null)), render(record, valid))
        val attempts = mutableListOf<Attempt>()
        val value = TypedLLM(provider, format = format, onAttempt = { attempts += it }).call("extract", record)

        assertEquals(valid, Json.encodeToJsonElement(record, value))
        assertEquals(2, attempts.size)
        assertEquals(render(record, valid.with("title", null)), attempts[0].rawOutput) // kept exactly as written
        assertContains(provider.received[1].messages.last().content, "$.title: required field is missing")
        assertContains(provider.received[0].messages.first().content, "Respond with ONLY a ${format.displayName} document")
        assertEquals(format.supportsNativeSchema, provider.received[0].responseSchema != null)
    }

    @Test
    fun `every attempt failing ends in a typed exception`() = runTest {
        val bad = render(record, valid.with("title", null))
        val e = assertFailsWith<TypedOutputException> { TypedLLM(FakeProvider(bad, bad), format = format, maxAttempts = 2).call("extract", record) }
        assertEquals(2, e.attempts.size)
    }

    @Test
    fun `types the format can't hold fail before the model is called`() = runTest {
        assumeFalse(holdsNested, "format holds nested data")
        val provider = FakeProvider()
        assertFailsWith<UnsupportedTypeException> { TypedLLM(provider, format = format).call("extract", Gig.serializer()) }
        assertTrue(provider.received.isEmpty())
    }

    // ------------------------------------------------------------ grounding

    private val source = "Design review on Nov 4. Eight of us, so 8 seats please."
    private val grounded = Safeguards(allowMissing = true, requireEvidence = true)

    private fun envelope(quote: String, value: JsonElement) = buildJsonObject { put("quote", quote); put("value", value) }

    private val groundedAnswer = buildJsonObject {
        put("title", envelope("Design review", JsonPrimitive("Design review")))
        put("date", envelope("Nov 4", JsonPrimitive("2026-11-04")))
        put("attendees", envelope("8 seats", JsonPrimitive(8)))
        put("room", envelope("", JsonNull))
    }

    private suspend fun extract(vararg answers: JsonObject): Extraction<Visit> =
        TypedLLM(FakeProvider(*answers.map { render(Visit.serializer(), it) }.toTypedArray()), format = format)
            .extract("extract", Visit.serializer(), source, grounded)

    @Test
    fun `grounded extraction checks quotes in this format`() = runTest {
        assumeTrue(holdsNested, "format holds only flat records")
        val complete = assertIs<Extraction.Complete<Visit>>(extract(groundedAnswer))
        assertEquals(Visit("Design review", "2026-11-04", 8), complete.value)

        val invented = groundedAnswer.with("title", envelope("Board meeting", JsonPrimitive("Board meeting")))
        assertEquals(listOf("title"), assertIs<Extraction.Ungrounded<Visit>>(extract(invented)).flagged)

        val noDate = groundedAnswer.with("date", envelope("", JsonNull))
        assertEquals(listOf("date"), assertIs<Extraction.Incomplete>(extract(noDate)).missing)
    }

    @Test
    fun `a grounded answer with the wrong structure is retried`() = runTest {
        assumeTrue(holdsNested, "format holds only flat records")
        val r = extract(buildJsonObject { put("title", "Design review") }, groundedAnswer)
        assertIs<Extraction.Complete<Visit>>(r)
        assertContains(r.attempts[0].error!!, "must be an object")
    }

    @Test
    fun `grounded extraction is refused before any call when the format can't hold it`() = runTest {
        assumeFalse(holdsNested, "format holds nested data")
        val provider = FakeProvider()
        val e = assertFailsWith<UnsupportedTypeException> {
            TypedLLM(provider, format = format).extract("extract", Visit.serializer(), source, grounded)
        }
        assertContains(e.message!!, "Evidence safeguards")
        assertTrue(provider.received.isEmpty())
    }
}

class JsonContractTest : FormatContractTest() {
    override val format = OutputFormat.JSON
    override val malformed = listOf("""{"title":"Gig"""", """{"title":"Gig",}""", """{"title" "Gig"}""")
    override val duplicates = listOf("""{"title":"A","title":"B","seats":2}""" to "$.title: duplicate key")
}

class YamlContractTest : FormatContractTest() {
    override val format = OutputFormat.YAML
    override val malformed = listOf("title: \"Gig\nseats: 2", "title: [Gig\nseats: 2", "title: Gig\n  seats: 2\n bad")
    override val duplicates = listOf(
        "title: A\ntitle: B\nseats: 2" to "$.title: duplicate key",
        "title: A\nvenue:\n  name: H\n  name: I" to "$.venue.name: duplicate key",
    )
}

class XmlContractTest : FormatContractTest() {
    override val format = OutputFormat.XML
    override val malformed = listOf(
        "<result><title>Gig</result>",                // mismatched closing tag
        "<result><title>Gig</title>",                 // root never closed
        "<result></result><result></result>",         // two roots
        "<result><title>A & B</title></result>",      // bare ampersand
    )
    override val duplicates = listOf("<result><title>A</title><title>B</title><seats>2</seats></result>" to "$.title: duplicate key")
}

class CsvContractTest : FormatContractTest() {
    override val format = OutputFormat.CSV
    override val holdsNested = false
    override val malformed = listOf(
        "title,seats\nGig,2,extra",                   // wrong column count
        "title,seats\n\"Gig,2",                       // quote never closed
        "title,seats\n\"Gig\"x,2",                    // text after a closing quote
    )
    override val duplicates = listOf("title,title,seats\nA,B,2" to "$.title: duplicate key")
}
