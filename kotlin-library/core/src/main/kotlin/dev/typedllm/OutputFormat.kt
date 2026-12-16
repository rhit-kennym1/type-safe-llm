package dev.typedllm

import kotlinx.serialization.KSerializer
import kotlinx.serialization.descriptors.SerialDescriptor
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement

/**
 * A wire format the model writes in.
 *
 * Every format goes through the same pipeline: the model's text is parsed into a [JsonElement] tree, the tree is
 * checked against the target type by [StrictJson.check], and only then decoded. So every format gets the same
 * strictness and the same error messages: wrong types, missing fields, unknown fields, invalid enum values and
 * sealed-type problems are all reported together, each with a `$.path`, and sent back to the model on retry.
 * The tree is internal: the model only ever writes, and sees, its own format.
 *
 * | Format | Shapes it can hold | Provider-enforced schema |
 * |---|---|---|
 * | [JSON] | everything | yes |
 * | [YAML] | everything | no |
 * | [XML]  | everything except maps | no |
 * | [CSV]  | a flat record, or a list of flat records | no |
 *
 * Adding a format means adding one subclass here: [parse] (text to tree, reporting syntax errors), [write]
 * (tree to text, used for prompt examples and tests), [instructions] and, if some types don't fit, [requireSupported].
 */
sealed class OutputFormat {
    abstract val displayName: String

    /** True when providers can enforce the schema during generation (JSON only, since that's all provider APIs accept). */
    open val supportsNativeSchema: Boolean get() = false

    /**
     * True when the format can tell a number or boolean from the same characters written as text (`2` vs `"2"`).
     * Only JSON can; in YAML, XML and CSV `2` is accepted for a number field because quoting isn't visible after parsing.
     */
    open val distinguishesQuotedValues: Boolean get() = false

    /** Throws [UnsupportedTypeException] for types this format can't represent. Called before any model call. */
    open fun requireSupported(descriptor: SerialDescriptor) {}

    /** Format-specific rules for the prompt (layout conventions, an example). Empty when the schema says enough. */
    internal open fun instructions(descriptor: SerialDescriptor): String = ""

    /**
     * Turns the model's text into a tree. Throws [IllegalArgumentException] for syntax errors and anything a tree
     * can't hold (duplicates). Type problems are left in the tree for [StrictJson.check] to report.
     */
    internal abstract fun parse(descriptor: SerialDescriptor, text: String): JsonElement

    /** Writes a tree in this format: the inverse of [parse]. */
    internal abstract fun write(descriptor: SerialDescriptor, tree: JsonElement): String

    /** Decodes the model's [text] into a [T], or throws [IllegalArgumentException] listing what's wrong. */
    fun <T> decode(serializer: KSerializer<T>, text: String): T {
        requireSupported(serializer.descriptor)
        return decodeTree(serializer, parseAnswer(serializer.descriptor, text))
    }

    /** [parse] after removing a Markdown code fence. */
    internal fun parseAnswer(descriptor: SerialDescriptor, text: String): JsonElement = parse(descriptor, stripFences(text))

    data object JSON : OutputFormat() {
        override val displayName = "JSON"
        override val supportsNativeSchema get() = true
        override val distinguishesQuotedValues get() = true
        override fun parse(descriptor: SerialDescriptor, text: String): JsonElement = StrictJson.parse(text)
        override fun write(descriptor: SerialDescriptor, tree: JsonElement): String = PRETTY.encodeToString(JsonElement.serializer(), tree)
        private val PRETTY = Json { prettyPrint = true }
    }

    data object YAML : OutputFormat() {
        override val displayName = "YAML"
        override fun parse(descriptor: SerialDescriptor, text: String): JsonElement = YamlCodec.parse(descriptor, text)
        override fun write(descriptor: SerialDescriptor, tree: JsonElement): String = YamlCodec.write(tree)
    }

    /** See [XmlCodec] for the conventions: root `<result>`, one element per field, `<item>` per list entry, empty element = null. */
    data object XML : OutputFormat() {
        override val displayName = "XML"
        override fun requireSupported(descriptor: SerialDescriptor) = XmlCodec.requireSupported(descriptor)
        override fun instructions(descriptor: SerialDescriptor): String = XmlCodec.instructions(descriptor)
        override fun parse(descriptor: SerialDescriptor, text: String): JsonElement = XmlCodec.parse(descriptor, text)
        override fun write(descriptor: SerialDescriptor, tree: JsonElement): String = XmlCodec.write(tree)
    }

    /** See [CsvCodec] for the conventions: a header row of field names, then one row per record. */
    data object CSV : OutputFormat() {
        override val displayName = "CSV"
        override fun requireSupported(descriptor: SerialDescriptor) = CsvCodec.requireSupported(descriptor)
        override fun instructions(descriptor: SerialDescriptor): String = CsvCodec.instructions(descriptor)
        override fun parse(descriptor: SerialDescriptor, text: String): JsonElement = CsvCodec.parse(descriptor, text)
        override fun write(descriptor: SerialDescriptor, tree: JsonElement): String = CsvCodec.write(descriptor, tree)
    }
}

/** The shared second half of decoding: strict check, then kotlinx decode (which runs `init { require(...) }` rules). */
internal fun <T> decodeTree(serializer: KSerializer<T>, tree: JsonElement): T {
    StrictJson.check(serializer.descriptor, tree)
    return Json.decodeFromJsonElement(serializer, tree)
}

/** Removes a surrounding Markdown code fence (```json ... ```), which models add even when told not to. */
internal fun stripFences(text: String): String {
    val t = text.trim()
    if (!t.startsWith("```")) return t
    return t.removePrefix("```").substringAfter('\n').substringBeforeLast("```").trim()
}
