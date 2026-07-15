# CardioTrack CT-200 QA Compliance Backend

This project provides a lightweight backend for parsing, browsing, diffing, and generating QA-oriented test cases from CardioTrack CT-200 manuals.

## Features

- Parse PDF manuals into a SQLite-backed node tree
- Browse and search manual sections by heading or body content
- Compare node content across versions using logical section identifiers
- Save selection snapshots for later review
- Generate QA test cases from selected sections
- Detect stale test cases when source content changes

## Project Structure

- `parser.py` – ingests the PDF manuals into the SQLite database
- `database.py` – defines the SQLAlchemy models for nodes and selections
- `main.py` – FastAPI server exposing browse, search, diff, selection, and test generation endpoints
- `requirements.txt` – Python dependencies
- `medtech_manual.db` – local SQLite database created by the parser
- `test_cases_store.json` – local JSON document store for generated test cases

## Setup

1. Create and activate a Python environment if needed.
2. Install dependencies:

```bash
pip install -r requirements.txt
```

3. Run the parser to ingest the PDF manuals:

```bash
python parser.py
```

4. Start the FastAPI server:

```bash
python -m uvicorn main:app --reload
```

The server will be available at:

- http://127.0.0.1:8000
- Interactive API docs: http://127.0.0.1:8000/docs

## How to Test

### Interactive API Testing

Open the Swagger UI at:

- http://127.0.0.1:8000/docs

From there you can:

- browse the parsed nodes
- search section content
- inspect a node and its children
- compare a node across versions
- create a selection
- generate test cases from a selection
- retrieve the generated test cases and freshness status

### Ingesting the PDFs

Run the parser directly:

```bash
python parser.py
```

This imports the available PDF files into the local SQLite database so the web API can query them.

## Notes

- If no LLM API key is configured, the test generation endpoint uses a built-in structured fallback generator so the app still returns usable QA test cases.
- The generated test cases are stored locally in `test_cases_store.json` for portability and ease of use.
