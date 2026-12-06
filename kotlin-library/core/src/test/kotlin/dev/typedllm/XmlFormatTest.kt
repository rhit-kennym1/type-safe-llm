package dev.typedllm

import dev.typedllm.fixtures.Comment
import dev.typedllm.fixtures.Gig
import dev.typedllm.fixtures.GigRow
import dev.typedllm.fixtures.Inventory
import dev.typedllm.fixtures.Level
import dev.typedllm.fixtures.Venue
import kotlinx.serialization.KSerializer
import kotlin.test.Test
import kotlin.test.assertContains
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** XML edge cases the shared contract can't generate: syntax, escaping, conventions, security. */
class XmlFormatTest {
    private val xml = OutputFormat.XML
    private val row = "<title>Gig</title><seats>2</seats><price>1.5</price><paid>true</paid><level>LOW</level>"

    private fun <T> error(serializer: KSerializer<T>, text: String): String =
        assertFailsWith<IllegalArgumentException> { xml.decode(serializer, text) }.message!!

    @Test
    fun `declaration, comments, CDATA and entities are read`() {
        val text = """<?xml version="1.0" encoding="UTF-8"?>
            <!-- the answer -->
            <result>
              <title><![CDATA[Rock & <roll>]]></title>
              <seats>2</seats><price>1.5</price><paid>false</paid><level>HIGH</level>
              <note>Tom &amp; Jerry &lt;3</note>
            </result>"""
        assertEquals(GigRow("Rock & <roll>", 2, 1.5, false, Level.HIGH, "Tom & Jerry <3"), xml.decode(GigRow.serializer(), text))
    }

    @Test
    fun `empty elements mean null, an empty list, or empty text`() {
        val text = "<result>$row<note/><tags/><venue><name></name><capacity>1</capacity></venue></result>"
        val gig = xml.decode(Gig.serializer(), text.replace("<title>Gig</title>", "<title>Gig</title>"))
        assertEquals(null, gig.note)
        assertEquals(emptyList(), gig.tags)
        assertEquals(Venue("", 1), gig.venue)
    }

    @Test
    fun `syntax errors give the line`() {
        assertTrue(error(GigRow.serializer(), "<result>\n<title>Gig</result>").startsWith("XML syntax error at line 2"))
    }

    @Test
    fun `the root must be result`() {
        assertContains(error(GigRow.serializer(), "<gig>$row</gig>"), "$: the root element must be <result>, got <gig>")
    }

    @Test
    fun `attributes are rejected`() {
        val message = error(GigRow.serializer(), """<result><title lang="en">Gig</title><seats>2</seats><price>1</price><paid>true</paid><level>LOW</level></result>""")
        assertContains(message, "$.title: attributes are not allowed (lang); write each value as a child element")
    }

    @Test
    fun `list entries must be item elements`() {
        val text = "<result>$row<tags><tag>a</tag></tags><venue><name>H</name><capacity>1</capacity></venue></result>"
        assertContains(error(Gig.serializer(), text), "$.tags[0]: list entries must be <item> elements, got <tag>")
    }

    @Test
    fun `stray text between elements is rejected`() {
        assertContains(error(GigRow.serializer(), "<result>hello$row</result>"), "$: unexpected text \"hello\" between elements")
    }

    @Test
    fun `text where an object belongs is a type error`() {
        val text = "<result>$row<venue>Hall</venue></result>"
        assertContains(error(Gig.serializer(), text), "$.venue: expected an object, got the text \"Hall\"")
    }

    @Test
    fun `DOCTYPE and external entities are refused, so no file is read`() {
        val attack = """<?xml version="1.0"?>
            <!DOCTYPE result [<!ENTITY x SYSTEM "file:///C:/Windows/win.ini">]>
            <result><title>&x;</title><seats>2</seats><price>1</price><paid>true</paid><level>LOW</level></result>"""
        val message = error(GigRow.serializer(), attack)
        assertFalse(message.contains("[fonts]", ignoreCase = true)) // win.ini content must never appear
        assertTrue(message.contains("DOCTYPE") || message.contains("entity", ignoreCase = true), message)
    }

    @Test
    fun `recursive types are supported`() {
        val text = "<result><author>dana</author><body>hi</body><replies><item><author>luis</author><body>yo</body><replies/></item></replies></result>"
        val comment = xml.decode(Comment.serializer(), text)
        assertEquals("luis", comment.replies.single().author)
    }

    @Test
    fun `maps are rejected with a clear error`() {
        val e = assertFailsWith<UnsupportedTypeException> { xml.requireSupported(Inventory.serializer().descriptor) }
        assertContains(e.message!!, "`Inventory.counts` is a map")
    }

    @Test
    fun `instructions describe the conventions and show the layout`() {
        val text = xml.instructions(Gig.serializer().descriptor)
        assertContains(text, "The root element is <result>")
        assertContains(text, "<tags>\n    <item>text</item>\n  </tags>")
    }
}
