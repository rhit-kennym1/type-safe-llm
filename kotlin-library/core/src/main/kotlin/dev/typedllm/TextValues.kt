package dev.typedllm

import kotlinx.serialization.ExperimentalSerializationApi
import kotlinx.serialization.descriptors.PolymorphicKind
import kotlinx.serialization.descriptors.PrimitiveKind
import kotlinx.serialization.descriptors.SerialDescriptor
import kotlinx.serialization.descriptors.SerialKind
import kotlinx.serialization.descriptors.StructureKind
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.JsonUnquotedLiteral

/**
 * Typing for formats whose values are all text (XML, CSV, parsed YAML). The target type decides: text that is a
 * valid number for a number field becomes a number, `true`/`false` for a Boolean field becomes a boolean.
 * Anything else stays text, so [StrictJson.check] still reports it (`"two"` for an Int: "expected a whole number").
 */
@OptIn(ExperimentalSerializationApi::class)
internal object TextValues {
    private val INTEGER = Regex("""-?\d+""")
    private val DECIMAL = Regex("""-?\d+(\.\d+)?([eE][+-]?\d+)?""")

    fun toElement(descriptor: SerialDescriptor, text: String): JsonElement = when (descriptor.kind) {
        PrimitiveKind.BYTE, PrimitiveKind.SHORT, PrimitiveKind.INT, PrimitiveKind.LONG ->
            if (INTEGER.matches(text)) JsonUnquotedLiteral(text) else JsonPrimitive(text)
        PrimitiveKind.FLOAT, PrimitiveKind.DOUBLE ->
            if (DECIMAL.matches(text)) JsonUnquotedLiteral(text) else JsonPrimitive(text)
        PrimitiveKind.BOOLEAN -> when (text) {
            "true" -> JsonPrimitive(true)
            "false" -> JsonPrimitive(false)
            else -> JsonPrimitive(text)
        }
        else -> JsonPrimitive(text)
    }

    /** Whether a value of this type is written as plain text (no children). */
    fun isScalar(descriptor: SerialDescriptor): Boolean = descriptor.kind is PrimitiveKind || descriptor.kind == SerialKind.ENUM

    /** Element names of a class, or of a sealed branch picked by [type]; null for other kinds. */
    fun fieldsOf(descriptor: SerialDescriptor, type: String?): SerialDescriptor? = when (descriptor.kind) {
        StructureKind.CLASS, StructureKind.OBJECT -> descriptor
        PolymorphicKind.SEALED -> branches(descriptor).firstOrNull { it.serialName == type }
        else -> null
    }

    fun branches(sealed: SerialDescriptor): List<SerialDescriptor> =
        sealed.getElementDescriptor(1).let { b -> (0 until b.elementsCount).map(b::getElementDescriptor) }

    /** The descriptor for [name] inside [owner], or null when [owner] has no such field. */
    fun child(owner: SerialDescriptor?, name: String): SerialDescriptor? {
        owner ?: return null
        val i = owner.getElementIndex(name)
        return if (i >= 0) owner.getElementDescriptor(i) else null
    }

    /** "an object", "a list" and so on, for error messages about types a format can't hold. */
    fun kindWord(descriptor: SerialDescriptor): String = when (descriptor.kind) {
        StructureKind.LIST -> "a list"
        StructureKind.MAP -> "a map"
        PolymorphicKind.SEALED, PolymorphicKind.OPEN -> "a sealed type"
        StructureKind.CLASS, StructureKind.OBJECT -> "an object"
        else -> "a value"
    }

    fun simpleName(descriptor: SerialDescriptor): String = descriptor.serialName.removeSuffix("?").substringAfterLast('.')

    /** A placeholder value of the right shape, used for the example in format instructions. */
    fun example(descriptor: SerialDescriptor, seen: Set<String> = emptySet()): JsonElement = when (descriptor.kind) {
        PrimitiveKind.STRING, PrimitiveKind.CHAR -> JsonPrimitive("text")
        PrimitiveKind.BOOLEAN -> JsonPrimitive(true)
        PrimitiveKind.FLOAT, PrimitiveKind.DOUBLE -> JsonPrimitive(1.5)
        is PrimitiveKind -> JsonPrimitive(1)
        SerialKind.ENUM -> JsonPrimitive(descriptor.getElementName(0))
        StructureKind.LIST -> kotlinx.serialization.json.JsonArray(
            if (descriptor.getElementDescriptor(0).serialName in seen) emptyList() else listOf(example(descriptor.getElementDescriptor(0), seen)),
        )
        StructureKind.CLASS, StructureKind.OBJECT -> objectExample(descriptor, seen, type = null)
        PolymorphicKind.SEALED -> branches(descriptor).first().let { objectExample(it, seen, type = it.serialName) }
        else -> JsonObject(emptyMap())
    }

    private fun objectExample(d: SerialDescriptor, seen: Set<String>, type: String?): JsonObject {
        val inner = seen + d.serialName.removeSuffix("?")
        val fields = linkedMapOf<String, JsonElement>()
        type?.let { fields["type"] = JsonPrimitive(it) }
        for (i in 0 until d.elementsCount) {
            val child = d.getElementDescriptor(i)
            // A field leading back into a type already being shown would recurse forever: show it empty instead.
            if (child.serialName.removeSuffix("?") in inner && child.kind != StructureKind.LIST) {
                if (child.isNullable) fields[d.getElementName(i)] = kotlinx.serialization.json.JsonNull
                continue
            }
            fields[d.getElementName(i)] = example(child, inner)
        }
        return JsonObject(fields)
    }
}
