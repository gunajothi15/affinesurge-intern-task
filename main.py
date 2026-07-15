import json
import os
import re
import uuid
from datetime import datetime, timezone
from difflib import SequenceMatcher, unified_diff
from pathlib import Path
from typing import Optional
from urllib import error, request as urllib_request

from fastapi import Depends, FastAPI, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from database import Node, Selection, SessionLocal, init_db

app = FastAPI(title="Manual Browser API")
init_db()

STORE_PATH = Path(__file__).with_name("test_cases_store.json")


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


class SelectionCreate(BaseModel):
    name: str
    version: str
    node_ids: list[str] = Field(...)


class GenerationResult(BaseModel):
    selection_id: str
    test_cases: list[dict]
    generated_at: str
    freshness_status: str
    changed_nodes: list[dict]


def node_to_dict(node: Node) -> dict:
    return {
        "id": node.id,
        "logical_id": node.logical_id,
        "version": node.version,
        "heading": node.heading,
        "level": node.level,
        "body_text": node.body_text,
        "content_hash": node.content_hash,
        "parent_id": node.parent_id,
    }


def summarize_diff(before: str, after: str) -> str:
    if before == after:
        return "No changes"

    matcher = SequenceMatcher(None, before, after)
    similarity = matcher.ratio()
    diff_lines = list(unified_diff(
        before.splitlines(),
        after.splitlines(),
        fromfile="before",
        tofile="after",
        lineterm="",
    ))

    if diff_lines:
        return "\n".join(diff_lines[:8])
    return f"Text differs significantly ({round((1 - similarity) * 100, 1)}% changed)"


def load_test_case_store() -> dict:
    if not STORE_PATH.exists():
        return {"selections": {}}

    try:
        return json.loads(STORE_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"selections": {}}


def save_test_case_store(store: dict) -> None:
    STORE_PATH.write_text(json.dumps(store, indent=2), encoding="utf-8")


def version_sort_key(version: str) -> int:
    if version.startswith("v") and version[1:].isdigit():
        return int(version[1:])
    return 0


def get_latest_node_for_logical_id(db: Session, logical_id: str) -> Optional[Node]:
    candidates = db.query(Node).filter(Node.logical_id == logical_id).all()
    if not candidates:
        return None
    return sorted(candidates, key=lambda item: version_sort_key(item.version), reverse=True)[0]


def evaluate_selection_freshness(db: Session, selection: Selection) -> dict:
    pinned_payload = json.loads(selection.pinned_text or "{}")
    changed_nodes = []

    for node_id, payload in pinned_payload.items():
        logical_id = payload.get("logical_id")
        if not logical_id:
            continue

        latest_node = get_latest_node_for_logical_id(db, logical_id)
        if not latest_node:
            changed_nodes.append({
                "node_id": node_id,
                "logical_id": logical_id,
                "reason": "No matching node found in the current database",
            })
            continue

        pinned_hash = payload.get("content_hash")
        if pinned_hash != latest_node.content_hash:
            changed_nodes.append({
                "node_id": node_id,
                "logical_id": logical_id,
                "heading": latest_node.heading,
                "pinned_hash": pinned_hash,
                "current_hash": latest_node.content_hash,
            })

    if changed_nodes:
        return {
            "status": "Stale",
            "message": "STALE: Requirements changed since generation.",
            "changed_nodes": changed_nodes,
        }

    return {
        "status": "Active",
        "message": "Active",
        "changed_nodes": [],
    }


def build_generation_prompt(selection: Selection, nodes: list[Node]) -> str:
    sections = "\n\n".join(
        f"Section: {node.heading}\n{node.body_text.strip()}"
        for node in nodes
    )
    return (
        "You are generating regression test cases for a product manual. "
        "Return valid JSON with a top-level array of test case objects. "
        "Each object should include: id, title, scenario, steps, expected_result, and source_nodes.\n\n"
        f"Selection name: {selection.name}\n"
        f"Selection version: {selection.version}\n\n"
        f"Content:\n{sections}"
    )


def generate_fallback_test_cases(nodes: list[Node]) -> list[dict]:
    tests = []
    for index, node in enumerate(nodes[:6], start=1):
        tests.append({
            "id": f"TC-{index:02d}",
            "title": f"Validate {node.heading}",
            "scenario": f"Ensure the documented behavior for '{node.heading}' is covered by a user-facing test.",
            "steps": [
                f"Open the section '{node.heading}'.",
                "Review the provided description and expected behavior.",
                "Confirm the requirement can be exercised in the product flow.",
            ],
            "expected_result": "The requirement is clear, testable, and matches the documented behavior.",
            "source_nodes": [node.id],
        })

    if not tests:
        tests.append({
            "id": "TC-01",
            "title": "Verify the selected requirement set",
            "scenario": "Ensure the selected manual sections are represented by at least one regression test.",
            "steps": ["Review the selected manual content.", "Capture the key requirement.", "Create a minimal end-to-end test from it."],
            "expected_result": "The test is concrete and traceable to the manual requirement.",
            "source_nodes": [],
        })

    return tests


