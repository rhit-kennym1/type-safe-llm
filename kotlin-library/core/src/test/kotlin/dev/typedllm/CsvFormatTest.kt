package dev.typedllm

import dev.typedllm.fixtures.Booking
import dev.typedllm.fixtures.Gig
import dev.typedllm.fixtures.GigRow
import dev.typedllm.fixtures.Inventory
import dev.typedllm.fixtures.Level
import kotlinx.serialization.KSerializer
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.builtins.serializer
import kotlin.test.Test
import kotlin.test.assertContains
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith

/** CSV edge cases the shared contract can't generate: quoting, empty cells, row counts, supported shapes. */
class CsvFormatTest {
    private val csv = OutputFormat.CSV
    private val rows = ListSerializer(GigRow.serializer())

    private fun <T> error(serializer: KSerializer<T>, text: String): String =
        assertFailsWith<IllegalArgumentException> { csv.decode(serializer, text) }.message!!

    private fun unsupported(serializer: KSerializer<*>): String =
        assertFailsWith<UnsupportedTypeException> { csv.requireSupported(serializer.descriptor) }.message!!

    @Test
    fun `quoted values keep commas, doubled quotes and line breaks`() {
        val text = "title,seats,price,paid,level\n\"Hello, \"\"world\"\"\nagain\",2,1.5,true,LOW"
        assertEquals("Hello, \"world\"\nagain", csv.decode(GigRow.serializer(), text).title)
    }

    @Test
    fun `columns can come in any order, and an optional column can be left out`() {
        val text = "level,paid,price,seats,title\nHIGH,false,3,4,Gig"
        assertEquals(GigRow("Gig", 4, 3.0, false, Level.HIGH), csv.decode(GigRow.serializer(), text))
    }

    @Test
    fun `an empty cell is null for a nullable field, and a quoted empty cell is empty text`() {
        val header = "title,seats,price,paid,level,note\n"
        assertEquals(null, csv.decode(GigRow.serializer(), header + "Gig,2,1,true,LOW,").note)
        assertEquals("", csv.decode(GigRow.serializer(), header + "Gig,2,1,true,LOW,\"\"").note)
        assertEquals("", csv.decode(GigRow.serializer(), header + ",2,1,true,LOW,").title)
    }

    @Test
    fun `an empty cell for a number is a type error`() {
        assertContains(error(GigRow.serializer(), "title,seats,price,paid,level\nGig,,1,true,LOW"), "$.seats: expected a whole number, got the text \"\"")
    }

    @Test
    fun `unquoted values are trimmed`() {
        assertEquals(GigRow("Gig", 2, 1.0, true, Level.LOW), csv.decode(GigRow.serializer(), "title, seats, price, paid, level\nGig , 2 , 1 , true , LOW"))
    }

    @Test
    fun `a single record needs exactly one data row`() {
        assertContains(error(GigRow.serializer(), "title,seats,price,paid,level"), "Expected exactly one data row after the header, got 0")
        val two = "title,seats,price,paid,level\nA,1,1,true,LOW\nB,1,1,true,LOW"
        assertContains(error(GigRow.serializer(), two), "Expected exactly one data row after the header, got 2")
    }

    @Test
    fun `a list can have no rows`() {
        assertEquals(emptyList(), csv.decode(rows, "title,seats,price,paid,level\n"))
    }

    @Test
    fun `a wrong column count names the line, counting lines inside quoted values`() {
        val text = "title,seats,price,paid,level\n\"two\nlines\",1,1,true,LOW\nGig,1,1,true"
        assertContains(error(rows, text), "CSV line 4 has 4 values, but the header has 5 columns")
    }

    @Test
    fun `an unclosed quote names the line it started on`() {
        assertContains(error(rows, "title,seats,price,paid,level\nGig,1,1,true,LOW\n\"Gig,1"), "the quoted value starting on line 3 is never closed")
    }

    @Test
    fun `data without a header row is reported`() {
        assertContains(error(GigRow.serializer(), "Gig,2,1.5,true,LOW"), "Expected CSV, but the first line is not a header row of field names")
    }

    @Test
    fun `types CSV can't hold are rejected with the field that breaks the rule`() {
        assertEquals(
            "CSV can only represent flat records: `Gig.tags` is a list. Use JSON, YAML or XML for this type.",
            unsupported(Gig.serializer()),
        )
        assertContains(unsupported(Booking.serializer()), "`Booking.ticket` is a sealed type")
        assertContains(unsupported(Inventory.serializer()), "`Inventory.counts` is a map")
        assertContains(unsupported(ListSerializer(String.serializer())), "the target type is a list of plain values")
        assertContains(unsupported(String.serializer()), "CSV can only represent a flat record or a list of flat records")
    }

    @Test
    fun `instructions list the columns and their types`() {
        val text = csv.instructions(GigRow.serializer().descriptor)
        assertContains(text, "header row with the column names: title,seats,price,paid,level,note")
        assertContains(text, "level (one of LOW, HIGH)")
        assertContains(text, "note (text, optional: leave the column out to use the default, leave the cell empty for null)")
        assertContains(text, "exactly one line")
    }
}
