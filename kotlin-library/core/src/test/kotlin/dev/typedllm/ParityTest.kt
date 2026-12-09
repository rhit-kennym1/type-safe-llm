package dev.typedllm

import java.nio.file.Files
import java.nio.file.Path
import java.nio.file.Paths
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.serializer
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNotNull
import kotlin.test.assertTrue
import kotlin.test.assertFailsWith

@Serializable
private enum class ParityPriority { LOW, HIGH }

@Serializable
private data class ParitySchemaRecord(
    val title: String,
    val priority: ParityPriority,
    val owner: String? = null,
)

@Serializable
private data class ParityRetryRecord(val title: String, val count: Int)

@Serializable
private data class ParityMeeting(
    val title: String,
    val date: String,
    val time: String,
    val attendees: Int,
    val room: String? = null,
)

@Serializable
private data class ParityLocationFact(val location: String)

@Serializable
private data class ParityDateFact(val date: String)

class ParityTest {
    private val shared: JsonObject by lazy {
        Json.parseToJsonElement(Files.readString(sharedCasesPath())).jsonObject
    }

    private val fixtures: JsonObject get() = shared["fixtures"]!!.jsonObject

    private fun fixture(name: String): JsonObject = fixtures[name]!!.jsonObject
    private fun JsonObject.string(name: String): String = this[name]!!.jsonPrimitive.content
    private fun JsonObject.strings(name: String): List<String> =
        this[name]!!.jsonArray.map { it.jsonPrimitive.content }

    private fun sharedCasesPath(): Path {
        val candidates = listOf(
            Paths.get("../parity/shared_cases.json"),
            Paths.get("parity/shared_cases.json"),
            Paths.get("../../parity/shared_cases.json"),
        )
        return candidates.firstOrNull { Files.exists(it) }
            ?: error("Could not find parity/shared_cases.json from ${Paths.get("").toAbsolutePath()}")
    }

    @Test
    fun `shared parity case catalogue contains every required case`() {
        val ids = shared["cases"]!!.jsonArray.map { it.jsonObject.string("id") }.toSet()
        assertEquals(
            setOf(
                "PARITY-SCHEMA-001",
                "PARITY-RETRY-001",
                "PARITY-RETRY-002",
                "PARITY-RETRY-003",
                "PARITY-SAFE-001",
                "PARITY-SAFE-002",
                "PARITY-SAFE-003",
                "PARITY-SAFE-004",
            ),
            ids,
        )
    }

    @Test
    fun `PARITY-SCHEMA-001 generate schema from a class`() {
        val expected = fixture("schema")
        val schema = SchemaGenerator.generate(serializer<ParitySchemaRecord>().descriptor)
        val required = schema["required"]!!.jsonArray.map { it.jsonPrimitive.content }.toSet()
        val properties = schema["properties"]!!.jsonObject
        val enumValues = properties["priority"]!!.jsonObject["enum"]!!.jsonArray
            .map { it.jsonPrimitive.content }

        assertEquals(expected.strings("required").toSet(), required)
        expected.strings("optional").forEach { assertFalse(it in required) }
        assertEquals(expected.strings("enum_values"), enumValues)
        assertEquals("false", schema["additionalProperties"]!!.jsonPrimitive.content)
    }

    @Test
    fun `PARITY-RETRY-001 validation error is sent back`() = runTest {
        val case = fixture("retry_error")
        val responses = case.strings("responses")
        val provider = FakeProvider(*responses.toTypedArray())
        val attempts = mutableListOf<Attempt>()

        val result: ParityRetryRecord = TypedLLM(provider, onAttempt = { attempts += it })
            .call(case.string("prompt"))

        assertEquals(2, result.count)
        assertEquals(2, attempts.size)
        val field = case.string("error_field")
        assertTrue(attempts.first().error.orEmpty().contains(field))
        assertTrue(provider.received[1].messages.last().content.contains(field))
    }

    @Test
    fun `PARITY-RETRY-002 attempt limit is respected`() = runTest {
        val case = fixture("retry_limit")
        val responses = case.strings("responses")
        val limit = case["max_attempts"]!!.jsonPrimitive.content.toInt()
        val provider = FakeProvider(*responses.toTypedArray())

        val error = assertFailsWith<TypedOutputException> {
            TypedLLM(provider, maxAttempts = limit).call<ParityRetryRecord>(case.string("prompt"))
        }

        assertEquals(limit, error.attempts.size)
        assertEquals(limit, provider.received.size)
    }

