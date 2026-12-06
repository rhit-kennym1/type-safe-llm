package dev.typedllm.demoui

import dev.typedllm.OutputFormat
import kotlinx.serialization.KSerializer
import kotlinx.serialization.serializer
import kotlin.test.Test
import kotlin.test.assertEquals

/** Uses the library's real error messages, so these break if a dependency upgrade changes the wording. */
class ErrorExplainerTest {

    private fun errorFrom(format: OutputFormat, text: String, target: KSerializer<*> = serializer<Event>()): String =
        try {
            format.decode(target, text)
            error("Expected decoding to fail")
        } catch (e: IllegalArgumentException) {
            e.message.orEmpty()
        }

    private fun explain(format: OutputFormat, text: String) = ErrorExplainer.explain(errorFrom(format, text))

    @Test
    fun `missing field`() {
        assertEquals("Missing the date", explain(OutputFormat.JSON, """{"title":"Lunch","attendees":[]}"""))
    }

    @Test
    fun `several missing fields`() {
        assertEquals("Missing title and date", explain(OutputFormat.JSON, """{"attendees":[]}"""))
    }

    @Test
    fun `extra field`() {
        val text = """{"title":"Lunch","date":"Fri","attendees":[],"mood":"happy"}"""
        assertEquals("Has a field we didn't ask for: mood", explain(OutputFormat.JSON, text))
    }

    @Test
    fun `duplicate field`() {
        val text = """{"title":"Lunch","title":"Dinner","date":"Fri","attendees":[]}"""
        assertEquals("Gives the same field twice: title", explain(OutputFormat.JSON, text))
    }

    @Test
    fun `plain text`() {
        assertEquals("Plain text instead of structured data", explain(OutputFormat.JSON, "Sure! Lunch on Friday."))
    }

    @Test
    fun `missing field in YAML`() {
        assertEquals("Missing the date", explain(OutputFormat.YAML, "title: Lunch\nattendees: []"))
    }

    @Test
    fun `XML problems read the same as JSON ones`() {
        assertEquals("Missing the date", explain(OutputFormat.XML, "<result><title>Lunch</title><attendees/></result>"))
        assertEquals("Gives the same field twice: title", explain(OutputFormat.XML, "<result><title>A</title><title>B</title></result>"))
        assertEquals("The XML is broken (a syntax error)", explain(OutputFormat.XML, "<result><title>Lunch</result>"))
        assertEquals("Uses XML attributes instead of child elements", explain(OutputFormat.XML, """<result title="Lunch"></result>"""))
    }

    @Test
    fun `problems in a list say which entry, in any format`() {
        val csv = "date,merchant,amount,category\nnov 10,Amtrak,38.50,TRAVEL\nnov 11,Lou's,six,FOOD"
        assertEquals(
            "The amount in entry 2 should be a number, but it's the text \"six\"",
            ErrorExplainer.explain(errorFrom(OutputFormat.CSV, csv, serializer<List<Expense>>())),
        )
        val json = """[{"date":"nov 10","merchant":"Amtrak","amount":38.5,"category":"TRAVEL"},{"date":"nov 11","amount":1,"category":"FOOD"}]"""
        assertEquals("Missing the merchant in entry 2", ErrorExplainer.explain(errorFrom(OutputFormat.JSON, json, serializer<List<Expense>>())))
    }

    @Test
    fun `names the check that failed`() {
        assertEquals("Missing field", ErrorExplainer.check(errorFrom(OutputFormat.JSON, """{"title":"Lunch","attendees":[]}""")))
        assertEquals("Unknown field", ErrorExplainer.check(errorFrom(OutputFormat.JSON, """{"title":"L","date":"F","attendees":[],"mood":"x"}""")))
        assertEquals("Syntax", ErrorExplainer.check(errorFrom(OutputFormat.JSON, "Sure! Lunch on Friday.")))
        assertEquals("Syntax", ErrorExplainer.check(errorFrom(OutputFormat.XML, "<result><title>Lunch</result>")))
        assertEquals("Missing field", ErrorExplainer.check(errorFrom(OutputFormat.XML, "<result><title>Lunch</title><attendees/></result>")))
        assertEquals("Type or value", ErrorExplainer.check(errorFrom(OutputFormat.JSON, """{"title":"L","date":"F","attendees":"dana"}""")))
    }

    @Test
    fun `unrecognised errors fall back to a general description`() {
        assertEquals("Doesn't match the fields we asked for", ErrorExplainer.explain("something unexpected"))
    }
}
