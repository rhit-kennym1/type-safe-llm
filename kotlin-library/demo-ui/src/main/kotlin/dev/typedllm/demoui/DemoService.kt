package dev.typedllm.demoui

import dev.typedllm.Attempt
import dev.typedllm.Completion
import dev.typedllm.CompletionRequest
import dev.typedllm.Extraction
import dev.typedllm.FakeProvider
import dev.typedllm.FieldReport
import dev.typedllm.OutputFormat
import dev.typedllm.Provider
import dev.typedllm.Safeguards
import dev.typedllm.SchemaGenerator
import dev.typedllm.TypedLLM
import kotlinx.serialization.ExperimentalSerializationApi
import kotlinx.serialization.KSerializer
import kotlinx.serialization.descriptors.SerialDescriptor
import kotlinx.serialization.json.Json
import kotlinx.serialization.serializer

/**
 * Wraps a provider and keeps every request the library sends, so the page can show exactly what the
 * model received on each attempt: the system prompt with the schema, the user's prompt, and the corrections.
 */
private class RecordingProvider(private val delegate: Provider) : Provider {
    val requests = mutableListOf<CompletionRequest>()

    override val id: String get() = delegate.id

    override suspend fun complete(request: CompletionRequest): String {
        requests += request
        return delegate.complete(request)
    }

    override suspend fun completeWithUsage(request: CompletionRequest): Completion {
        requests += request
        return delegate.completeWithUsage(request)
    }
}

internal fun SafeguardsView.toSafeguards() = Safeguards(allowMissing, requireEvidence, targetedRetry, crossCheck)

/** The formats the Live tab offers, by the id the page sends. */
internal object DemoFormats {
    private val entries: List<Pair<FormatView, OutputFormat>> = listOf(
        FormatView("json", "JSON", "Any class. The only format providers can enforce while the model writes.", nativeSchema = true) to OutputFormat.JSON,
        FormatView("yaml", "YAML", "Any class. Checked by the library only.", nativeSchema = false) to OutputFormat.YAML,
        FormatView("xml", "XML", "Any class without maps. Root <result>, one <item> per list entry. Checked by the library only.", nativeSchema = false) to OutputFormat.XML,
        FormatView("csv", "CSV", "Flat records or lists of them only. A header row, then one row per record. Checked by the library only.", nativeSchema = false) to OutputFormat.CSV,
    )
    private val byId = entries.associate { (view, format) -> view.id to format }

    val views: List<FormatView> = entries.map { it.first }

    fun find(id: String): OutputFormat? = byId[id]

    /** Ids of the formats that can represent [descriptor]. */
    fun supporting(descriptor: SerialDescriptor): List<String> = entries
        .filter { (_, format) -> runCatching { format.requireSupported(descriptor) }.isSuccess }
        .map { it.first.id }
}

private fun FieldReport.toView() = FieldReportView(name, status.name.lowercase(), value, quote, note)

/**
 * One target type the demo can extract into. The service holds a registry of these so new
 * target types (recursive, polymorphic, etc.) can be shown without changing the pipeline.
 */
