# Large-document chunking research

## Decision

Use structure-aware recursive chunking as the default, with fixed-size fallback for oversized structural units. Keep semantic splitting as an experimental option and support parent/child context during retrieval.

Recommended starting configuration:

| Setting | Recommendation |
| --- | --- |
| Target size | 500–700 tokens |
| Hard maximum | 900–1,000 tokens |
| Overlap | 75–125 tokens |
| Retrieved children | 5–8 |
| Context expansion | Parent section plus adjacent chunk when needed |

## Strategies

### Fixed-size token chunks

Split text into a target number of tokens with sentence-aware overlap. This is a useful baseline for general prose because it is predictable, inexpensive, and easy to benchmark. Its main weakness is that it can split definitions, contract clauses, tables, and code blocks.

### Structure-aware recursive chunks

Split first at document boundaries, then headings, paragraphs, lists, tables, and sentences. Only split a structural unit further when it exceeds the token limit. This is the best fit for contracts, policies, manuals, and technical documentation because it preserves numbering, headings, clauses, and table boundaries.

### Semantic chunks

Use sentence or paragraph embeddings to find topic changes. This can improve grouping for narrative or poorly structured text, but it adds indexing cost and creates boundaries that are less deterministic and harder to debug.

### Hierarchical parent/child chunks

Index small child passages for precise retrieval while retaining larger parent sections for context. This is useful when a value depends on surrounding contract or technical-document context, but it requires parent-child IDs, expansion logic, and duplicate removal.

## Document-specific guidance

For contracts, preserve article, section, subsection, and clause numbering. Keep definitions with their defining text, preserve cross-references, and avoid splitting conditions from exceptions. If repeated values occur, retain all source locations and let the merge layer record precedence or conflicts.

For technical documents, split by heading and subheading, then paragraphs, lists, code blocks, and tables. Keep code blocks and tables intact unless they exceed the hard maximum. Include the nearest heading in every child chunk.

For Markdown, HTML, XML, and JSON, use the native hierarchy. For spreadsheets and PDFs, preserve sheet/page numbers, row or table identifiers, and source offsets.

## Metadata

Every chunk should preserve:

- document ID and version
- chunk ID and parent chunk ID
- source file name and URI
- page number or page range
- heading path and section number
- source character or token offsets
- content type: prose, table, list, code, or other
- token count
- chunking strategy and configuration
- neighboring chunk IDs

This metadata supports citations, debugging, deduplication, conflict resolution, and the traceability expected by the project's tailored engineering standards.

## Expected effects

Smaller chunks generally improve retrieval precision, reduce irrelevant context, and lower generation cost, but they can omit definitions, relationships, and qualifying language. Larger chunks preserve context and reduce fragmentation, but increase token usage, latency, irrelevant context, and hallucination risk.

Chunking should therefore be evaluated as a retrieval-and-extraction system rather than by chunk size alone.

## Merging results

The merge pipeline should:

1. Rank retrieved chunks while retaining provenance.
2. Remove exact and near duplicates.
3. Group evidence by document, section, entity, and extracted field.
4. Merge only values that refer to the same field and entity.
5. Preserve every supporting citation.
6. Detect conflicting values instead of silently selecting one.
7. Prefer more authoritative or specific sections when precedence is known.
8. Return a conflict or uncertainty flag when values cannot be reconciled.

For example, two different effective dates should be returned with their citations and a conflict indicator unless the document explicitly establishes that one supersedes the other.

## Evaluation plan

Benchmark fixed-size and structure-aware chunking first, using the same retrieval and extraction prompts. Then evaluate semantic and hierarchical approaches as targeted improvements. Track extraction accuracy, citation correctness, missing-value rate, hallucination rate, duplicate retrieval rate, conflict-detection accuracy, average input tokens, and end-to-end latency.
