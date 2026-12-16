package dev.typedllm

import kotlinx.serialization.ExperimentalSerializationApi
import kotlinx.serialization.descriptors.PolymorphicKind
import kotlinx.serialization.descriptors.SerialDescriptor
import kotlinx.serialization.descriptors.StructureKind
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import java.io.StringReader
import javax.xml.stream.XMLInputFactory
import javax.xml.stream.XMLStreamConstants
import javax.xml.stream.XMLStreamException

/**
 * XML to tree and back. Conventions:
 * - The root element is `<result>`. Each field is a child element named after the field.
 * - A list is an element with one `<item>` child per entry. A list field is always a list, even with one item.
 * - Leaving out an optional field uses its default. An empty element (`<note/>`) is null for a nullable field,
 *   an empty list for a list, and empty text for a text field.
 * - Sealed types put the kind's name in a `<type>` element, like JSON's `"type"` key.
 * - No attributes. Text is trimmed.
 * - Maps aren't supported: their keys aren't always valid element names.
 *
 * Model output is untrusted, so DTDs and external entities are refused (no XXE).
 */
@OptIn(ExperimentalSerializationApi::class)
internal object XmlCodec {
    const val ROOT = "result"
    const val ITEM = "item"
    private val NAME = Regex("""[A-Za-z_][A-Za-z0-9_.-]*""")

    private val factory: XMLInputFactory = XMLInputFactory.newFactory().apply {
        setProperty(XMLInputFactory.SUPPORT_DTD, false)
        setProperty(XMLInputFactory.IS_SUPPORTING_EXTERNAL_ENTITIES, false)
        setProperty(XMLInputFactory.IS_NAMESPACE_AWARE, false)
        setProperty(XMLInputFactory.IS_COALESCING, true)
    }

    private class Node(val name: String) {
        val attributes = mutableListOf<String>()
        val children = mutableListOf<Node>()
        val text = StringBuilder()
    }

    // ---------------------------------------------------------------- types

    fun requireSupported(descriptor: SerialDescriptor) = walk(descriptor, owner = null, field = null, seen = mutableSetOf())

    private fun walk(d: SerialDescriptor, owner: String?, field: String?, seen: MutableSet<String>) {
        when (d.kind) {
            StructureKind.MAP -> throw UnsupportedTypeException(
                "XML can't represent maps" + (field?.let { ": `$owner.$it` is a map" } ?: "") +
                    ", because map keys aren't always valid element names. Use JSON or YAML for this type.",
            )
            StructureKind.LIST -> walk(d.getElementDescriptor(0), owner, field, seen)
            StructureKind.CLASS, StructureKind.OBJECT -> if (seen.add(d.serialName.removeSuffix("?"))) {
                for (i in 0 until d.elementsCount) {
                    val name = d.getElementName(i)
                    if (!NAME.matches(name)) throw UnsupportedTypeException(
                        "XML can't represent `${TextValues.simpleName(d)}.$name`: \"$name\" isn't a valid element name. Use JSON or YAML for this type.",
                    )
                    walk(d.getElementDescriptor(i), TextValues.simpleName(d), name, seen)
                }
            }
            PolymorphicKind.SEALED -> TextValues.branches(d).forEach { walk(it, owner, field, seen) }
            else -> Unit
        }
    }

    // ---------------------------------------------------------------- reading

    fun parse(descriptor: SerialDescriptor, text: String): JsonElement {
        if (!text.startsWith("<")) throw IllegalArgumentException("Expected XML, but the response is plain text: \"${text.take(40)}\"")
        val root = read(text)
        val problems = mutableListOf<String>()
        if (root.name != ROOT) problems += "$: the root element must be <$ROOT>, got <${root.name}>"
        val tree = convert(descriptor, root, "$", problems)
        require(problems.isEmpty()) { StrictJson.report(problems) }
        return tree
    }

    private fun read(text: String): Node {
        val reader = factory.createXMLStreamReader(StringReader(text))
        val stack = ArrayDeque<Node>()
        var root: Node? = null
        try {
            while (reader.hasNext()) {
                when (reader.next()) {
                    XMLStreamConstants.START_ELEMENT -> {
                        val node = Node(reader.localName)
                        for (i in 0 until reader.attributeCount) node.attributes += reader.getAttributeLocalName(i)
                        stack.lastOrNull()?.children?.add(node) ?: run { root = node }
                        stack.addLast(node)
                    }
                    XMLStreamConstants.END_ELEMENT -> stack.removeLast()
                    XMLStreamConstants.CHARACTERS, XMLStreamConstants.CDATA, XMLStreamConstants.SPACE ->
                        stack.lastOrNull()?.text?.append(reader.text)
                    XMLStreamConstants.DTD -> throw IllegalArgumentException("XML must not contain a DOCTYPE declaration")
                    XMLStreamConstants.ENTITY_REFERENCE ->
                        throw IllegalArgumentException("XML syntax error: the entity &${reader.localName}; is not allowed; use &amp; &lt; &gt; &quot; &apos; only")
                }
            }
        } catch (e: XMLStreamException) {
            val line = e.location?.lineNumber?.takeIf { it > 0 }
            val message = e.message.orEmpty().substringAfter("Message: ").trim()
            throw IllegalArgumentException("XML syntax error" + (line?.let { " at line $it" } ?: "") + ": $message", e)
        } finally {
            reader.close()
        }
        return root ?: throw IllegalArgumentException("XML syntax error: no root element")
    }