@OptIn(ExperimentalSerializationApi::class) // descriptor.serialName, for the class name shown on the page
private class TargetEntry<T>(
    val id: String,
    val displayName: String,
    val source: String,
    val note: String,
    val livePrompt: String,
    val serializer: KSerializer<T>,
    /** Shown as llm.call<className>(prompt); defaults to the class's simple name. */
    className: String = serializer.descriptor.serialName.substringAfterLast('.'),
) {
    val view: TargetType = TargetType(
        id = id,
        name = displayName,
        fields = FieldDescriber.describe(serializer.descriptor),
        source = source,
        schema = SchemaGenerator.generate(serializer.descriptor),
        note = note,
        livePrompt = livePrompt,
        className = className,
        formats = DemoFormats.supporting(serializer.descriptor),
    )

    /**
     * Calls the real library with [prompt] exactly as given, against a scripted or live provider.
     * Always goes through [TypedLLM.extract]; with every safeguard off that is the same loop as [TypedLLM.call].
     * The prompt is also the source that evidence quotes are checked against.
     */
    suspend fun run(
        provider: Provider,
        format: OutputFormat,
        prompt: String,
        maxAttempts: Int,
        model: String? = null,
        enforced: Boolean = false,
        safeguards: SafeguardsView = SafeguardsView(),
    ): RunResult {
        val recorder = RecordingProvider(provider)
        val llm = TypedLLM(recorder, format, maxAttempts)
        val extraction = llm.extract(prompt, serializer, source = prompt, safeguards = safeguards.toSafeguards())
        val outcome = when (extraction) {
            is Extraction.Complete -> Outcome.Success(Json.encodeToJsonElement(serializer, extraction.value))
            is Extraction.Ungrounded -> Outcome.Unverified(Json.encodeToJsonElement(serializer, extraction.value), extraction.flagged)
            is Extraction.Incomplete -> Outcome.Incomplete(extraction.partial, extraction.missing)
            is Extraction.Failed -> Outcome.Failure(extraction.attempts.size)
        }
        val views = extraction.attempts.mapIndexed { i, attempt -> attempt.toView(newMessages(recorder.requests, i)) }
        val crossCheck = extraction.crossCheck?.let { cc ->
            val sent = recorder.requests.lastOrNull()?.messages.orEmpty().map { SentMessage(it.role.name.lowercase(), it.content) }
            cc.toView(sent).copy(check = if (cc.error != null) "Cross-check" else null)
        }
        // Providers only enforce JSON: for other formats the schema goes into the prompt only, whatever the model setting.
        val schemaEnforced = enforced && format.supportsNativeSchema
        return RunResult(format.displayName, views, outcome, id, model, schemaEnforced, safeguards, extraction.fields.map { it.toView() }, crossCheck)
    }

    /** Messages request [index] added on top of the request before it. */
    private fun newMessages(requests: List<CompletionRequest>, index: Int): List<SentMessage> {
        val current = requests.getOrNull(index)?.messages ?: return emptyList()
        val before = if (index == 0) 0 else requests[index - 1].messages.size
        return current.drop(before).map { SentMessage(it.role.name.lowercase(), it.content) }
    }

    private fun Attempt.toView(sent: List<SentMessage>) = AttemptView(
        number = number,
        output = rawOutput,
        accepted = succeeded,
        problem = error?.let(ErrorExplainer::explain),
        error = error,
        check = error?.let(ErrorExplainer::check),
        sent = sent,
        durationMs = durationMs,
        inputTokens = usage?.inputTokens,
        outputTokens = usage?.outputTokens,
    )
}

