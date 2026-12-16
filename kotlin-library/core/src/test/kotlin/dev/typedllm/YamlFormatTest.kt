package dev.typedllm

import dev.typedllm.fixtures.Booking
import dev.typedllm.fixtures.Ticket
import kotlin.test.Test
import kotlin.test.assertEquals

/** YAML edge cases: the shared contract covers the rest. */
class YamlFormatTest {
    @Test
    fun `a sealed type can be given as a type key or as a kaml tag`() {
        val viaKey = "id: 1\nticket:\n  type: paid\n  amount: 12.5"
        val viaTag = "id: 1\nticket: !<paid>\n  amount: 12.5"
        assertEquals(Booking(1, Ticket.Paid(12.5)), OutputFormat.YAML.decode(Booking.serializer(), viaKey))
        assertEquals(Booking(1, Ticket.Paid(12.5)), OutputFormat.YAML.decode(Booking.serializer(), viaTag))
    }
}
