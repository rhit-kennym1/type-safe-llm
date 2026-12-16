package dev.typedllm.demoui

import dev.typedllm.Description
import kotlinx.serialization.Serializable

@Serializable
enum class Category { FOOD, TRAVEL, SUPPLIES, OTHER }

/** A flat record: every field is text, a number or an enum, so every format can hold it, CSV included. */
@Serializable
data class Expense(
    @Description("Date of the purchase, as written in the notes")
    val date: String,
    @Description("Where the money was spent")
    val merchant: String,
    @Description("Amount in US dollars")
    val amount: Double,
    val category: Category,
    @Description("Anything else worth noting")
    val note: String? = null,
)

/** Source shown under "Show code". Keep in sync with [Expense] above. */
internal val EXPENSE_SOURCE = """
    @Serializable
    enum class Category { FOOD, TRAVEL, SUPPLIES, OTHER }

    @Serializable
    data class Expense(
        @Description("Date of the purchase, as written in the notes")
        val date: String,
        @Description("Where the money was spent")
        val merchant: String,
        @Description("Amount in US dollars")
        val amount: Double,
        val category: Category,
        @Description("Anything else worth noting")
        val note: String? = null,   // optional
    )
""".trimIndent()

internal val EXPENSES_SOURCE = EXPENSE_SOURCE + "\n\n// The call asks for a list: llm.call<List<Expense>>(prompt)"