    private fun convert(d: SerialDescriptor?, node: Node, path: String, problems: MutableList<String>): JsonElement {
        if (node.attributes.isNotEmpty()) {
            problems += "$path: attributes are not allowed (${node.attributes.joinToString()}); write each value as a child element"
        }
        val text = node.text.toString().trim()
        if (node.children.isEmpty() && text.isEmpty()) return empty(d)
        return when {
            d == null -> if (node.children.isEmpty()) JsonPrimitive(text) else objectOf(null, node, path, problems)
            TextValues.isScalar(d) ->
                if (node.children.isEmpty()) TextValues.toElement(d, text) else objectOf(null, node, path, problems)
            d.kind == StructureKind.LIST -> {
                strayText(node, text, path, problems)
                val item = d.getElementDescriptor(0)
                JsonArray(
                    node.children.mapIndexed { i, child ->
                        if (child.name != ITEM) problems += "$path[$i]: list entries must be <$ITEM> elements, got <${child.name}>"
                        convert(item, child, "$path[$i]", problems)
                    },
                )
            }
            node.children.isEmpty() -> JsonPrimitive(text) // text where an object belongs: the type check reports it
            else -> objectOf(d, node, path, problems)
        }
    }

    private fun empty(d: SerialDescriptor?): JsonElement = when {
        d == null -> JsonPrimitive("")
        d.isNullable -> JsonNull
        d.kind == StructureKind.LIST -> JsonArray(emptyList())
        d.kind == StructureKind.CLASS || d.kind == StructureKind.OBJECT || d.kind == StructureKind.MAP -> JsonObject(emptyMap())
        else -> TextValues.toElement(d, "")
    }

    private fun objectOf(d: SerialDescriptor?, node: Node, path: String, problems: MutableList<String>): JsonObject {
        strayText(node, node.text.toString().trim(), path, problems)
        val sealed = d?.kind == PolymorphicKind.SEALED
        val type = node.children.firstOrNull { it.name == "type" }?.text?.toString()?.trim()
        val owner = d?.let { TextValues.fieldsOf(it, type) }
        val values = linkedMapOf<String, JsonElement>()
        for (child in node.children) {
            val childPath = "$path.${child.name}"
            if (child.name in values) {
                problems += "$childPath: duplicate key"
                continue
            }
            val childDescriptor = if (sealed && child.name == "type") null else TextValues.child(owner, child.name)
            values[child.name] = convert(childDescriptor, child, childPath, problems)
        }
        return JsonObject(values)
    }

    private fun strayText(node: Node, text: String, path: String, problems: MutableList<String>) {
        if (text.isNotEmpty() && node.children.isNotEmpty()) problems += "$path: unexpected text \"${text.take(40)}\" between elements"
    }

    // ---------------------------------------------------------------- writing

    fun write(tree: JsonElement): String = buildString { element(ROOT, tree, 0) }.trimEnd()

    private fun StringBuilder.element(name: String, e: JsonElement, indent: Int) {
        val pad = " ".repeat(indent)
        when (e) {
            is JsonNull -> append("$pad<$name/>\n")
            is JsonPrimitive -> append("$pad<$name>${escape(e.content)}</$name>\n")
            is JsonArray -> if (e.isEmpty()) append("$pad<$name></$name>\n") else {
                append("$pad<$name>\n")
                e.forEach { element(ITEM, it, indent + 2) }
                append("$pad</$name>\n")
            }
            is JsonObject -> if (e.isEmpty()) append("$pad<$name></$name>\n") else {
                append("$pad<$name>\n")
                e.forEach { (k, v) -> element(k, v, indent + 2) }
                append("$pad</$name>\n")
            }
        }
    }

    private fun escape(s: String) = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    // ---------------------------------------------------------------- prompt

    fun instructions(descriptor: SerialDescriptor): String = buildString {
        appendLine("Write the answer as XML:")
        appendLine("- The root element is <$ROOT>. Each field is a child element named after the field, holding its value as text.")
        appendLine("- A list is an element containing one <$ITEM> element per entry.")
        appendLine("- Leave out an optional field to use its default. Write an empty element, like <note/>, for null.")
        appendLine("- Don't use attributes. Write & and < inside text as &amp; and &lt;.")
        if (hasSealed(descriptor, mutableSetOf())) appendLine("- For a value that can be one of several kinds, put the kind's name in a <type> element.")
        appendLine("Example of the layout (placeholder values):")
        append(write(TextValues.example(descriptor)))
    }

    private fun hasSealed(d: SerialDescriptor, seen: MutableSet<String>): Boolean = when (d.kind) {
        PolymorphicKind.SEALED -> true
        StructureKind.LIST, StructureKind.MAP -> hasSealed(d.getElementDescriptor(d.elementsCount - 1), seen)
        StructureKind.CLASS -> seen.add(d.serialName) && (0 until d.elementsCount).any { hasSealed(d.getElementDescriptor(it), seen) }
        else -> false
    }
}
