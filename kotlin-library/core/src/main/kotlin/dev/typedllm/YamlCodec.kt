package dev.typedllm

import com.charleskorn.kaml.DuplicateKeyException
import com.charleskorn.kaml.Yaml
import com.charleskorn.kaml.YamlList
import com.charleskorn.kaml.YamlMap
import com.charleskorn.kaml.YamlNode
import com.charleskorn.kaml.YamlNull
import com.charleskorn.kaml.YamlPath
import com.charleskorn.kaml.YamlPathSegment
import com.charleskorn.kaml.YamlScalar
import com.charleskorn.kaml.YamlTaggedNode
import kotlinx.serialization.ExperimentalSerializationApi
import kotlinx.serialization.descriptors.PolymorphicKind
import kotlinx.serialization.descriptors.SerialDescriptor
import kotlinx.serialization.descriptors.StructureKind
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/**
 * YAML to tree and back. kaml does the parsing, including syntax errors and duplicate keys; scalars are then typed
 * by [TextValues], because kaml doesn't say whether a scalar was quoted (so `"2"` is accepted for an Int).
 * Sealed types use a `type:` key, like JSON. A kaml tag (`!<card>`) is accepted in its place.
 */
@OptIn(ExperimentalSerializationApi::class)
internal object YamlCodec {

    fun parse(descriptor: SerialDescriptor, text: String): JsonElement {
        val root = try {
            Yaml.default.parseToYamlNode(text)
        } catch (e: DuplicateKeyException) {
            // Same wording as the other formats, so retries and the demo read it the same way.
            throw IllegalArgumentException(StrictJson.report(listOf("${jsonPath(e.path)}: duplicate key")), e)
        }
        if (root is YamlScalar && !TextValues.isScalar(descriptor)) {
            throw IllegalArgumentException("Expected YAML, but the response is plain text: \"${text.trim().take(40)}\"")
        }
        return convert(descriptor, root)
    }

    private fun jsonPath(path: YamlPath): String = "$" + path.segments.joinToString("") {
        when (it) {
            is YamlPathSegment.MapElementKey -> ".${it.key}"
            is YamlPathSegment.ListEntry -> "[${it.index}]"
            else -> ""
        }
    }

    private fun convert(d: SerialDescriptor?, node: YamlNode): JsonElement = when (node) {
        is YamlNull -> JsonNull
        is YamlScalar -> if (d == null) JsonPrimitive(node.content) else TextValues.toElement(d, node.content)
        is YamlList -> {
            val item = d?.takeIf { it.kind == StructureKind.LIST }?.getElementDescriptor(0)
            JsonArray(node.items.map { convert(item, it) })
        }
        is YamlMap -> convertMap(d, node, tag = null)
        is YamlTaggedNode -> {
            val inner = node.innerNode
            if (inner is YamlMap && d?.kind == PolymorphicKind.SEALED) convertMap(d, inner, tag = node.tag.removePrefix("!"))
            else convert(d, inner)
        }
    }

    private fun convertMap(d: SerialDescriptor?, node: YamlMap, tag: String?): JsonObject {
        val entries = node.entries.map { (k, v) -> k.content to v }
        val type = tag ?: (entries.firstOrNull { it.first == "type" }?.second as? YamlScalar)?.content
        val owner = d?.let { TextValues.fieldsOf(it, type) }
        val values = linkedMapOf<String, JsonElement>()
        if (tag != null && entries.none { it.first == "type" }) values["type"] = JsonPrimitive(tag)
        for ((key, value) in entries) {
            val child = when {
                d?.kind == StructureKind.MAP -> d.getElementDescriptor(1)
                key == "type" && d?.kind == PolymorphicKind.SEALED -> null
                else -> TextValues.child(owner, key)
            }
            values[key] = convert(child, value)
        }
        return JsonObject(values)
    }

    /** Block-style YAML. Text is written double-quoted with JSON escapes, which YAML reads the same way. */
    fun write(tree: JsonElement): String = buildString { block(tree, 0) }.trimEnd()

    private fun StringBuilder.block(e: JsonElement, indent: Int) {
        val pad = " ".repeat(indent)
        when (e) {
            is JsonObject -> if (e.isEmpty()) append(pad).append("{}\n") else e.forEach { (k, v) ->
                append(pad).append(k).append(":")
                if (inline(v)) append(" ").append(scalar(v)).append("\n") else { append("\n"); block(v, indent + 2) }
            }
            is JsonArray -> if (e.isEmpty()) append(pad).append("[]\n") else e.forEach { v ->
                append(pad).append("-")
                if (inline(v)) append(" ").append(scalar(v)).append("\n")
                else { append("\n"); block(v, indent + 2) }
            }
            else -> append(pad).append(scalar(e)).append("\n")
        }
    }

    private fun inline(e: JsonElement) = e !is JsonObject && e !is JsonArray || (e is JsonObject && e.isEmpty()) || (e is JsonArray && e.isEmpty())

    private fun scalar(e: JsonElement): String = when {
        e is JsonObject -> "{}"
        e is JsonArray -> "[]"
        e is JsonNull -> "null"
        e is JsonPrimitive && e.isString -> Json.encodeToString(JsonPrimitive.serializer(), e)
        else -> (e as JsonPrimitive).content
    }
}