def parse_generated_cases(raw_output: str) -> list[dict]:
    if not raw_output:
        return []

    cleaned = raw_output.strip()
    if cleaned.startswith("```"):
        match = re.search(r"```(?:json)?\s*(.*?)```", cleaned, re.DOTALL | re.IGNORECASE)
        if match:
            cleaned = match.group(1).strip()

    try:
        payload = json.loads(cleaned)
        if isinstance(payload, dict) and isinstance(payload.get("test_cases"), list):
            return payload["test_cases"]
        if isinstance(payload, list):
            return payload
    except json.JSONDecodeError:
        pass

    lines = [line.strip() for line in cleaned.splitlines() if line.strip()]
    cases = []
    for line in lines:
        if line.startswith("- ") or line.startswith("* ") or re.match(r"^\d+\.", line):
            cases.append({
                "id": f"TC-{len(cases) + 1:02d}",
                "title": line.lstrip("-*1234567890. ").strip(),
                "scenario": "Generated from the manual content.",
                "steps": ["Review the content manually.", "Translate it into a test case."],
                "expected_result": "The requirement is covered by the test case.",
                "source_nodes": [],
            })

    return cases


def call_llm_provider(prompt: str) -> Optional[str]:
    gemini_api_key = os.getenv("GEMINI_API_KEY")
    if gemini_api_key:
        payload = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode("utf-8")
        req = urllib_request.Request(
            url="https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key=" + gemini_api_key,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib_request.urlopen(req, timeout=20) as response:
                result = json.load(response)
                parts = result.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                if parts:
                    return parts[0].get("text", "")
        except (error.URLError, error.HTTPError, json.JSONDecodeError, KeyError, IndexError):
            pass

    groq_api_key = os.getenv("GROQ_API_KEY")
    if groq_api_key:
        payload = json.dumps({
            "messages": [
                {"role": "system", "content": "You are a helpful QA assistant that produces JSON test cases."},
                {"role": "user", "content": prompt},
            ],
            "model": "llama-3.3-70b-versatile",
        }).encode("utf-8")
        req = urllib_request.Request(
            url="https://api.groq.com/openai/v1/chat/completions",
            data=payload,
            headers={
                "Authorization": "Bearer " + groq_api_key,
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib_request.urlopen(req, timeout=20) as response:
                result = json.load(response)
                choices = result.get("choices", [])
                if choices:
                    return choices[0].get("message", {}).get("content", "")
        except (error.URLError, error.HTTPError, json.JSONDecodeError, KeyError, IndexError):
            pass

    return None


def generate_test_cases_for_selection(db: Session, selection: Selection) -> dict:
    pinned_payload = json.loads(selection.pinned_text or "{}")
    node_ids = list(pinned_payload.keys())
    nodes = db.query(Node).filter(Node.id.in_(node_ids)).all()

    if not nodes:
        nodes = db.query(Node).filter(Node.version == selection.version).limit(3).all()

    prompt = build_generation_prompt(selection, nodes)
    raw_output = None
    for _ in range(2):
        raw_output = call_llm_provider(prompt)
        if raw_output:
            parsed_cases = parse_generated_cases(raw_output)
            if parsed_cases:
                break
    if not raw_output or not parsed_cases:
        parsed_cases = generate_fallback_test_cases(nodes)

    freshness = evaluate_selection_freshness(db, selection)
    store = load_test_case_store()
    payload = {
        "selection_id": selection.id,
        "selection_name": selection.name,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_nodes": [node.id for node in nodes],
        "test_cases": parsed_cases,
        "freshness": freshness,
    }
    store.setdefault("selections", {})[selection.id] = payload
    save_test_case_store(store)

    return {
        "selection_id": selection.id,
        "test_cases": parsed_cases,
        "generated_at": payload["generated_at"],
        "freshness_status": freshness["status"],
        "changed_nodes": freshness["changed_nodes"],
    }


@app.get("/nodes")
def list_top_level_nodes(
    version: str = "v2",
    db: Session = Depends(get_db),
):
    nodes = (
        db.query(Node)
        .filter(Node.version == version, Node.parent_id.is_(None))
        .order_by(Node.level, Node.heading)
        .all()
    )
    return [node_to_dict(node) for node in nodes]


@app.get("/nodes/search")
def search_nodes(
    query: str = Query(..., min_length=1),
    version: Optional[str] = None,
    db: Session = Depends(get_db),
):
    search_term = f"%{query}%"
    stmt = select(Node).where(
        or_(Node.heading.ilike(search_term), Node.body_text.ilike(search_term))
    )

    if version:
        stmt = stmt.where(Node.version == version)

    stmt = stmt.order_by(Node.version, Node.level, Node.heading)
    nodes = db.scalars(stmt).all()
    return [node_to_dict(node) for node in nodes]


@app.get("/nodes/{node_id}")
def get_node(node_id: str, db: Session = Depends(get_db)):
    node = db.get(Node, node_id)
    if not node:
        raise HTTPException(status_code=404, detail="Node not found")

    children = (
        db.query(Node)
        .filter(Node.parent_id == node_id)
        .order_by(Node.level, Node.heading)
        .all()
    )

    return {
        "node": node_to_dict(node),
        "children": [node_to_dict(child) for child in children],
        "full_text": node.body_text,
        "content_hash": node.content_hash,
    }


@app.get("/nodes/{node_id}/diff")
def diff_node(node_id: str, db: Session = Depends(get_db)):
    node = db.get(Node, node_id)
    if not node:
        raise HTTPException(status_code=404, detail="Node not found")

    other_version = "v2" if node.version == "v1" else "v1"
    counterpart = (
        db.query(Node)
        .filter(Node.logical_id == node.logical_id, Node.version == other_version)
        .first()
    )

    if not counterpart:
        return {
            "node_id": node.id,
            "version": node.version,
            "other_version": other_version,
            "has_changed": True,
            "summary": "No matching node found in the other version",
        }

    has_changed = node.body_text != counterpart.body_text
    summary = summarize_diff(node.body_text, counterpart.body_text)
    return {
        "node_id": node.id,
        "version": node.version,
        "other_version": other_version,
        "has_changed": has_changed,
        "summary": summary,
    }


@app.post("/selections", status_code=201)
def create_selection(payload: SelectionCreate, db: Session = Depends(get_db)):
    requested_nodes = (
        db.query(Node)
        .filter(Node.id.in_(payload.node_ids), Node.version == payload.version)
        .all()
    )

    if len(requested_nodes) != len(payload.node_ids):
        raise HTTPException(status_code=404, detail="One or more requested nodes were not found for the selected version")

    pinned_text = {
        node.id: {
            "heading": node.heading,
            "logical_id": node.logical_id,
            "body_text": node.body_text,
            "content_hash": node.content_hash,
        }
        for node in requested_nodes
    }

    selection = Selection(
        id=str(uuid.uuid4()),
        name=payload.name,
        version=payload.version,
        node_ids=json.dumps(payload.node_ids),
        pinned_text=json.dumps(pinned_text),
    )
    db.add(selection)
    db.commit()
    db.refresh(selection)

    return {
        "id": selection.id,
        "name": selection.name,
        "version": selection.version,
        "node_ids": json.loads(selection.node_ids),
        "pinned_text": json.loads(selection.pinned_text),
    }


@app.post("/selections/{selection_id}/generate", response_model=GenerationResult)
def generate_selection_test_cases(selection_id: str, db: Session = Depends(get_db)):
    selection = db.get(Selection, selection_id)
    if not selection:
        raise HTTPException(status_code=404, detail="Selection not found")

    result = generate_test_cases_for_selection(db, selection)
    return GenerationResult(**result)


@app.get("/selections/{selection_id}/test-cases")
def get_selection_test_cases(selection_id: str, db: Session = Depends(get_db)):
    selection = db.get(Selection, selection_id)
    if not selection:
        raise HTTPException(status_code=404, detail="Selection not found")

    store = load_test_case_store()
    entry = store.get("selections", {}).get(selection_id)
    if not entry:
        result = generate_test_cases_for_selection(db, selection)
        entry = {
            "selection_id": selection.id,
            "selection_name": selection.name,
            "generated_at": result["generated_at"],
            "source_nodes": [],
            "test_cases": result["test_cases"],
            "freshness": {
                "status": result["freshness_status"],
                "message": "Active" if result["freshness_status"] == "Active" else "STALE: Requirements changed since generation.",
                "changed_nodes": result["changed_nodes"],
            },
        }

    freshness = evaluate_selection_freshness(db, selection)
    entry["freshness"] = freshness
    store.setdefault("selections", {})[selection_id] = entry
    save_test_case_store(store)

    return {
        "selection_id": selection.id,
        "selection_name": selection.name,
        "test_cases": entry.get("test_cases", []),
        "freshness_status": freshness["status"],
        "freshness_message": freshness["message"],
        "changed_nodes": freshness["changed_nodes"],
        "generated_at": entry.get("generated_at"),
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=False)
