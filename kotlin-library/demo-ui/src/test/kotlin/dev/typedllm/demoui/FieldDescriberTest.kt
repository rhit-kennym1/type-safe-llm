package dev.typedllm.demoui

import kotlinx.serialization.serializer
import kotlin.test.Test
import kotlin.test.assertEquals

class FieldDescriberTest {
    @Test
    fun `describes the event fields in plain words`() {
        assertEquals(
            listOf(
                FieldView("title", "text", required = true),
                FieldView("date", "text", required = true),
                FieldView("location", "text", required = false),
                FieldView("attendees", "list of text", required = true),
            ),
            FieldDescriber.describe(serializer<Event>().descriptor),
        )
    }

    @Test
    fun `a list of records is described by the fields of one entry`() {
        assertEquals(
            listOf("date", "merchant", "amount", "category", "note"),
            FieldDescriber.describe(serializer<List<Expense>>().descriptor).map { it.name },
        )
    }
}