/** Runs messages through the real library, with a scripted or a live model, and returns API shapes. */
class DemoService(
    private val live: LiveConfig,
    private val scenarios: List<Scenario> = Scenarios.all,
) {
    // The targets catalogue: order matters, "event" is kept first as the default so the
    // existing API shape (/api/target) still has an obvious answer.
    private val targetEntries: List<TargetEntry<*>> = listOf(
        TargetEntry(
            id = "event",
            displayName = "Event",
            source = EVENT_SOURCE,
            note = "A plain record pulled out of a casual message.",
            livePrompt = LivePrompts.EVENT,
            serializer = serializer<Event>(),
        ),
        TargetEntry(
            id = "contract",
            displayName = "Contract",
            source = CONTRACT_SOURCE,
            note = "Nested objects, a list of clauses and an enum, from the contract-processing use case.",
            livePrompt = LivePrompts.CONTRACT,
            serializer = serializer<Contract>(),
        ),
        TargetEntry(
            id = "thread",
            displayName = "Comment thread",
            source = THREAD_SOURCE,
            note = "A recursive type — comments contain replies that are themselves comments. The library emits \$defs/\$ref so the shape is defined once and referenced wherever it appears.",
            livePrompt = LivePrompts.THREAD,
            serializer = serializer<CommentNode>(),
        ),
        TargetEntry(
            id = "order",
            displayName = "Order with payment",
            source = ORDER_SOURCE,
            note = "A sealed hierarchy — payment can be a card, bank transfer, or cash. The library emits oneOf with each branch pinning the discriminator value.",
            livePrompt = LivePrompts.ORDER,
            serializer = serializer<Order>(),
        ),
        TargetEntry(
            id = "expense",
            displayName = "Expense",
            source = EXPENSE_SOURCE,
            note = "A flat record: text, a number and an enum, nothing nested. Every format can hold it, CSV included.",
            livePrompt = LivePrompts.EXPENSE,
            serializer = serializer<Expense>(),
        ),
        TargetEntry(
            id = "expenses",
            displayName = "Expense list",
            source = EXPENSES_SOURCE,
            note = "A list of flat records, the shape CSV is made for: one row per expense. Safeguards apply to single records, so they aren't used for a list.",
            livePrompt = LivePrompts.EXPENSES,
            serializer = serializer<List<Expense>>(),
            className = "List<Expense>",
        ),
    )

    private val targetsById: Map<String, TargetEntry<*>> = targetEntries.associateBy { it.id }

    /** Kept for backward compatibility: the first target is treated as the default. */
    val target: TargetType get() = targetEntries.first().view

    fun targets(): List<TargetType> = targetEntries.map { it.view }

    fun hasTarget(id: String): Boolean = id in targetsById

    fun scenarios(): List<ScenarioSummary> = scenarios.map(Scenario::summary)

    fun liveModels(): List<LiveModelSummary> = live.models.map(LiveModel::summary)

    fun liveFormats(): List<FormatView> = DemoFormats.views

    fun hasFormat(id: String): Boolean = DemoFormats.find(id) != null

    /** Returns null if no scenario has this id. */
    suspend fun runScenario(id: String): RunResult? {
        val scenario = scenarios.find { it.id == id } ?: return null
        val entry = targetsById[scenario.targetId] ?: return null
        return entry.run(
            provider = FakeProvider(*scenario.modelAnswers.toTypedArray()),
            format = scenario.format,
            prompt = "$SCENARIO_INSTRUCTION\n\n${scenario.message}",
            maxAttempts = MAX_ATTEMPTS,
        )
    }

    /**
     * Sends [prompt] unchanged as the user message and decodes into the chosen target, in the chosen format,
     * with the chosen safeguards. Returns null if the model, target or format is unknown.
     * Provider failures surface as ProviderException. A format that can't hold the target (or the safeguards'
     * quote-and-value wrapper) throws UnsupportedTypeException before the model is called.
     */
    suspend fun runLive(
        prompt: String,
        modelId: String,
        targetId: String,
        safeguards: SafeguardsView = SafeguardsView(),
        formatId: String = "json",
    ): RunResult? {
        val entry = targetsById[targetId] ?: return null
        val model = live.models.find { it.id == modelId } ?: return null
        val format = DemoFormats.find(formatId) ?: return null
        return entry.run(live.providerFor(model), format, prompt, MAX_ATTEMPTS, model.model, model.enforceSchema, safeguards)
    }

    private companion object {
        const val MAX_ATTEMPTS = 3
        const val SCENARIO_INSTRUCTION = "Pull the structured data out of this message:"
    }
}

/** Starting prompts for the Live tab: an instruction plus realistic input. Editable on the page. */
internal object LivePrompts {
    val EVENT = """
        Extract the event from this message.

        hey all, moving the capstone sync to friday oct 30 at 2pm in moench hall F-217. dana, luis and priya can make it, sam is out
    """.trimIndent()

    val CONTRACT = """
        Extract the contract from this excerpt.

        This Services Agreement takes effect on March 1, 2026 between Acme Labs LLC and Campus Tech Inc.
        Acme Labs will pay Campus Tech a total of 48,000 US dollars for the work described below.
        Payment: invoices are due within 30 days of receipt.
        Termination: either party may end this agreement with 60 days' written notice.
        Confidentiality: both parties will keep shared data confidential for three years after termination.
        This agreement is governed by the laws of the State of Indiana.
    """.trimIndent()

    val THREAD = """
        Turn this chat log into a comment thread. Keep each reply nested under the comment it answers.

        dana: thoughts on the redesign?
          luis (replying to dana): love the colors
            sam (replying to luis): agreed, the greens pop
          dana (replying to her own post): the sidebar feels cramped though
            priya (replying to that): could we collapse it on small screens?
    """.trimIndent()

    val EXPENSE = """
        Extract the expense from this message.

        grabbed lunch at Moe's on nov 12 for the team, came to 42.80 with tip. client meeting so it's billable
    """.trimIndent()

    val EXPENSES = """
        List every expense in these notes.

        trip notes - nov 10: train to chicago 38.50. nov 10: coffee at Intelligentsia, 6.25.
        nov 11: printed posters at FedEx, 64.00 (for the capstone showcase, "final" version). nov 11: dinner at Lou's 31.90
    """.trimIndent()

    val ORDER = """
        Extract the order from this receipt.

        CAMPUS STORE · Order ORD-2041
        2 x Engineering notebook ........ 18.00
        1 x Graph paper pad ............. 5.50
        TOTAL ........................... 23.50
        Paid with VISA ending in 4242 · Cardholder: A. LEE
    """.trimIndent()
}
