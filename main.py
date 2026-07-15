import json
import uuid
from difflib import SequenceMatcher, unified_diff
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from database import Node, Selection, SessionLocal, init_db

app = FastAPI(title="Manual Browser API")
init_db()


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


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=False)
