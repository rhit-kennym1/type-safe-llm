package dev.typedllm.eval

import dev.typedllm.FakeProvider
import dev.typedllm.FieldStatus
import dev.typedllm.Safeguards
import dev.typedllm.TypedLLM
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import java.io.File

/** One field, so each pair runs through the same quote and value checks a real extraction uses. */
@Serializable
data class Claimed(val value: String)

/**
 * For each pair, pretend the model answered with the pair's premise as its quote and the pair's value,
 * then record whether the library marks the field FOUND (supported) or not.
 */
suspend fun runFuzzy(input: String, output: String) {
    val pairs = File(input).readLines().filter { it.isNotBlank() }.map { Json.parseToJsonElement(it).jsonObject }
    val evidence = Safeguards(requireEvidence = true)

    File(output).bufferedWriter().use { out ->
        for (pair in pairs) {
            val premise = pair.getValue("premise").jsonPrimitive.content
            val value = pair.getValue("value").jsonPrimitive.content
            val answer = buildJsonObject {
                put("value", buildJsonObject {
                    put("quote", premise)
                    put("value", value)
                })
            }
            val llm = TypedLLM(FakeProvider(answer.toString()), maxAttempts = 1)
            val start = System.nanoTime()
            val result = llm.extract<Claimed>("unused", source = premise, safeguards = evidence)
            val field = result.fields.firstOrNull()
            val line = buildJsonObject {
                put("supported", field?.status == FieldStatus.FOUND)
                put("status", field?.status?.name ?: "NONE")
                put("note", field?.note)
                put("ms", (System.nanoTime() - start) / 1_000_000.0)
            }
            out.write(line.toString())
            out.newLine()
        }
    }
    println("${pairs.size} pairs checked, results in $output")
}
