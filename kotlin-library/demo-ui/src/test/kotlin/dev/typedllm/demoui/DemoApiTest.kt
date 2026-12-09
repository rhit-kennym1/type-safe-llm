package dev.typedllm.demoui

import io.ktor.client.request.get
import io.ktor.client.request.post
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsText
import io.ktor.http.ContentType
import io.ktor.http.HttpStatusCode
import io.ktor.http.contentType
import io.ktor.server.testing.ApplicationTestBuilder
import io.ktor.server.testing.testApplication
import kotlinx.serialization.json.Json
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertTrue

class DemoApiTest {
    /** Points live runs at a port nothing listens on, so tests never depend on Ollama. */
    private val unreachable = LiveConfig.fromEnvironment(mapOf("LIVE_BASE_URL" to "http://127.0.0.1:1/v1"))

    private fun ApplicationTestBuilder.start() = application { demoModule(unreachable) }

    private suspend fun ApplicationTestBuilder.runScenario(id: String): HttpResponse {
        start()
        return client.post("/api/scenarios/$id/run")
    }

    private suspend fun ApplicationTestBuilder.runLive(body: String): HttpResponse {
        start()
        return client.post("/api/live/run") {
            contentType(ContentType.Application.Json)
            setBody(body)
        }
    }

    private suspend fun HttpResponse.result(): RunResult = Json.decodeFromString<RunResult>(bodyAsText())

    @Test
    fun `self-correction shows each problem in plain words`() = testApplication {
        val result = runScenario("self-correction").result()

        assertEquals(listOf(false, false, true), result.attempts.map { it.accepted })
        assertEquals("Missing the date", result.attempts[1].problem)
        assertIs<Outcome.Success>(result.outcome)
    }

    @Test
    fun `xml scenario fixes a syntax error and a missing field`() = testApplication {
        val result = runScenario("xml").result()
        assertEquals("XML", result.format)
        assertEquals(listOf(false, false, true), result.attempts.map { it.accepted })
        assertEquals("The XML is broken (a syntax error)", result.attempts[0].problem)
        assertEquals("Missing the date", result.attempts[1].problem)
        assertIs<Outcome.Success>(result.outcome)
    }

    @Test
    fun `never-partial returns a failure`() = testApplication {
        val result = runScenario("never-partial").result()

        assertTrue(result.attempts.none { it.accepted })
        assertIs<Outcome.Failure>(result.outcome)
    }

    @Test
    fun `unknown scenario is not found`() = testApplication {
        assertEquals(HttpStatusCode.NotFound, runScenario("no-such-scenario").status)
    }

    @Test
    fun `serves the page, the target type and the scenarios`() = testApplication {
        start()
        assertEquals(HttpStatusCode.OK, client.get("/").status)
        assertTrue(client.get("/api/target").bodyAsText().contains("attendees"))
        assertTrue(client.get("/api/scenarios").bodyAsText().contains("self-correction"))
    }

    @Test
    fun `targets catalogue includes event, thread, and order`() = testApplication {
        start()
        val body = client.get("/api/targets").bodyAsText()
        assertTrue(body.contains("\"id\":\"event\""))
        assertTrue(body.contains("\"id\":\"thread\""))
        assertTrue(body.contains("\"id\":\"order\""))
        assertTrue(body.contains("\"id\":\"contract\""))
    }

    @Test
    fun `recursive scenario decodes a nested thread`() = testApplication {
        val result = runScenario("thread-nested").result()
        assertEquals(listOf(true), result.attempts.map { it.accepted })
        assertIs<Outcome.Success>(result.outcome)
    }

    @Test
    fun `polymorphic scenario fixes a missing discriminator`() = testApplication {
        val result = runScenario("pay-missing-type").result()
        // First attempt fails because the oneOf schema can't pick a branch; second attempt succeeds.
        assertEquals(listOf(false, true), result.attempts.map { it.accepted })
        assertIs<Outcome.Success>(result.outcome)
    }

    @Test
    fun `live run with an empty message is rejected`() = testApplication {
        assertEquals(HttpStatusCode.BadRequest, runLive("""{"prompt":"  ","modelId":"enforced"}""").status)
    }

    @Test
    fun `live run with an unknown class is rejected`() = testApplication {
        val response = runLive("""{"prompt":"lunch friday?","modelId":"enforced","targetId":"spaceship"}""")
        assertEquals(HttpStatusCode.BadRequest, response.status)
        assertTrue(response.bodyAsText().contains("spaceship"))
    }

    @Test
    fun `lists the formats the live tab offers`() = testApplication {
        start()
        val body = client.get("/api/live/formats").bodyAsText()
        for (id in listOf("json", "yaml", "xml", "csv")) assertTrue(body.contains("\"id\":\"$id\""), id)
    }

    @Test
    fun `live run with an unknown format is rejected`() = testApplication {
        val response = runLive("""{"prompt":"lunch friday?","modelId":"enforced","targetId":"event","format":"toml"}""")
        assertEquals(HttpStatusCode.BadRequest, response.status)
        assertTrue(response.bodyAsText().contains("toml"))
    }

    @Test
    fun `live run in a format that can't hold the class explains why, without calling the model`() = testApplication {
        // The provider is unreachable, so a 400 (not a 502) proves the model was never called.
        val response = runLive("""{"prompt":"lunch friday?","modelId":"enforced","targetId":"event","format":"csv"}""")
        assertEquals(HttpStatusCode.BadRequest, response.status)
        assertTrue(response.bodyAsText().contains("CSV can only represent flat records"))
    }

    @Test
    fun `csv scenario fixes a broken row and bad values`() = testApplication {
        val result = runScenario("csv").result()
        assertEquals("CSV", result.format)
        assertEquals(listOf(false, false, true), result.attempts.map { it.accepted })
        assertEquals("A CSV row has the wrong number of values", result.attempts[0].problem)
        assertTrue(result.attempts[1].error!!.contains("$[1].amount: expected a number, got the text \"six\""))
        assertTrue(result.attempts[1].error!!.contains("$[1].category: the text \"COFFEE\" is not one of FOOD, TRAVEL, SUPPLIES, OTHER"))
        assertEquals("The amount in entry 2 should be a number, but it's the text \"six\"", result.attempts[1].problem)
        assertIs<Outcome.Success>(result.outcome)
    }

    @Test
    fun `live run reports an unreachable provider`() = testApplication {
        val response = runLive("""{"prompt":"lunch friday?","modelId":"enforced","targetId":"order"}""")
        assertEquals(HttpStatusCode.BadGateway, response.status)
        assertTrue(response.bodyAsText().contains("Could not reach"))
    }
}
