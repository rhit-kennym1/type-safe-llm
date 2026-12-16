package dev.typedllm.fixtures

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

// Types used by FormatContractTest and the per-format tests.

@Serializable
enum class Level { LOW, HIGH }

@Serializable
data class Venue(val name: String, val capacity: Int)

/** Nested record: for formats that can hold objects and lists inside a record. */
@Serializable
data class Gig(
    val title: String,
    val seats: Int,
    val price: Double,
    val paid: Boolean,
    val level: Level,
    val note: String? = null,
    val tags: List<String> = emptyList(),
    val venue: Venue,
)

/** Flat record: the same fields without nesting, so every format (CSV included) can hold it. */
@Serializable
data class GigRow(
    val title: String,
    val seats: Int,
    val price: Double,
    val paid: Boolean,
    val level: Level,
    val note: String? = null,
)

@Serializable
sealed interface Ticket {
    @Serializable
    @SerialName("free")
    data object Free : Ticket

    @Serializable
    @SerialName("paid")
    data class Paid(val amount: Double) : Ticket
}

@Serializable
data class Booking(val id: Int, val ticket: Ticket)

@Serializable
data class Range(val min: Int, val max: Int) {
    init {
        require(min <= max) { "min must not exceed max" }
    }
}

/** Target for grounded extraction tests. */
@Serializable
data class Visit(val title: String, val date: String, val attendees: Int, val room: String? = null)

@Serializable
data class Inventory(val counts: Map<String, Int>)
