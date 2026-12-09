package dev.typedllm.eval

import kotlinx.coroutines.runBlocking

private const val USAGE = """Usage:
  cuad <cuad_subset.jsonl> <results.jsonl> <ollama|gemini> <model> [native]
      Runs every contract with safeguards off and with allowMissing + requireEvidence.
      Add "native" to send the schema to the provider (structured output).
  fuzzy <cuad_field_pairs.jsonl> <results.jsonl>
      Runs the library's quote and value checks on each pair, with no model call."""

fun main(args: Array<String>) = runBlocking {
    when (args.firstOrNull()) {
        "cuad" -> {
            require(args.size >= 5) { USAGE }
            runCuad(args[1], args[2], args[3], args[4], native = args.getOrNull(5) == "native")
        }
        "fuzzy" -> {
            require(args.size >= 3) { USAGE }
            runFuzzy(args[1], args[2])
        }
        else -> println(USAGE)
    }
}
