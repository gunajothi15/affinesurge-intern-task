# Approach

## Data Model & Parsing Strategy

The backend uses a simple but robust hierarchical model for representing the PDF manual. Each manual section becomes a node with a unique database ID, a clean logical identifier, a version marker, a heading, a nesting level, and the section body text. This structure makes it possible to browse the manual like a tree, compare content across versions, and preserve parent-child relationships even when the source material is irregular.

We transitioned from a naive text splitter to `pdfplumber` because the project required more reliable extraction from structured PDF manuals. `pdfplumber` is better suited to pulling text content out of PDFs while preserving logical line breaks and reducing the number of extraction artifacts that often appear with more brittle approaches. It also works well with the kinds of manuals used here, where sections are represented as numbered headings followed by explanatory paragraphs.

A key part of the parsing strategy was handling duplicate section headings. In real manuals it is common to see repeated headings such as repeated subsection numbers or repeated titles across different contexts. A raw parser that uses the section number alone as the primary key would overwrite or collide with earlier entries. To prevent that, we introduced occurrence-based unique IDs such as `_occ1`, `_occ2`, and so on. The `logical_id` remains clean and semantic, while the database `id` remains strictly unique. This preserves the tree structure and allows repeated headings to be stored correctly without breaking the relational model.

## Version-Matching Strategy

To compare versions of the same manual, we use a `logical_id` based on the section number. This identifier acts as a semantic anchor across versions, allowing the system to match content that is conceptually the same section even if the actual node ID differs because of duplicate occurrences or version-specific storage.

This approach is intentionally conservative. Instead of trying to match via heading text alone, which can fail when wording changes slightly, the system uses the section number-derived logical identifier as the stable key. That gives us a reliable way to detect whether a section's content has changed between versions. When a node's content hash no longer matches the pinned content captured at selection time, the system flags the test cases as stale. This is useful because it preserves the tree structure while still providing an evidence-based signal that the underlying requirement text has shifted.

## LLM Prompt Design & Graceful Fallbacks

The test case generation flow builds a prompt from the selected nodes' text, combining the selected headings and body content into a single structured prompt. The prompt tells the model to return valid JSON with a list of test cases, where each test case includes an ID, title, scenario, steps, expected result, and source nodes. This creates a consistent shape that the API can return directly to the client.

Because live LLM access is not guaranteed in every environment, the system includes a robust fallback mechanism. If no API key is available for Gemini or Groq, the app generates mock structured test cases locally. These fallback cases are still meaningful: they preserve the expected schema, reference the selected nodes, and provide a sensible baseline for QA workflows even when the external LLM service is unavailable. In addition, the parser and generation layer are defensive: if the model output is malformed or incomplete, the system attempts a simple recovery path by extracting JSON from wrapped markdown or converting plain text bullet points into structured cases. That keeps the application resilient instead of crashing on bad model output.

## NoSQL Storage Justification

We used a local JSON file as the document store instead of introducing MongoDB or another NoSQL engine. The main reason is portability and simplicity. A file-based JSON store requires no external services, no network setup, and no additional native drivers that might fail under the Python 3.14 environment. That makes it highly portable and easy to run on developer machines or local demos without the risk of dependency compilation problems.

This was especially important in this project because the environment had already shown native-driver compatibility issues with some packages. A JSON document store avoids those problems entirely while still providing a practical document-oriented persistence layer for generated test cases. It is a good fit for a local prototype or backend that needs a simple, zero-dependency store with minimal operational overhead.

## Decision Log

### Question 1: What's the one part of this system most likely to silently give wrong results without erroring? How would you catch it?

The most likely silent failure point is PDF extraction quality. Small formatting anomalies, bullet list artifacts, or missed heading lines can cause body text to be merged into the wrong node or cause a heading to be skipped entirely. The parser would still run, but the resulting hierarchy could be slightly wrong without triggering an error.

To catch this, the system should include regression parser tests that validate the overall node count, heading depth distribution, and parent-child structure for known sample PDFs. These tests would quickly expose extraction drift and prevent subtle parsing regressions from slipping into production.

### Question 2: Where did you choose simplicity over correctness because of time, and what would break first if this went to production as-is?

We chose simplicity in the section-heading parser by relying on a regex that expects heading lines to start with digits and section numbers. This works for the current manuals, but it would break quickly in production if a heading did not follow that pattern, such as an appendix heading like `Appendix A` or a non-numeric section label. In that case the parser would likely treat the heading as body text rather than as a new node.

A production-grade parser would need richer structure analysis, such as font-size heuristics, layout-based section detection, or OCR support for scanned pages. Without that, the parser would lose fidelity on non-standard documents.

### Question 3: Name one input (to your parser, your versioning matcher, or your LLM call) that you did not handle, and what your system does when it sees it.

One input we did not handle is scanned PDF content with no selectable text. If the PDF is an image-based scan, the current parser cannot extract text reliably. In that case, the parser skips pages or produces empty content because it does not run OCR. A production version would need OCR support, such as Tesseract or easyOCR, to recover text from image-based pages before parsing them.