    @Test
    fun `PARITY-RETRY-003 every attempt is recorded`() = runTest {
        val case = fixture("attempt_recording")
        val responses = case.strings("responses")
        val attempts = mutableListOf<Attempt>()
        val provider = FakeProvider(*responses.toTypedArray())

        TypedLLM(provider, onAttempt = { attempts += it }).call<ParityRetryRecord>(case.string("prompt"))

        assertEquals(case["expected_attempts"]!!.jsonPrimitive.content.toInt(), attempts.size)
        assertEquals(listOf(1, 2, 3), attempts.map { it.number })
        assertEquals(responses, attempts.map { it.rawOutput })
        assertTrue(attempts.last().succeeded)
    }

    @Test
    fun `PARITY-SAFE-001 allow missing`() = runTest {
        val case = fixture("allow_missing")
        val result = TypedLLM(FakeProvider(case.string("response"))).extract<ParityMeeting>(
            case.string("prompt"),
            source = case.string("source"),
            safeguards = Safeguards(allowMissing = true, requireEvidence = true),
        )

        val incomplete = assertIs<Extraction.Incomplete>(result)
        assertEquals(case.strings("missing_required"), incomplete.missing)
        assertFalse("room" in incomplete.missing)
    }

    @Test
    fun `PARITY-SAFE-002 evidence quotes`() = runTest {
        val case = fixture("evidence_quote")
        val result = TypedLLM(FakeProvider(case.string("response"))).extract<ParityMeeting>(
            case.string("prompt"),
            source = case.string("source"),
            safeguards = Safeguards(allowMissing = true, requireEvidence = true),
        )

        val complete = assertIs<Extraction.Complete<ParityMeeting>>(result)
        val report = complete.fields.first { it.name == case.string("field") }
        assertEquals(case.string("quote"), report.quote)
        assertEquals(null, report.note)
    }

    @Test
    fun `PARITY-SAFE-003 fuzzy matching corrects spelling`() = runTest {
        val case = fixture("fuzzy_spelling")
        val result = TypedLLM(FakeProvider(case.string("response"))).extract<ParityLocationFact>(
            case.string("prompt"),
            source = case.string("source"),
            safeguards = Safeguards(allowMissing = true, requireEvidence = true),
        )

        val complete = assertIs<Extraction.Complete<ParityLocationFact>>(result)
        assertEquals(case.string("expected_value"), complete.value.location)
        val report = complete.fields.first { it.name == case.string("field") }
        assertEquals(case.string("expected_value"), report.value?.jsonPrimitive?.content)
        assertNotNull(report.note)
        assertTrue(report.note!!.contains("corrected to the source's spelling"))

        val wrongDigits = TypedLLM(FakeProvider(case.string("wrong_digit_response"))).extract<ParityLocationFact>(
            case.string("prompt"),
            source = case.string("source"),
            safeguards = Safeguards(allowMissing = true, requireEvidence = true),
        )
        val ungrounded = assertIs<Extraction.Ungrounded<ParityLocationFact>>(wrongDigits)
        assertEquals(listOf(case.string("field")), ungrounded.flagged)
    }

    @Test
    fun `PARITY-SAFE-004 targeted retry`() = runTest {
        val case = fixture("targeted_retry")
        val responses = case.strings("responses")
        val provider = FakeProvider(*responses.toTypedArray())
        val result = TypedLLM(provider).extract<ParityDateFact>(
            case.string("prompt"),
            source = case.string("source"),
            safeguards = Safeguards(
                allowMissing = true,
                requireEvidence = true,
                targetedRetry = true,
            ),
        )

        val incomplete = assertIs<Extraction.Incomplete>(result)
        val field = case.string("field")
        assertEquals(listOf(field), incomplete.missing)
        assertEquals(case["expected_attempts"]!!.jsonPrimitive.content.toInt(), incomplete.attempts.size)
        val followUp = provider.received[1].messages.last().content
        assertTrue(followUp.contains(field))
        assertTrue(followUp.contains("not supported by the source"))
    }
}
