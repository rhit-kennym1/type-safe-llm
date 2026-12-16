package dev.typedllm

import kotlinx.serialization.ExperimentalSerializationApi
import kotlinx.serialization.descriptors.PrimitiveKind
import kotlinx.serialization.descriptors.SerialDescriptor
import kotlinx.serialization.descriptors.SerialKind
import kotlinx.serialization.descriptors.StructureKind
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/**
 * CSV to tree and back. CSV holds only two shapes:
 * - a flat record (every field is text, a number, a boolean or an enum, possibly nullable): one data row;
 * - a list of flat records: zero or more data rows.
 * Anything else fails [requireSupported] with [UnsupportedTypeException] before the model is called.
 *
 * Conventions: a header row of field names (any order), RFC 4180 quoting, unquoted values trimmed.
 * An empty unquoted cell is null for a nullable field and empty text for a text field; `""` is always empty text.
 * Leaving out an optional field's column uses its default.
 */
@OptIn(ExperimentalSerializationApi::class)
internal object CsvCodec {

    private class Cell(val text: String, val quoted: Boolean)
    private class Row(val line: Int, val cells: List<Cell>)

    // ---------------------------------------------------------------- types

    fun requireSupported(descriptor: SerialDescriptor) {
        record(descriptor)
    }

    /** The record type: the target itself, or the entry type of a list. Throws for anything CSV can't hold. */
    private fun record(d: SerialDescriptor): SerialDescriptor {
        val record = when (d.kind) {
            StructureKind.CLASS, StructureKind.OBJECT -> d
            StructureKind.LIST -> d.getElementDescriptor(0).takeIf { it.kind == StructureKind.CLASS || it.kind == StructureKind.OBJECT }
                ?: throw UnsupportedTypeException(
                    "CSV can only represent a flat record or a list of flat records, but the target type is a list of " +
                        "${plural(d.getElementDescriptor(0))}. Use JSON, YAML or XML for this type.",
                )
            else -> throw UnsupportedTypeException(
                "CSV can only represent a flat record or a list of flat records, but ${TextValues.simpleName(d)} is " +
                    "${TextValues.kindWord(d)}. Use JSON, YAML or XML for this type.",
            )
        }
        for (i in 0 until record.elementsCount) {
            val field = record.getElementDescriptor(i)
            if (!TextValues.isScalar(field)) throw UnsupportedTypeException(
                "CSV can only represent flat records: `${TextValues.simpleName(record)}.${record.getElementName(i)}` is " +
                    "${TextValues.kindWord(field)}. Use JSON, YAML or XML for this type.",
            )
        }
        return record
    }

    private fun plural(d: SerialDescriptor) = when (d.kind) {
        StructureKind.LIST -> "lists"
        StructureKind.MAP -> "maps"
        else -> if (TextValues.isScalar(d)) "plain values" else "sealed types"
    }

    // ---------------------------------------------------------------- reading

    fun parse(descriptor: SerialDescriptor, text: String): JsonElement {
        val record = record(descriptor)
        val isList = descriptor.kind == StructureKind.LIST
        val names = (0 until record.elementsCount).map(record::getElementName)
        val rows = tokenize(text)
        require(rows.isNotEmpty()) { "Expected CSV, but the response is empty" }

        val header = rows.first().cells.map { it.text }
        require(header.any { it in names }) {
            "Expected CSV, but the first line is not a header row of field names (${names.joinToString(",")}): " +
                "\"${text.lineSequence().first().take(40)}\""
        }

        val problems = mutableListOf<String>()
        val prefix = if (isList) "$[*]" else "$"
        header.forEachIndexed { i, name ->
            if (name.isEmpty()) problems += "CSV header column ${i + 1} has no name"
            else if (header.indexOf(name) != i) problems += "$prefix.$name: duplicate key"
        }
        val data = rows.drop(1)
        for (row in data) if (row.cells.size != header.size) {
            problems += "CSV line ${row.line} has ${row.cells.size} values, but the header has ${header.size} columns"
        }
        if (!isList && data.size != 1) problems += "Expected exactly one data row after the header, got ${data.size}"
        require(problems.isEmpty()) { StrictJson.report(problems) }

        val objects = data.map { row ->
            val values = linkedMapOf<String, JsonElement>()
            header.forEachIndexed { i, name -> if (name !in values) values[name] = value(TextValues.child(record, name), row.cells[i]) }
            JsonObject(values)
        }
        return if (isList) JsonArray(objects) else objects.single()
    }

    private fun value(d: SerialDescriptor?, cell: Cell): JsonElement = when {
        d == null -> JsonPrimitive(cell.text) // unknown column: kept so the type check reports it
        cell.text.isEmpty() && !cell.quoted && d.isNullable -> JsonNull
        else -> TextValues.toElement(d, cell.text)
    }

