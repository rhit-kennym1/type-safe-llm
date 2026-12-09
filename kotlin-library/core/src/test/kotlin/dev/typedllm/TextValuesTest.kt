package dev.typedllm

import dev.typedllm.fixtures.Booking
import dev.typedllm.fixtures.Ticket
import kotlinx.serialization.builtins.serializer
import kotlinx.serialization.descriptors.SerialDescriptor
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonPrimitive
import kotlin.test.Test
import kotlin.test.assertEquals

class TextValuesTest {
    private fun typed(d: SerialDescriptor, text: String): JsonElement = TextValues.toElement(d, text)
    private fun isText(e: JsonElement) = e is JsonPrimitive && e.isString

    @Test
    fun `whole numbers become numbers only for number fields`() {
        val int = Int.serializer().descriptor
        assertEquals(false, isText(typed(int, "42")))
        assertEquals(false, isText(typed(int, "-7")))
        for (text in listOf("two", "4.5", "+5", "", " 4")) assertEquals(true, isText(typed(int, text)), text)
        assertEquals(true, isText(typed(String.serializer().descriptor, "42")))
    }

    @Test
    fun `decimals accept plain and exponent forms, but not NaN or Infinity`() {
        val double = Double.serializer().descriptor
        for (text in listOf("1.5", "-2", "1e3", "2.5E-4")) assertEquals(false, isText(typed(double, text)), text)
        for (text in listOf("NaN", "Infinity", "1,5", ".5")) assertEquals(true, isText(typed(double, text)), text)
    }

    @Test
    fun `only lowercase true and false are booleans`() {
        val bool = Boolean.serializer().descriptor
        assertEquals(JsonPrimitive(true), typed(bool, "true"))
        assertEquals(JsonPrimitive(false), typed(bool, "false"))
        for (text in listOf("True", "yes", "1")) assertEquals(true, isText(typed(bool, text)), text)
    }

    @Test
    fun `examples give a value of every shape`() {
        assertEquals(
            """{"id":1,"ticket":{"type":"free"}}""",
            TextValues.example(Booking.serializer().descriptor).toString(),
        )
        assertEquals(2, TextValues.branches(Ticket.serializer().descriptor).size)
    }
}
