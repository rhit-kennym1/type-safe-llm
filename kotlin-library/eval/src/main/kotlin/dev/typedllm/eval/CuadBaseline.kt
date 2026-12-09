package dev.typedllm.eval

import dev.typedllm.Description
import dev.typedllm.Provider
import dev.typedllm.Safeguards
import dev.typedllm.TypedLLM
import dev.typedllm.gemini.GeminiProvider
import dev.typedllm.openai.OpenAiProvider
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import java.io.File
import java.time.Duration

@Serializable
data class ContractTerms(
    @Description("Names of the parties who signed the contract")
    val parties: List<String>,
    @Description("The date of the contract, as YYYY-MM-DD")
    val agreementDate: String? = null,
    @Description("The date the contract takes effect, as YYYY-MM-DD")
    val effectiveDate: String? = null,
    @Description("When the initial term ends, as written in the contract")
    val expiration: String? = null,
    @Description("The renewal term after the initial term, as written")
    val renewalTerm: String? = null,
    @Description("Notice needed to stop renewal, as written")
    val noticePeriodToTerminateRenewal: String? = null,
    @Description("The state or country whose law governs the contract")
    val governingLaw: String? = null,
)

private val SETTINGS = mapOf(
    "off" to Safeguards.NONE,
    "missing+evidence" to Safeguards(allowMissing = true, requireEvidence = true),
)

private const val PROMPT = "Extract the contract terms from this contract.\n\n"

private fun provider(backend: String, model: String, native: Boolean): Provider = when (backend) {
    "ollama" -> OpenAiProvider(model, "ollama", native, "http://localhost:11434/v1", timeout = Duration.ofMinutes(5))
    "gemini" -> GeminiProvider.fromEnvironment(model, native)
    else -> error("Unknown provider $backend (use ollama or gemini)")
}

suspend fun runCuad(input: String, output: String, backend: String, model: String, native: Boolean) {
    val llm = TypedLLM(provider(backend, model, native))
    val contracts = File(input).readLines().filter { it.isNotBlank() }.map { Json.parseToJsonElement(it).jsonObject }

    File(output).bufferedWriter().use { out ->
        for ((i, contract) in contracts.withIndex()) {
            val title = contract.getValue("title").jsonPrimitive.content
            val text = contract.getValue("text").jsonPrimitive.content
            for ((setting, safeguards) in SETTINGS) {
                val start = System.currentTimeMillis()
                val result = try {
                    llm.extract<ContractTerms>(PROMPT + text, source = text, safeguards = safeguards)
                } catch (e: Exception) {
                    null.also { println("  $title [$setting] error: ${e.message}") }
                }
                val line = buildJsonObject {
                    put("title", title)
                    put("model", model)
                    put("setting", setting)
                    put("outcome", result?.let { it::class.simpleName } ?: "Error")
                    put("ms", System.currentTimeMillis() - start)
                    put("attempts", result?.attempts?.size ?: 0)
                    put("inputTokens", result?.attempts?.sumOf { it.usage?.inputTokens ?: 0 } ?: 0)
                    put("outputTokens", result?.attempts?.sumOf { it.usage?.outputTokens ?: 0 } ?: 0)
                    put("fields", buildJsonArray {
                        result?.fields?.forEach { f ->
                            add(buildJsonObject {
                                put("name", f.name)
                                put("status", f.status.name)
                                put("value", f.value ?: JsonNull)
                                put("quote", f.quote)
                                put("note", f.note)
                            })
                        }
                    })
                }
                out.write(line.toString())
                out.newLine()
                out.flush()
                println("${i + 1}/${contracts.size} $title [$setting] ${result?.let { it::class.simpleName } ?: "Error"}")
            }
        }
    }
}