    /** RFC 4180 records. Blank lines are skipped; each row remembers the line it starts on. */
    private fun tokenize(text: String): List<Row> {
        val rows = mutableListOf<Row>()
        var i = 0
        var line = 1
        val n = text.length
        fun isEnd(c: Char) = c == ',' || c == '\n' || c == '\r'
        while (i < n) {
            val rowLine = line
            val cells = mutableListOf<Cell>()
            while (true) {
                var j = i
                while (j < n && (text[j] == ' ' || text[j] == '\t')) j++
                if (j < n && text[j] == '"') {
                    val startLine = line
                    val value = StringBuilder()
                    j++
                    while (true) {
                        require(j < n) { "CSV syntax error: the quoted value starting on line $startLine is never closed" }
                        val c = text[j]
                        if (c == '"') {
                            if (j + 1 < n && text[j + 1] == '"') { value.append('"'); j += 2; continue }
                            j++
                            break
                        }
                        if (c == '\n') line++
                        value.append(c)
                        j++
                    }
                    while (j < n && (text[j] == ' ' || text[j] == '\t')) j++
                    require(j >= n || isEnd(text[j])) {
                        "CSV syntax error on line $line: unexpected text after a closing quote; put the whole value inside the quotes"
                    }
                    cells += Cell(value.toString(), quoted = true)
                    i = j
                } else {
                    val start = i
                    while (i < n && !isEnd(text[i])) {
                        require(text[i] != '"') {
                            "CSV syntax error on line $line: a double quote inside an unquoted value; quote the whole value and double the quote"
                        }
                        i++
                    }
                    cells += Cell(text.substring(start, i).trim(), quoted = false)
                }
                if (i < n && text[i] == ',') { i++; continue }
                if (i < n && text[i] == '\r') i++
                if (i < n && text[i] == '\n') { i++; line++ }
                break
            }
            val blank = cells.size == 1 && !cells[0].quoted && cells[0].text.isEmpty()
            if (!blank) rows += Row(rowLine, cells)
        }
        return rows
    }

    // ---------------------------------------------------------------- writing

    fun write(descriptor: SerialDescriptor, tree: JsonElement): String {
        val rows = when (tree) {
            is JsonArray -> tree.map { it as? JsonObject ?: throw IllegalArgumentException("CSV rows must be objects") }
            is JsonObject -> listOf(tree)
            else -> throw IllegalArgumentException("CSV can only hold records")
        }
        val columns = LinkedHashSet<String>()
        rows.forEach { columns += it.keys }
        if (rows.isEmpty()) record(descriptor).let { r -> (0 until r.elementsCount).forEach { columns += r.getElementName(it) } }
        val lines = listOf(columns.joinToString(",") { quote(it) }) +
            rows.map { row -> columns.joinToString(",") { cell(row[it]) } }
        return lines.joinToString("\n")
    }

    private fun cell(e: JsonElement?): String = when {
        e == null || e is JsonNull -> ""
        e is JsonPrimitive && e.isString -> quote(e.content)
        e is JsonPrimitive -> e.content
        else -> throw IllegalArgumentException("CSV can't hold a nested value: $e")
    }

    private fun quote(s: String): String {
        val needs = s.isEmpty() || s.any { it == ',' || it == '"' || it == '\n' || it == '\r' } || s.trim() != s
        return if (needs) "\"" + s.replace("\"", "\"\"") + "\"" else s
    }

    // ---------------------------------------------------------------- prompt

    fun instructions(descriptor: SerialDescriptor): String {
        val record = record(descriptor)
        val isList = descriptor.kind == StructureKind.LIST
        val columns = (0 until record.elementsCount).joinToString("; ") { i ->
            val d = record.getElementDescriptor(i)
            buildString {
                append(record.getElementName(i)).append(" (").append(typeWord(d))
                if (record.isElementOptional(i)) append(", optional: leave the column out to use the default")
                if (d.isNullable) append(", leave the cell empty for null")
                append(")")
            }
        }
        return buildString {
            appendLine("Write the answer as CSV:")
            appendLine("- The first line is a header row with the column names: ${(0 until record.elementsCount).joinToString(",") { record.getElementName(it) }}")
            if (isList) appendLine("- Then one line per entry. With no entries, write only the header row.")
            else appendLine("- Then exactly one line with the values.")
            appendLine("- Columns: $columns.")
            appendLine("- Put double quotes around a value that contains a comma, a double quote or a line break, and double any double quote inside it.")
            appendLine("Example of the layout (placeholder values):")
            append(write(descriptor, TextValues.example(descriptor)))
        }
    }

    private fun typeWord(d: SerialDescriptor): String = when (d.kind) {
        PrimitiveKind.BOOLEAN -> "true or false"
        PrimitiveKind.FLOAT, PrimitiveKind.DOUBLE -> "number"
        PrimitiveKind.STRING, PrimitiveKind.CHAR -> "text"
        SerialKind.ENUM -> "one of " + (0 until d.elementsCount).joinToString(", ") { d.getElementName(it) }
        else -> "whole number"
    }
}
